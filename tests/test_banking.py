import re

import pytest

from zf80.compiler import compile_source
from zf80.errors import CompileError
from zf80.harness import run_image
from zf80.instructions import WINDOW
from zf80.lower import lower
from zf80.machines import SCORPION, SPECTRUM_48K, SPECTRUM_128K
from zf80.parser import parse

FIB = ": fib ( n -- f ) dup 2 < if exit then dup 1- fib swap 2 - fib + ; bank 7 "
BANKED = [
    pytest.param(": far ( a b -- c ) + ; bank 1 : main 3 4 far ;", (7,), id="one-call"),
    pytest.param(": far ( n -- n ) 1+ ; bank 3 : main 0 5 times far next ;", (5,), id="called-in-a-loop"),
    pytest.param(
        ": inner ( n -- n ) 2* ; bank 4 : outer ( n -- n ) inner 1+ ; bank 1 : main 5 outer ;",
        (11,),
        id="one-page-calls-another",
    ),
    pytest.param(
        ": a ( n -- n ) 3 + ; bank 1 : b ( n -- n ) a a ; bank 1 : main 1 b ;",
        (7,),
        id="call-within-a-page",
    ),
    pytest.param(
        "create b 2 allot : far ( -- n ) b @ b @ * ; bank 1 : main 7 b ! far ;",
        (49,),
        id="page-calls-a-runtime-routine",
    ),
    pytest.param(FIB + ": main 10 fib ;", (55,), id="recursion-inside-a-page"),
    pytest.param(
        "vector v ( n -- n ) : far ( n -- n ) 100 + ; bank 3 : main far is v 1 v ;",
        (101,),
        id="vector-leads-into-a-page",
    ),
    pytest.param(
        "variable n : far ( -- a b c ) n @ 1 2 ; bank 1 : main 9 n ! far + + ;",
        (12,),
        id="three-results-and-data-outside-the-page",
    ),
    pytest.param(
        ": one ( n -- n ) 1+ ; bank 1 : two ( n -- n ) 2 + ; bank 6 "
        ": main 0 4 times one two next ;",
        (12,),
        id="two-pages-in-turn",
    ),
    pytest.param(
        "variable n : far ( -- ) n @ 1+ n ! ; bank 4 : main far far far n @ ;",
        (3,),
        id="word-without-values",
    ),
]


def run(source, machine=SPECTRUM_128K):
    assembly = compile_source(source, machine=machine)
    outcome = run_image(assembly.image, assembly.org, machine=machine, banks=assembly.banks)
    count = lower(parse(source), machine).functions["main"].result_count
    results = tuple(outcome.word(assembly.symbols[f"slot:main.r{k}"]) for k in range(count))
    return assembly, outcome, results


@pytest.mark.parametrize(("source", "expected"), BANKED)
def test_program_with_words_in_pages_computes_the_expected_results(source, expected):
    _, _, results = run(source)

    assert results == expected, (
        "a word placed in a RAM page should be reachable from anywhere and "
        "return to its caller with the caller's page back in the window"
    )


@pytest.mark.parametrize(("source", "expected"), BANKED)
def test_program_ends_with_the_starting_page_in_the_window(source, expected):
    _, outcome, _ = run(source)

    assert outcome.page == 0, (
        "every call into a page should put back the page that was there before"
    )


def test_a_banked_word_lives_in_its_page_and_is_entered_from_outside_it():
    assembly, _, _ = run(": far ( a b -- c ) + ; bank 1 : main 3 4 far ;")
    symbols = assembly.symbols

    assert (
        sorted(assembly.banks),
        symbols["word:far"] >= WINDOW,
        symbols["far:far"] < WINDOW,
    ) == ([1], True, True), (
        "the word's code should be in page 1 at the window, and its entry "
        "for callers elsewhere in memory that is always there"
    )


