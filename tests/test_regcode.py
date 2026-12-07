from itertools import permutations, takewhile

import pytest

from plain_loops import ONE_BODY_PER_TEST

from zf80.bench import kernel_cost
from zf80.compiler import compile_source
from zf80.harness import run_image
from zf80.instructions import Instruction, Label, assemble, instruction
from zf80.lower import lower
from zf80.optimize import optimize
from zf80.parser import parse
from zf80.regalloc import allocate
from zf80.regcode import parallel_moves, register_code
from zf80.tuning import tuned

ORG = 0x8000
PAIRS = ("HL", "DE", "BC")
BEFORE = {"HL": 0x1111, "DE": 0x2222, "BC": 0x3333}


def after_moves(moves):
    setup = [instruction(f"LD {pair},nn", value) for pair, value in BEFORE.items()]
    image = assemble([*setup, *parallel_moves(moves), instruction("RET")], ORG).image
    registers = run_image(image, ORG).registers
    return {"HL": registers.hl, "DE": registers.de, "BC": registers.bc}


HALVES = {"H": ("HL", 8), "L": ("HL", 0), "D": ("DE", 8), "E": ("DE", 0), "B": ("BC", 8), "C": ("BC", 0)}


def read(state, register):
    if register in state:
        return state[register]
    pair, shift = HALVES[register]
    return state[pair] >> shift & 0xFF


def expected_after(moves):
    state = dict(BEFORE)
    for to, source in moves:
        value = read(BEFORE, source) if isinstance(source, str) else source
        if to in state:
            state[to] = value
        else:
            pair, shift = HALVES[to]
            state[pair] = state[pair] & ~(0xFF << shift) | (value & 0xFF) << shift
    return state


PERMUTATIONS = [
    pytest.param(list(zip(PAIRS, sources)), id="-".join(sources).lower())
    for sources in permutations(PAIRS)
]

OTHER_MOVE_SETS = [
    pytest.param([], id="nothing"),
    pytest.param([("DE", "HL")], id="single-copy"),
    pytest.param([("DE", "HL"), ("BC", "HL")], id="fan-out"),
    pytest.param([("DE", "HL"), ("HL", "BC")], id="chain"),
    pytest.param([("HL", 7)], id="immediate"),
    pytest.param(
        [("HL", 7), ("DE", "HL")],
        id="immediate-into-a-register-that-is-also-read",
    ),
    pytest.param([("HL", "DE"), ("DE", "HL"), ("BC", 9)], id="swap-and-immediate"),
    pytest.param([("DE", "BC"), ("BC", "DE")], id="swap-without-hl"),
    pytest.param([("E", "L")], id="single-from-a-pair-takes-its-low-byte"),
    pytest.param([("B", "C"), ("C", "B")], id="swap-two-singles"),
    pytest.param([("H", "L"), ("L", "D"), ("D", "H")], id="rotate-three-singles"),
    pytest.param([("B", 7)], id="constant-into-a-single"),
    pytest.param([("HL", "DE"), ("DE", "HL"), ("BC", "HL")], id="exchange-with-a-third-reader"),
]


@pytest.mark.parametrize("moves", PERMUTATIONS + OTHER_MOVE_SETS)
def test_parallel_moves_act_as_if_simultaneous(moves):
    assert after_moves(moves) == expected_after(moves), (
        "every destination should receive the value its source held before any move"
    )


@pytest.mark.parametrize(
    ("moves", "expected_mnemonics"),
    [
        pytest.param([("HL", "HL")], [], id="self-move-is-free"),
        pytest.param([("HL", "DE"), ("DE", "HL")], ["EX DE,HL"], id="hl-de-swap"),
    ],
)
def test_parallel_moves_use_the_cheapest_form(moves, expected_mnemonics):
    assert [item.opcode.mnemonic for item in parallel_moves(moves)] == (
        expected_mnemonics
    ), "trivial move sets should not cost more than they must"


def allocation_of(source):
    return allocate(optimize(lower(parse(source))).functions["main"])


