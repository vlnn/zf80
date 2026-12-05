import pytest

from zf80.banking import coldest_first
from zf80.compiler import compile_source
from zf80.errors import CompileError
from zf80.harness import executed, run_image
from zf80.instructions import WINDOW
from zf80.lower import lower
from zf80.machines import MACHINES, SCORPION, SPECTRUM_128K
from zf80.parser import parse
from zf80.profile import word_costs

PAGED = [SPECTRUM_128K, SCORPION]
TILES = "create tiles 10 c, 20 c, 30 c, bank 1 "
SUM = ": sum ( -- n ) tiles c@ tiles 1+ c@ + tiles 2 + c@ + ; window 1 "
READS = TILES + SUM + ": main sum ;"
TILE = ": tile ( n -- b ) tiles + c@ ; bank 1 "
BODY = "3 * 7 + dup 5 * xor " * 6


def ran(source, machine=SPECTRUM_128K):
    assembly = compile_source(source, machine=machine)
    outcome = run_image(assembly.image, assembly.org, machine=machine, banks=assembly.banks)
    return assembly, outcome


def left(source, machine=SPECTRUM_128K):
    assembly, outcome = ran(source, machine)
    return outcome.word(assembly.symbols["slot:main.r0"])


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(": f ( n -- m ) 1+ ; window 1 : main 1 f ;", {"f": 1, "main": None}, id="window"),
        pytest.param(
            ": f ( n -- m ) 1+ ; resident window 3 : main 1 f ;",
            {"f": 3, "main": None},
            id="with-resident",
        ),
        pytest.param(": f ( n -- m ) 1+ ; bank 1 : main 1 f ;", {"f": None, "main": None}, id="bank-is-not-window"),
    ],
)
def test_window_after_a_definition_names_the_page_the_word_runs_with(source, expected):
    assert {d.name: d.window for d in parse(source).definitions} == expected, (
        "WINDOW n after a definition should record the page the word wants in the window"
    )


@pytest.mark.parametrize(
    ("machine", "source", "message"),
    [
        pytest.param(
            "128k",
            ": f ( n -- m ) 1+ ; window : main 1 f ;",
            "WINDOW needs a page number",
            id="no-page-number",
        ),
        pytest.param(
            "128k",
            ": f ( n -- m ) 1+ ; bank 1 window 1 : main 1 f ;",
            "a word placed in a page runs with that page; it cannot also say WINDOW",
            id="bank-and-window",
        ),
        pytest.param(
            "48k",
            ": f ( n -- m ) 1+ ; window 1 : main 1 f ;",
            "'f' wants RAM page 1 in the window, but the 48k has no paged memory",
            id="machine-without-pages",
        ),
        pytest.param(
            "128k",
            ": f ( n -- m ) 1+ ; window 5 : main 1 f ;",
            "the 128k has no RAM page 5 for the window; it has 0, 1, 3, 4, 6, 7",
            id="page-that-is-always-in-memory",
        ),
        pytest.param(
            "128k",
            ": f ( a b c d -- e ) + + + ; window 1 : main 1 2 3 4 f ;",
            "'f' runs with a page in the window and passes more than three values one way",
            id="four-values",
        ),
        pytest.param(
            "128k",
            TILES + ": f ( -- b ) tiles c@ ; window 3 : main f ;",
            "'tiles' is in RAM page 1; only a word with BANK 1 or WINDOW 1 can use it",
            id="data-of-another-page",
        ),
        pytest.param(
            "128k",
            TILES + ": main tiles c@ ;",
            "'tiles' is in RAM page 1; only a word with BANK 1 or WINDOW 1 can use it",
            id="data-from-a-plain-word",
        ),
    ],
)
def test_window_is_rejected_where_it_cannot_work(machine, source, message):
    with pytest.raises(CompileError) as raised:
        compile_source(source, machine=MACHINES[machine])

    assert raised.value.message == message, "the compiler should say what is wrong with the WINDOW"


@pytest.mark.parametrize("machine", PAGED, ids=lambda m: m.name)
def test_resident_word_with_a_window_reads_the_data_of_that_page(machine):
    assembly, outcome = ran(READS, machine)

    assert (
        outcome.word(assembly.symbols["slot:main.r0"]),
        assembly.symbols["word:sum"] < WINDOW,
        "word:sum" in assembly.pages,
        outcome.page,
    ) == (60, True, False, 0), (
        "a WINDOW 1 word should stay in resident memory, see page 1's data "
        "while it runs, and leave the caller's page in the window afterwards"
    )