def test_a_call_within_a_page_does_not_go_through_the_entry():
    source = (
        ": a ( n -- n ) dup 2 < if exit then 1- a ; bank 1 "
        ": b ( n -- n ) a a ; bank 1 : main 1 b ;"
    )
    assembly, _, _ = run(source)
    target = assembly.symbols["word:a"].to_bytes(2, "little")

    code = assembly.banks[1]

    assert (code.count(b"\xcd" + target), code.count(b"\xc3" + target)) == (1, 2), (
        "a word that stays a call should be reached directly from its own "
        "page: called once by 'b', and jumped to where 'b' and the word "
        "itself return right after calling it"
    )


def test_a_program_without_banked_words_carries_no_paging_code():
    symbols = compile_source(": main 1 ;", machine=SPECTRUM_128K).symbols

    assert not [name for name in symbols if name.startswith(("far:", "page"))], (
        "the paging routine should exist only when some word is placed in a page"
    )


def test_a_word_can_be_placed_in_the_scorpions_upper_pages():
    assembly, outcome, results = run(": far ( n -- n ) 1+ ; bank 12 : main 1 far ;", SCORPION)

    assert (results, sorted(assembly.banks), outcome.page) == ((2,), [12], 0), (
        "the Scorpion has pages 8 to 15 as well, reached through #1FFD"
    )


@pytest.mark.parametrize("machine", [SPECTRUM_48K, SPECTRUM_128K, SCORPION], ids=lambda m: m.name)
def test_resident_is_accepted_on_every_machine(machine):
    _, _, results = run(": near ( n -- n ) 1+ ; resident : main 1 near ;", machine)

    assert results == (2,), "a word marked RESIDENT stays in memory that is always there"


@pytest.mark.parametrize(
    ("source", "machine", "message"),
    [
        pytest.param(
            ": far ; bank 1 : main far ;",
            SPECTRUM_48K,
            "'far' is placed in RAM page 1, but the 48k has no paged memory",
            id="48k",
        ),
        pytest.param(
            ": far ; bank 5 : main far ;",
            SPECTRUM_128K,
            "the 128k has no RAM page 5 for code; it has 0, 1, 3, 4, 6, 7",
            id="page-that-is-always-in-memory",
        ),
        pytest.param(
            ": far ; bank 8 : main far ;",
            SPECTRUM_128K,
            "the 128k has no RAM page 8 for code; it has 0, 1, 3, 4, 6, 7",
            id="page-the-machine-lacks",
        ),
        pytest.param(
            ": main ; bank 1",
            SPECTRUM_128K,
            "'main' is where the program starts and cannot be placed in a page",
            id="main",
        ),
        pytest.param(
            ": wide ( a b c d -- e ) + + + ; bank 1 : main 1 2 3 4 wide ;",
            SPECTRUM_128K,
            "'wide' is placed in a page and passes more than three values one way",
            id="too-many-values",
        ),
    ],
)
def test_lower_rejects_placements_the_machine_cannot_honour(source, machine, message):
    with pytest.raises(CompileError, match=re.escape(message)):
        lower(parse(source), machine)


@pytest.mark.parametrize(
    ("source", "message", "position"),
    [
        pytest.param(": w ; bank", "BANK needs a page number", (1, 7), id="bank-without-page"),
        pytest.param(": w ; bank x", "BANK needs a page number", (1, 7), id="bank-with-a-word"),
        pytest.param(": bank ;", "cannot be used as a name", (1, 3), id="bank-is-reserved"),
        pytest.param(": resident ;", "cannot be used as a name", (1, 3), id="resident-is-reserved"),
        pytest.param(": w ; bank 1 resident", "placed both in a page and in memory", (1, 14), id="both"),
    ],
)
def test_parse_reports_attribute_errors_with_their_position(source, message, position):
    with pytest.raises(CompileError, match=re.escape(message)) as raised:
        parse(source)

    assert (raised.value.line, raised.value.column) == position, (
        "CompileError should point at the token that caused it"
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(": w ;", None, id="no-attribute"),
        pytest.param(": w ; bank 3", 3, id="bank"),
        pytest.param(": w ; resident", None, id="resident"),
        pytest.param(": w ; BANK $0c", 12, id="upper-case-and-hex"),
    ],
)
def test_parse_reads_the_page_a_word_is_placed_in(source, expected):
    (definition,) = parse(source).definitions

    assert definition.bank == expected, (
        "; BANK n after a definition should record page n for that word"
    )
