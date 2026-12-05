import pytest

from zf80.compiler import compile_source
from zf80.harness import executed, run_image
from zf80.machines import SPECTRUM_128K
from zf80.profile import word_costs

TABLE = "create table 10 c, 20 c, 30 c, bank 1 "
HELPER = ": tile ( n -- addr ) table + ; bank 1 "
WITH_HELPER = TABLE + HELPER + ": third ( -- b ) 2 tile c@ ; bank 1 : main third ;"
WRITTEN_OUT = TABLE + ": third ( -- b ) 2 table + c@ ; bank 1 : main third ;"
ALSO_FROM_OUTSIDE = (
    TABLE + HELPER + ": third ( -- b ) 2 tile c@ ; bank 1 : main third 1 tile drop ;"
)
OTHER_PAGE = (
    ": double ( n -- m ) 2* ; bank 3 "
    ": twice ( n -- m ) double double ; bank 1 "
    ": main 5 twice ;"
)
RECURSIVE = (
    ": down ( n -- m ) dup 2 < if exit then 1- down ; bank 1 "
    ": outer ( n -- m ) down 1+ ; bank 1 "
    ": main 5 outer ;"
)


def ran(source):
    assembly = compile_source(source, machine=SPECTRUM_128K)
    outcome = run_image(assembly.image, assembly.org, machine=SPECTRUM_128K, banks=assembly.banks)
    return assembly, outcome


def calls(assembly):
    counts = executed(assembly.image, assembly.org, machine=SPECTRUM_128K, banks=assembly.banks)
    return {cost.name: cost.calls for cost in word_costs(assembly, counts)}


def test_word_used_only_inside_its_page_is_written_into_its_callers():
    assembly, outcome = ran(WITH_HELPER)

    assert ("word:tile" in assembly.symbols, outcome.word(assembly.symbols["slot:main.r0"])) == (
        False,
        30,
    ), "a banked helper should be inlined into the word of the same page that uses it"


def test_factoring_inside_a_page_costs_nothing():
    factored, written_out = ran(WITH_HELPER)[1], ran(WRITTEN_OUT)[1]

    assert factored.ticks == written_out.ticks, (
        "a helper in the same page should cost what writing its body in place costs"
    )


def test_word_also_called_from_outside_is_inlined_in_its_page_and_kept_for_the_rest():
    assembly, outcome = ran(ALSO_FROM_OUTSIDE)

    assert (
        "far:tile" in assembly.symbols,
        calls(assembly)["tile"],
        outcome.word(assembly.symbols["slot:main.r0"]),
    ) == (True, 1, 30), (
        "the call from the same page should be inlined, and the one from "
        "resident memory should still go through the word's entry"
    )


@pytest.mark.parametrize(
    ("source", "kept", "expected"),
    [
        pytest.param(OTHER_PAGE, "double", 20, id="word-in-another-page"),
        pytest.param(RECURSIVE, "down", 2, id="word-that-calls-itself"),
    ],
)
def test_word_that_cannot_be_written_into_its_caller_stays_a_call(source, kept, expected):
    assembly, outcome = ran(source)

    assert (f"word:{kept}" in assembly.symbols, outcome.word(assembly.symbols["slot:main.r0"])) == (
        True,
        expected,
    ), "a word in another page, or one that calls itself, should remain a word of its own"
