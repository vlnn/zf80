import pytest

from zf80.compiler import compile_source, measured_block_counts
from zf80.harness import executed, run_image
from zf80.instructions import WINDOW, Bank, Label, assemble, instruction, location
from zf80.machines import SCORPION, SPECTRUM_128K
from zf80.profile import PAGING, block_counts, word_costs

ORG = 0x8000
TWO_PAGES = (
    ": tri ( n -- m ) 0 swap times i + next ; bank 1 "
    ": inc ( n -- m ) 1+ ; bank 3 "
    ": main 10 tri inc 3 tri + ;"
)
NESTED = (
    ": inc ( n -- m ) 1+ ; bank 3 "
    ": twice ( n -- m ) inc inc ; bank 1 "
    ": main 5 twice twice ;"
)
FIB = ": fib ( n -- f ) dup 2 < if exit then dup 1- fib swap 2 - fib + ; bank 7 : main 6 fib ;"
PROGRAMS = [
    pytest.param(TWO_PAGES, id="two-pages"),
    pytest.param(NESTED, id="page-calls-page"),
    pytest.param(FIB, id="recursion-in-a-page"),
]
MACHINES = [SPECTRUM_128K, SCORPION]


def ran(source, machine):
    assembly = compile_source(source, machine=machine)
    counts = executed(assembly.image, assembly.org, machine=machine, banks=assembly.banks)
    return assembly, counts


@pytest.mark.parametrize(
    ("page", "address", "expected"),
    [
        pytest.param(None, 0x8000, 0x8000, id="resident"),
        pytest.param(0, 0xC000, 0x1C000, id="page-0"),
        pytest.param(7, 0xC005, 0x8C005, id="page-7"),
        pytest.param(15, 0xFFFF, 0x10FFFF, id="page-15"),
    ],
)
def test_location_tells_pages_apart_and_leaves_resident_addresses_alone(page, address, expected):
    assert location(page, address) == expected, (
        "location should be the address itself outside pages and carry the page above it inside"
    )


def paged_assembly():
    return assemble(
        [
            instruction("CALL nn", "far"),
            instruction("RET"),
            Bank(1),
            Label("far"),
            instruction("INC HL"),
            instruction("RET"),
            Bank(3),
            Label("other"),
            instruction("RET"),
        ],
        ORG,
    )


def test_assembly_times_instructions_in_pages_under_their_locations():
    assert paged_assembly().timing == {
        ORG: 17,
        ORG + 3: 10,
        location(1, WINDOW): 6,
        location(1, WINDOW + 1): 10,
        location(3, WINDOW): 10,
    }, "timing should cover the instructions in every page, each under its own location"


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        pytest.param("far", location(1, WINDOW), id="page-1"),
        pytest.param("other", location(3, WINDOW), id="page-3"),
    ],
)
def test_assembly_knows_the_location_of_a_label_in_a_page(label, expected):
    assert paged_assembly().location(label) == expected, (
        "two labels at the same address in different pages should have different locations"
    )


@pytest.mark.parametrize("machine", MACHINES, ids=lambda m: m.name)
@pytest.mark.parametrize("source", PROGRAMS)
def test_executed_follows_the_program_through_its_pages(source, machine):
    assembly, counts = ran(source, machine)
    outcome = run_image(assembly.image, assembly.org, machine=machine, banks=assembly.banks)

    assert (set(counts) <= set(assembly.timing), sum(counts.ticks.values())) == (True, outcome.ticks), (
        "every instruction that ran, in a page or not, should be counted at "
        "its location, so what was spent there adds up to the run's T-states"
    )


@pytest.mark.parametrize("machine", MACHINES, ids=lambda m: m.name)
def test_profile_counts_calls_of_words_in_pages(machine):
    assembly, counts = ran(TWO_PAGES, machine)
    calls = {cost.name: cost.calls for cost in word_costs(assembly, counts)}

    assert (calls["tri"], calls["inc"]) == (2, 1), (
        "a word in a page should be credited with its own calls, even when "
        "another page's word starts at the same address"
    )


@pytest.mark.parametrize("machine", MACHINES, ids=lambda m: m.name)
@pytest.mark.parametrize("source", PROGRAMS)
def test_profile_of_a_banked_program_accounts_for_every_t_state(source, machine):
    assembly, counts = ran(source, machine)
    outcome = run_image(assembly.image, assembly.org, machine=machine, banks=assembly.banks)

    assert sum(cost.ticks for cost in word_costs(assembly, counts)) == outcome.ticks, (
        "the per-word T-states of a banked program should add up to the whole run"
    )


@pytest.mark.parametrize(
    ("machine", "per_call"),
    [pytest.param(SPECTRUM_128K, 245, id="128k"), pytest.param(SCORPION, 425, id="scorpion")],
)
def test_profile_shows_what_changing_pages_cost(machine, per_call):
    assembly, counts = ran(TWO_PAGES, machine)
    costs = {cost.name: cost.ticks for cost in word_costs(assembly, counts)}

    assert costs[PAGING] == 3 * per_call, (
        "the entries and the paging routine should have a row of their own, "
        "holding what three calls from outside cost beyond a plain call"
    )


def test_blocks_in_pages_are_counted_apart():
    assembly, counts = ran(TWO_PAGES, SPECTRUM_128K)
    blocks = block_counts(assembly, counts)

    assert (blocks["block:tri/entry"], blocks["block:inc/entry"], blocks["block:tri/times0.body"]) == (
        2,
        1,
        13,
    ), "tri's entry ran twice, inc's once, and tri's loop body 10 + 3 times"


@pytest.mark.parametrize("source", PROGRAMS)
def test_measured_counts_of_a_banked_program_tune_it_without_changing_its_result(source):
    measured = measured_block_counts(source, machine=SPECTRUM_128K)
    plain = compile_source(source, machine=SPECTRUM_128K)
    tuned = compile_source(source, machine=SPECTRUM_128K, measured=measured)
    results = [
        run_image(a.image, a.org, machine=SPECTRUM_128K, banks=a.banks).word(a.symbols["slot:main.r0"])
        for a in (plain, tuned)
    ]

    assert (results[0] == results[1], any(measured.values())) == (True, True), (
        "a banked program should be measurable, and tuning by the counts should keep its result"
    )
