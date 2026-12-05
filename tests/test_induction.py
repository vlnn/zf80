from dataclasses import replace

import pytest
from ir_interpreter import run_function
from programs import PROGRAMS

from zf80.induction import exit_replacements, reductions
from zf80.ir import Binary, Const
from zf80.loops import natural_loops
from zf80.lower import lower
from zf80.optimize import optimize, tidied
from zf80.parser import parse


def optimized(source):
    return optimize(lower(parse(source)))


def rewrites(function):
    for reduced in reductions(function):
        yield reduced
        yield from exit_replacements(tidied(reduced))
    yield from exit_replacements(function)


def loop_instructions(function):
    (loop,) = natural_loops(function)
    return [i for b in function.blocks if b.name in loop.blocks for i in b.instructions]


def header_params(function):
    (loop,) = natural_loops(function)
    return next(b.params for b in function.blocks if b.name == loop.header)


@pytest.mark.parametrize(("source", "expected"), PROGRAMS)
@pytest.mark.parametrize("tidy", [False, True], ids=["raw", "tidied"])
def test_every_rewrite_preserves_results(source, expected, tidy):
    module = optimized(source)
    results = {
        run_function(
            replace(
                module,
                functions={
                    **module.functions,
                    name: tidied(rewritten) if tidy else rewritten,
                },
            ),
            "main",
        )
        for name, function in module.functions.items()
        for rewritten in rewrites(function)
    }

    assert results <= {expected}, (
        f"every induction rewrite should still compute {expected}"
    )


READS_AT_INDEX = "create buf 8 allot : main 0 8 times buf i + c@ + next ;"


@pytest.mark.parametrize(
    ("source", "expected_variants"),
    [
        pytest.param(": main 0 8 times 1+ next ;", 0, id="nothing-derived"),
        pytest.param(READS_AT_INDEX, 1, id="one-family"),
        pytest.param(
            "create a 9 allot create b 9 allot "
            ": main 0 8 times a i + c@ b i + c@ + + next ;",
            3,
            id="two-families-together-and-each-alone",
        ),
        pytest.param(
            "create a 9 allot : main 0 8 times a i + c@ a i + c@ + + next ;",
            1,
            id="the-same-address-twice-is-one-family",
        ),
    ],
)
def test_reductions_offers_each_choice_of_families(source, expected_variants):
    variants = list(reductions(optimized(source).functions["main"]))

    assert len(variants) == expected_variants, (
        f"reductions should offer {expected_variants} rewrites"
    )


def test_a_reduced_address_is_a_parameter_stepped_alongside_the_index():
    (reduced,) = map(tidied, reductions(optimized(READS_AT_INDEX).functions["main"]))
    steps = [i for i in loop_instructions(reduced) if isinstance(i, Binary)]
    labels = [
        i for i in loop_instructions(reduced)
        if isinstance(i, Const) and isinstance(i.value, str)
    ]

    assert (len(header_params(reduced)), len(steps), labels) == (3, 3, []), (
        "the loop should carry counter, total and pointer, step the pointer "
        "in place of the address sum, and no longer name the buffer"
    )


def test_exit_replacement_lets_the_counter_go():
    (reduced,) = map(tidied, reductions(optimized(READS_AT_INDEX).functions["main"]))
    (retested,) = map(tidied, exit_replacements(reduced))
    ops = sorted(i.op for i in loop_instructions(retested) if isinstance(i, Binary))

    assert (len(header_params(retested)), ops) == (2, ["add", "eq", "sub"]), (
        "the loop should carry only total and pointer and end on a pointer comparison"
    )


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(": main 0 8 times i + next ;", id="counter-read-in-the-body"),
        pytest.param(": main 1 8 times dup + next ;", id="no-other-induction"),
        pytest.param(
            ": main 0 5 8 times 3 + next + ;", id="steps-of-different-sizes"
        ),
    ],
)
def test_exit_replacement_needs_a_spare_counter_and_a_matching_step(source):
    assert list(exit_replacements(optimized(source).functions["main"])) == [], (
        "exit_replacements should offer nothing here"
    )