CASES = [
    pytest.param(
        TILES + TILE + ": sum ( -- n ) 0 tile 1 tile + 2 tile + ; window 1 : main sum ;",
        60,
        id="window-word-calls-word-of-its-page",
    ),
    pytest.param(
        TILES + SUM + ": more ( -- n ) sum 1+ ; bank 1 : main more ;",
        61,
        id="word-of-the-page-calls-window-word",
    ),
    pytest.param(
        TILES
        + ": other ( n -- m ) dup 2 < if exit then 1- other ; bank 3 "
        + ": sum ( -- n ) tiles c@ other tiles 2 + c@ + ; window 1 : main sum ;",
        31,
        id="window-word-calls-another-page-and-finds-its-data-again",
    ),
    pytest.param(
        TILES + SUM + ": use ( -- n ) sum 1+ sum + ; bank 3 : main use ;",
        121,
        id="another-page-calls-window-word-and-goes-on",
    ),
    pytest.param(
        TILES
        + ": first ( -- n ) tiles c@ ; window 1 "
        + "create marks 7 c, bank 3 "
        + ": mark ( -- n ) marks c@ first + ; window 3 : main mark ;",
        17,
        id="window-word-calls-window-word-of-another-page",
    ),
    pytest.param(
        TILES
        + ": upto ( n -- total ) dup 0= if exit then dup 1- upto swap 1- tiles + c@ + ; window 1 "
        + ": main 3 upto ;",
        60,
        id="window-word-that-calls-itself",
    ),
    pytest.param(
        TILES + "vector shape ( -- n ) " + SUM + ": main sum is shape shape ;",
        60,
        id="vector-leads-to-a-window-word",
    ),
    pytest.param(TILES + ": main ( -- b ) tiles 1+ c@ ; window 1", 20, id="main-with-a-window"),
]


@pytest.mark.parametrize("machine", PAGED, ids=lambda m: m.name)
@pytest.mark.parametrize(("source", "expected"), CASES)
def test_compiler_switches_pages_for_every_call_that_needs_it(source, expected, machine):
    assembly, outcome = ran(source, machine)

    assert (outcome.word(assembly.symbols["slot:main.r0"]), outcome.page) == (expected, 0), (
        "each word should find its own page in the window whenever it runs, "
        "also after a word of another page returned, and the program should "
        "end with the page it started with"
    )


@pytest.mark.parametrize(("source", "expected"), CASES)
def test_profile_of_a_program_with_windows_accounts_for_every_t_state(source, expected):
    assembly, outcome = ran(source)
    counts = executed(assembly.image, assembly.org, machine=SPECTRUM_128K, banks=assembly.banks)

    assert sum(cost.ticks for cost in word_costs(assembly, counts)) == outcome.ticks, (
        "the per-word T-states should add up to the run"
    )


def test_words_that_run_with_the_same_page_are_written_into_each_other():
    source = TILES + TILE + ": sum ( -- n ) 0 tile 1 tile + 2 tile + ; window 1 : main sum ;"
    assembly, _ = ran(source)

    assert [name for name in assembly.symbols if name in ("word:tile", "far:tile")] == [], (
        "a BANK 1 word used only by a WINDOW 1 word should be inlined into it, "
        "since both run with page 1"
    )


def test_window_word_is_entered_once_where_an_accessor_is_entered_per_item():
    through_accessor = TILES + TILE + ": sum ( -- n ) 0 3 times i tile + next ; : main sum ;"
    with_window = TILES + TILE + ": sum ( -- n ) 0 3 times i tile + next ; window 1 : main sum ;"
    ticks = [ran(source)[1].ticks for source in (through_accessor, with_window)]

    assert (left(through_accessor), left(with_window), ticks[0] - ticks[1] > 2 * 245) == (
        60,
        60,
        True,
    ), (
        "the loop with a window changes pages once instead of three times, "
        "which saves more than two entries of 245 T-states"
    )


def test_window_word_is_never_moved_to_a_page():
    source = (
        "variable seed "
        f": cold ( n -- m ) {BODY} ; window 1 "
        f": other ( n -- m ) {BODY} 1+ ; "
        ": main seed @ cold other ;"
    )

    assert coldest_first(lower(parse(source), SPECTRUM_128K)) == ("other",), (
        "a word with a window has to stay resident, so only 'other' may move"
    )


def test_module_records_the_window_of_each_word():
    assert lower(parse(READS), SPECTRUM_128K).windows == {"sum": 1}, (
        "the lowered module should carry the page each WINDOW word runs with"
    )
