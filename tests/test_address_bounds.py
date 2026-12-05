import pytest

from zf80.codegen import generate
from zf80.compiler import compile_source
from zf80.harness import run_image
from zf80.instructions import LayoutAssumptionBroken, assemble
from zf80.lower import lower
from zf80.optimize import optimize
from zf80.parser import parse
from zf80.tuning import tuned

TOP_OF_MEMORY = 0x10000
STRIKES = (
    "create flags 64 allot create steps 3 c, "
    ": main steps c@ dup 2* begin dup 64 < while 1 over flags + c! over + repeat 2drop "
    "flags 6 + c@ flags 9 + c@ + flags 7 + c@ + ;"
)


def module_tuned(trusting_layout):
    return tuned(optimize(lower(parse(STRIKES))), trusting_layout=trusting_layout)


def image(trusting_layout, org):
    return assemble(generate(module_tuned(trusting_layout)), org).image


def near_the_top():
    """An origin that leaves the program a few bytes below the top of memory."""
    return TOP_OF_MEMORY - len(image(False, 0x8000)) - 16


def result(assembly):
    return run_image(assembly.image, assembly.org, stack_top=assembly.org).word(
        assembly.symbols["slot:main.r0"]
    )


def test_tuning_ends_the_loop_on_a_pointer_and_records_what_that_assumes():
    assumed = module_tuned(True).functions["main"].assumes

    assert assumed == (("data:flags", 510),), (
        "the tuned word should say that 'flags' has to lie 510 bytes below "
        "the top of memory for its pointer test to be right"
    )


def test_tuning_that_does_not_trust_the_layout_assumes_nothing():
    assert module_tuned(False).functions["main"].assumes == (), (
        "with the layout not trusted the loop should keep its index"
    )


def test_ending_on_the_pointer_is_faster_where_the_assumption_holds():
    ticks = [
        run_image(image(trusting, 0x8000), 0x8000).ticks for trusting in (False, True)
    ]

    assert ticks[1] < ticks[0], "the loop without its index should take fewer T-states"


def test_assembling_the_trusting_code_near_the_top_of_memory_fails():
    with pytest.raises(LayoutAssumptionBroken, match="data:flags"):
        image(True, near_the_top())


def test_compiler_builds_again_without_the_assumption_when_the_layout_breaks_it():
    org = near_the_top()
    assembly = compile_source(STRIKES, org=org)

    assert (assembly.image, result(assembly)) == (image(False, org), 2), (
        "data that close to the top of memory should get the code that keeps "
        "the index, and the program should still mark every third byte"
    )


def test_compiler_keeps_the_faster_code_where_the_assumption_holds():
    assembly = compile_source(STRIKES)

    assert (assembly.image, result(assembly)) == (image(True, 0x8000), 2), (
        "at the usual origin the loop should end on its pointer"
    )