@pytest.mark.parametrize(
    ("source", "fits"),
    [
        pytest.param(": main ;", True, id="empty"),
        pytest.param(": main 0 200 times i 1+ + next ;", True, id="running-total"),
        pytest.param(": main 1 2 3 times swap next ;", True, id="three-live-pairs"),
        pytest.param(": main 1 2 3 4 times rot next ;", True, id="four-live-pairs-spill-one"),
    ],
)
def test_allocate_reports_whether_values_fit_the_registers(source, fits):
    assert (allocation_of(source) is not None) == fits, (
        "allocate should fit every function, spilling to slots when pairs run out"
    )


def test_running_total_keeps_its_total_in_hl_and_steps_its_counter_in_place():
    allocation = allocation_of(": main 0 200 times i 1+ + next ;")
    by_role = {}
    for block in allocation.function.blocks:
        for item in block.instructions:
            role = "step" if allocation.path(item) == "step" else "sum"
            by_role[role] = item
    registers = allocation.registers

    assert (
        registers[by_role["sum"].result],
        registers[by_role["step"].result] == registers[by_role["step"].left],
    ) == ("HL", True), (
        "the total should live in HL and the counter should be decremented "
        "in its own register"
    )


@pytest.mark.parametrize(
    ("body", "short", "long", "ticks_per_iteration"),
    [
        pytest.param("i 1+ +", 100, 200, 25, id="running-total-byte-counter"),
        pytest.param("1+", 100, 200, 20, id="count-up-byte-counter"),
        pytest.param("1+", 156, 256, 20, id="count-of-256-wraps-in-a-byte"),
        pytest.param("i 1+ +", 300, 500, 35, id="running-total-word-counter"),
        pytest.param("1+", 300, 500, 20, id="count-up-in-two-nested-byte-counts"),
        pytest.param("256 +", 100, 200, 18, id="a-page-forward-steps-the-high-byte"),
        pytest.param("256 -", 100, 200, 18, id="a-page-back-steps-the-high-byte"),
        pytest.param("512 +", 100, 200, 29, id="whole-pages-touch-only-the-high-byte"),
    ],
)
def test_loop_iterations_cost_what_the_selected_instructions_cost(
    body, short, long, ticks_per_iteration
):
    def cost(iterations):
        return kernel_cost(f": main 0 {iterations} times {body} next ;", ONE_BODY_PER_TEST).ticks

    assert (cost(long) - cost(short)) / (long - short) == ticks_per_iteration, (
        "a loop body should compile to the expected register-only instructions"
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(": main 0 255 times 1+ next ;", 255, id="255-iterations"),
        pytest.param(": main 0 256 times 1+ next ;", 256, id="256-iterations"),
        pytest.param(": main 0 257 times 1+ next ;", 257, id="257-iterations"),
        pytest.param(": main 0 511 times 1+ next ;", 511, id="511-iterations"),
        pytest.param(": main 0 512 times 1+ next ;", 512, id="512-iterations"),
        pytest.param(": main 0 513 times 1+ next ;", 513, id="513-iterations"),
        pytest.param(": main 0 40000 times 1+ next ;", 40000, id="40000-iterations"),
        pytest.param(": main 0 65535 times 1+ next ;", 65535, id="65535-iterations"),
        pytest.param(": main 0 256 times i + next ;", 32640, id="256-with-index-used"),
        pytest.param(": main 0 255 times i + next ;", 32385, id="255-with-index-used"),
        pytest.param(": main 0 1 times 1+ next ;", 1, id="one-iteration"),
    ],
)
def test_counted_loops_run_the_right_number_of_times(source, expected):
    assembly = compile_source(source)

    assert run_image(assembly.image, assembly.org).registers.hl == expected, (
        "byte-wide counters should not change how often a loop runs"
    )


@pytest.mark.parametrize(
    ("limit", "ticks_per_iteration"),
    [
        pytest.param(1024, 27, id="whole-pages-compare-the-high-byte-alone"),
        pytest.param(1000, 38, id="any-other-limit-compares-both-bytes"),
    ],
)
def test_a_count_up_to_a_limit_tests_the_carry_at_the_bottom(limit, ticks_per_iteration):
    def cost(bound):
        return kernel_cost(f": main 0 begin 1+ dup {bound} < while repeat ;").ticks

    assert (cost(2 * limit) - cost(limit)) / limit == ticks_per_iteration, (
        "a value that is never negative should be compared unsigned, in a test "
        "copied to the bottom of the loop"
    )


