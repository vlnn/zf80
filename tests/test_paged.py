import pytest

from zf80.compiler import compile_source
from zf80.errors import CompileError
from zf80.harness import run_image
from zf80.levels import LEVELS
from zf80.lower import lower
from zf80.machines import SCORPION, SPECTRUM_128K
from zf80.parser import parse

TWO_PAGES = (
    "create left 11 , bank 1 "
    "create right 22 , bank 3 "
    ": one ( -- addr ) left ; window 1 "
    ": other ( -- addr ) right ; window 3 "
    ": cell ( addr -- n ) @ ; {attribute} "
    ": main ( -- n ) one 1 paged cell  other 3 paged cell  100 * + ;"
)
PAGE_NOW = "page now"


def run(source, machine=SPECTRUM_128K, level="2"):
    assembly = compile_source(source, machine=machine, level=LEVELS[level])
    return assembly, run_image(assembly.image, assembly.org, machine=machine, banks=assembly.banks)


@pytest.mark.parametrize("machine", [SPECTRUM_128K, SCORPION], ids=lambda machine: machine.name)
@pytest.mark.parametrize("attribute", ["", "noinline"], ids=["written-in", "called"])
@pytest.mark.parametrize("level", sorted(LEVELS))
def test_one_resident_word_reads_data_in_two_pages(machine, attribute, level):
    _, outcome = run(TWO_PAGES.format(attribute=attribute), machine, level)

    assert outcome.registers.hl == 11 + 100 * 22, (
        "the same word should find 11 with page 1 in the window and 22 with page 3"
    )


@pytest.mark.parametrize("level", sorted(LEVELS))
def test_one_address_is_read_again_under_another_page(level):
    source = (
        "create left 11 , bank 1 create right 22 , bank 3 "
        ": one ( -- addr ) left ; window 1 "
        ": other ( -- addr ) right ; window 3 "
        ": cell ( addr -- n ) @ ; "
        ": main ( -- n ) other drop  one dup 1 paged cell  swap 3 paged cell  100 * + ;"
    )
    _, outcome = run(source, level=level)

    assert outcome.registers.hl == 11 + 100 * 22, (
        "both pages hold their cell at the window's start, and the second "
        "fetch from that address should see page 3, not what page 1 held"
    )


def test_the_page_that_was_in_the_window_is_back_afterwards():
    assembly, outcome = run(TWO_PAGES.format(attribute="noinline"))

    assert outcome.byte(assembly.symbols[PAGE_NOW]) == 0, (
        "PAGED should put back the page its caller had, which is page 0 for main"
    )


def test_a_page_worked_out_when_the_program_runs_is_brought_in():
    source = (
        "create left 11 , bank 1 create right 22 , bank 3 create pages 3 c, 1 c, "
        ": one ( -- addr ) left ; window 1 "
        ": other ( -- addr ) right ; window 3 "
        ": cell ( addr -- n ) @ ; "
        ": main ( -- n ) other drop 0 2 times 100 * one pages i + c@ paged cell + next ;"
    )
    _, outcome = run(source)

    assert outcome.registers.hl == 11 * 100 + 22, (
        "the page should be whatever number is on the stack: 1 on the first pass, then 3"
    )


@pytest.mark.parametrize(
    ("source", "machine", "message"),
    [
        pytest.param(
            ": cell ( a -- n ) @ ; : main 0 1 paged cell ;",
            None,
            "PAGED needs a machine with RAM pages",
            id="no-pages",
        ),
        pytest.param(
            ": cell ( a -- n ) @ ; bank 1 : main 0 1 paged cell ;",
            SPECTRUM_128K,
            "'cell' has a page of its own",
            id="word-placed-in-a-page",
        ),
        pytest.param(
            "variable v bank 1 : cell ( -- n ) v @ ; window 1 : main 1 paged cell ;",
            SPECTRUM_128K,
            "'cell' has a page of its own",
            id="word-that-asks-for-a-page",
        ),
        pytest.param(
            ": cell ( a -- n ) @ ; : far ( -- n ) 0 1 paged cell ; bank 3 : main far ;",
            SPECTRUM_128K,
            "'far' is placed in a page and cannot change the page it runs in",
            id="from-a-word-in-a-page",
        ),
        pytest.param(": main 1 paged ;", SPECTRUM_128K, "PAGED needs the name of a word", id="no-word"),
        pytest.param(": main 1 paged 5 ;", SPECTRUM_128K, "PAGED needs the name of a word", id="a-number"),
        pytest.param(
            "create t 2 allot : main 1 paged t ;",
            SPECTRUM_128K,
            "'t' is not a word PAGED can call",
            id="data",
        ),
        pytest.param(": main 1 paged nothing ;", SPECTRUM_128K, "unknown word 'nothing'", id="unknown"),
        pytest.param(
            ": cell ( a -- n ) @ ; : main paged cell ;",
            SPECTRUM_128K,
            "cannot take inputs",
            id="no-page-on-the-stack",
        ),
    ],
)
def test_paged_says_what_it_cannot_do(source, machine, message):
    with pytest.raises(CompileError, match=message):
        compile_source(source, **({"machine": machine} if machine else {}))


def test_words_run_with_a_page_chosen_at_run_time_are_never_moved_to_one():
    source = (
        ": inner ( a -- n ) @ 1+ ; noinline "
        ": cell ( a -- n ) inner ; noinline "
        ": other ( n -- n ) 1+ ; noinline "
        ": main ( -- n ) 0 1 paged cell other ;"
    )
    module = lower(parse(source), SPECTRUM_128K)

    assert (module.resident >= {"main", "cell", "inner"}, "other" in module.resident) == (True, False), (
        "the word that says PAGED, the word it calls and what that calls "
        "have to stay where every page finds them; a word main calls "
        "outside PAGED may still move"
    )


MOVING = (
    "include pages.zf "
    "create far 150 allot bank 1 "
    "create near 150 allot bank 4 "
    ": write ( -- addr ) far 150 times i over i + c! next ; bank 1 "
    ": total ( -- sum ) 0 near 150 walk c@ + next ; bank 4 "
    ": there ( -- addr ) near ; bank 4 "
    ": main ( -- sum ) write 1 there 4 {count} pages.move total ;"
)


@pytest.mark.parametrize("count", [0, 1, 64, 65, 150])
def test_a_block_moves_from_one_page_to_another_through_resident_memory(count):
    _, outcome = run(MOVING.format(count=count))

    assert outcome.registers.hl == sum(range(count)), (
        f"the first {count} bytes should have been copied from page 1 to page 4"
    )