def test_counts_known_to_fit_a_byte_live_in_single_registers():
    allocation = allocation_of(": main 0 31 times i 1+ times 1+ next next ;")
    counters = [
        allocation.registers[block.terminator.value]
        for block in allocation.function.blocks
        if getattr(block.terminator, "value", None) in block.params
    ]

    assert sorted(map(len, counters)) == [1, 1], (
        "the outer counter and the inner one started from it should each take "
        "one 8-bit register"
    )


def test_a_byte_fetched_only_to_be_tested_goes_no_further_than_a():
    def cost(text):
        source = f'create s z" {text}" : main s begin dup c@ while 1+ repeat ;'
        return kernel_cost(source).ticks

    assert (cost("x" * 30) - cost("x" * 10)) / 20 == 27, (
        "each character should cost a pointer step, a fetch, a test of A and a jump"
    )


VOWEL_COUNT = (
    "create text z\" {text}\" "
    ": vowel? ( c -- flag ) dup 'a' = if drop -1 exit then dup 'e' = if drop -1 exit then "
    "dup 'i' = if drop -1 exit then dup 'o' = if drop -1 exit then 'u' = ; "
    ": main 0 text begin dup c@ dup while vowel? if swap 1+ swap then 1+ repeat 2drop ;"
)


# CP n and a relative jump: 7 T-states when it goes on, 12 when it jumps.
GOES_ON, JUMPS = 7 + 7, 7 + 12
COUNTS, ADVANCES = 6, 27


@pytest.mark.parametrize(
    ("character", "ticks_per_character"),
    [
        pytest.param("x", 4 * GOES_ON + JUMPS + ADVANCES, id="five-failed-comparisons-then-advance"),
        pytest.param("a", JUMPS + COUNTS + ADVANCES, id="first-comparison-hits-count-then-advance"),
        pytest.param(
            "u", 5 * GOES_ON + COUNTS + ADVANCES, id="last-comparison-hits-and-falls-into-the-count"
        ),
    ],
)
def test_byte_compared_with_several_constants_costs_a_compare_and_a_jump_each(
    character, ticks_per_character
):
    short = kernel_cost(VOWEL_COUNT.format(text=character * 10)).ticks
    long = kernel_cost(VOWEL_COUNT.format(text=character * 30)).ticks

    assert (long - short) / 20 == ticks_per_character, (
        "each comparison of a byte with a constant should be CP n and one jump, "
        "with the byte left in A between them"
    )


def main_mnemonics(source):
    main = tuned(optimize(lower(parse(source)))).functions["main"]
    return [
        item.opcode.mnemonic
        for item in register_code(allocate(main))
        if isinstance(item, Instruction)
    ]


def test_byte_is_loaded_once_for_a_chain_of_comparisons():
    mnemonics = main_mnemonics(
        "create b 1 allot "
        ": kind ( c -- n ) dup 'a' = if drop 1 exit then dup 'b' = if drop 2 exit then "
        "'c' = if 3 exit then 0 ; "
        ": main b c@ kind ;"
    )
    through_a = [m for m in mnemonics if m.startswith(("LD A,", "CP ", "SUB "))]

    assert through_a == ["LD A,(nn)", "CP n", "CP n", "CP n"], (
        "a byte compared with constants in turn should be fetched into A once "
        "and compared there without being reloaded"
    )


def labels_right_after(items, index):
    return {
        item.name
        for item in takewhile(lambda later: isinstance(later, Label), items[index + 1 :])
    }


def test_register_code_never_jumps_to_the_next_instruction():
    main = tuned(optimize(lower(parse(VOWEL_COUNT.format(text="education"))))).functions["main"]
    items = register_code(allocate(main))
    jumps_to_next = [
        item.operand
        for index, item in enumerate(items)
        if isinstance(item, Instruction)
        and item.opcode.mnemonic.startswith("JP")
        and item.operand in labels_right_after(items, index)
    ]

    assert not jumps_to_next, "register_code should not jump to the instruction that follows"
