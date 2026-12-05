from dataclasses import replace

import pytest
from ir_interpreter import run_function
from programs import PROGRAMS

from zf80.codegen import generate
from zf80.harness import run_image
from zf80.instructions import assemble
from zf80.ir import Call, Load8
from zf80.levels import DEFAULT, SMALL
from zf80.loops import natural_loops
from zf80.lower import lower
from zf80.optimize import optimize, tidied
from zf80.parser import parse
from zf80.placement import block_weights
from zf80.tuning import tuned
from zf80.unrolling import (
    Counted,
    Repeated,
    known_passes,
    repeatable,
    repeated,
    unrollable,
    unrolled,
)

MOST_PASSES_TRIED = 40
PLENTY = 10_000


def optimized(source):
    return optimize(lower(parse(source)))


def main_of(source):
    return optimized(source).functions["main"]


def counted_loops(function):
    for loop in natural_loops(function):
        passes = known_passes(function, loop)
        if passes and passes <= MOST_PASSES_TRIED:
            yield Counted(loop, passes)


@pytest.mark.parametrize(("source", "expected"), PROGRAMS)
@pytest.mark.parametrize("tidy", [False, True], ids=["raw", "tidied"])
def test_writing_out_any_counted_loop_preserves_results(source, expected, tidy):
    module = optimized(source)
    results = set()
    for name, function in module.functions.items():
        for counted in counted_loops(function):
            rewritten = unrolled(function, counted)
            functions = module.functions | {name: tidied(rewritten) if tidy else rewritten}
            results.add(run_function(replace(module, functions=functions), "main"))

    assert results <= {expected}, (
        "a loop written out pass by pass should compute what the loop computed"
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(": main 0 9 times 1+ next ;", [9], id="times"),
        pytest.param("create b 5 allot : main 0 b 5 walk c@ + next ;", [5], id="walk"),
        pytest.param(": main 0 3 times 4 times 1+ next next ;", [4, 3], id="nested-inner-first"),
        pytest.param("create b 1 allot : main 0 b c@ times 1+ next ;", [None], id="count-read-from-memory"),
        pytest.param(": main 0 begin 1+ dup 9 > until ;", [None], id="not-a-counted-loop"),
        pytest.param(
            "create b 4 allot : main 0 b 4 walk c@ dup 9 = if drop exit then + next ;",
            [None],
            id="second-way-out",
        ),
    ],
)
def test_known_passes_is_the_constant_a_loop_counts_down_from(source, expected):
    main = main_of(source)

    assert [known_passes(main, loop) for loop in natural_loops(main)] == expected, (
        "known_passes should give the count only when it is a constant and the "
        "counter's test is the only way out of the loop"
    )


@pytest.mark.parametrize(
    ("source", "limit", "expected"),
    [
        pytest.param("create b 4 allot : main 0 b 4 walk c@ + next ;", PLENTY, [4], id="fits"),
        pytest.param("create b 4 allot : main 0 b 4 walk c@ + next ;", 8, [], id="over-the-limit"),
        pytest.param(": main 0 4 times i + next ;", PLENTY, [], id="only-constants-go-in"),
        pytest.param(
            "create b 4 allot : main 7 b 4 walk over swap c! next ;",
            PLENTY,
            [],
            id="constants-stored-but-nothing-read",
        ),
        pytest.param(
            "create b 1 allot : main b c@ 4 times i + next ;",
            PLENTY,
            [4],
            id="a-value-read-outside-goes-in",
        ),
        pytest.param(
            "create b 1 allot : main b c@ 3 times 2 times 1+ next next ;",
            PLENTY,
            [2],
            id="only-the-innermost",
        ),
    ],
)
def test_unrollable_offers_innermost_loops_that_fit_and_cannot_be_precomputed(source, limit, expected):
    main = main_of(source)

    assert [counted.passes for counted in unrollable(main, limit)] == expected, (
        "unrollable should offer a counted loop when it holds no other loop, its "
        "copies fit the limit, and it depends on something not known when compiling"
    )


def test_unrolled_gives_each_copy_the_weight_the_loop_was_entered_with():
    source = "create b 2 allot : main 0 b c@ times b 1+ c@ 4 times rol8 next + next ;"
    main = main_of(source)
    weighted = replace(main, passes=block_weights(main))
    (counted,) = unrollable(weighted, PLENTY)
    copies = [
        passes
        for name, passes in unrolled(weighted, counted).passes.items()
        if ".pass" in name
    ]

    assert set(copies) == {8}, (
        "a copy of a loop run four times inside a loop of unknown count should "
        "weigh what one pass of the outer loop weighs"
    )


def test_tuning_folds_a_routine_called_with_constants_once_the_loop_is_written_out():
    source = "create b 1 allot : main b c@ 4 times 100 i 3 + u/ + next ;"
    main = tuned(optimized(source), DEFAULT).functions["main"]
    calls = [i for block in main.blocks for i in block.instructions if isinstance(i, Call)]

    assert calls == [], (
        "a division whose operands are constants in each written-out pass should "
        "be computed when compiling"
    )


FACTORS = (2, 3, 4, 8)
BUFFER_SUM = "create b {n} allot : main 0 b {n} walk c@ + next ;"


def factor_loops(function):
    """Every counted loop with every factor that divides its passes."""
    return [
        Repeated(loop, passes, factor)
        for loop in natural_loops(function)
        if (passes := known_passes(function, loop))
        for factor in FACTORS
        if passes % factor == 0 and passes // factor >= 2
    ]


def by_factor(function, factor):
    return next(c for c in factor_loops(function) if c.factor == factor)


@pytest.mark.parametrize(("source", "expected"), PROGRAMS)
@pytest.mark.parametrize("tidy", [False, True], ids=["raw", "tidied"])
def test_repeating_the_body_of_any_counted_loop_preserves_results(source, expected, tidy):
    module = optimized(source)
    results = set()
    for name, function in module.functions.items():
        for candidate in factor_loops(function):
            rewritten = repeated(function, candidate)
            functions = module.functions | {name: tidied(rewritten) if tidy else rewritten}
            results.add(run_function(replace(module, functions=functions), "main"))

    assert results <= {expected}, (
        "a loop whose body is repeated between tests of its counter should "
        "compute what the loop computed"
    )


@pytest.mark.parametrize(("source", "expected"), PROGRAMS)
def test_repeating_a_loop_that_was_repeated_before_preserves_results(source, expected):
    module = optimized(source)
    results, names = set(), []
    for name, function in module.functions.items():
        for candidate in factor_loops(function):
            once = tidied(repeated(function, candidate))
            for again in factor_loops(once):
                twice = repeated(once, again)
                names.append([block.name for block in twice.blocks])
                functions = module.functions | {name: tidied(twice)}
                results.add(run_function(replace(module, functions=functions), "main"))

    assert (results <= {expected}, all(len(set(n)) == len(n) for n in names)) == (True, True), (
        "a loop repeated a second time should still compute the same, and "
        "its new copies should not take the names of the earlier ones"
    )


@pytest.mark.parametrize(
    ("source", "limit", "expected"),
    [
        pytest.param(BUFFER_SUM.format(n=16), PLENTY, [2], id="an-even-count"),
        pytest.param(BUFFER_SUM.format(n=2), PLENTY, [], id="a-single-round-is-not-a-loop"),
        pytest.param(BUFFER_SUM.format(n=7), PLENTY, [], id="an-odd-count"),
        pytest.param(BUFFER_SUM.format(n=16), 12, [2], id="two-copies-just-fit"),
        pytest.param(BUFFER_SUM.format(n=16), 11, [], id="two-copies-do-not-fit"),
        pytest.param("create b 1 allot : main 0 b c@ times 1+ next ;", PLENTY, [], id="unknown-count"),
        pytest.param(
            "create b 1 allot : main b c@ 3 times 16 times 1+ next next ;",
            PLENTY,
            [2],
            id="only-the-innermost",
        ),
    ],
)
def test_repeatable_offers_the_factors_that_divide_a_count_and_fit(source, limit, expected):
    main = main_of(source)

    assert [candidate.factor for candidate in repeatable(main, limit)] == expected, (
        "repeatable should offer to double the body of a loop whose count "
        "is even, leaves at least two rounds, and whose two copies fit the limit"
    )


@pytest.mark.parametrize("factor", [2, 4, 8])
def test_repeated_loop_counts_rounds_and_holds_one_copy_of_the_body_per_pass_in_a_round(factor):
    main = main_of(BUFFER_SUM.format(n=64))
    (loop,) = natural_loops(main)
    rewritten = repeated(main, by_factor(main, factor))
    (rounds,) = natural_loops(rewritten)
    loads = [
        item
        for block in rewritten.blocks
        if block.name in rounds.blocks
        for item in block.instructions
        if isinstance(item, Load8)
    ]

    assert (known_passes(rewritten, rounds), len(loads)) == (64 // factor, factor), (
        "the loop should now run passes/factor rounds, each reading as many "
        "bytes as the factor"
    )


def test_tidying_a_repeated_loop_drops_the_counter_nothing_reads_any_more():
    main = main_of(BUFFER_SUM.format(n=64))
    before = {block.name: len(block.params) for block in main.blocks}
    after = {
        block.name: len(block.params) for block in tidied(repeated(main, by_factor(main, 4))).blocks
    }
    (loop,) = natural_loops(main)

    assert after[loop.header] == before[loop.header], (
        "the count of rounds replaces the count of passes, so the header "
        "should carry as many values as before"
    )


def test_repeated_gives_each_copy_the_weight_of_a_round():
    main = main_of(BUFFER_SUM.format(n=64))
    weighted = replace(main, passes=block_weights(main))
    (loop,) = natural_loops(main)
    body = next(name for name in loop.blocks if name != loop.header)
    passes = repeated(weighted, by_factor(weighted, 4)).passes

    assert {passes[name] for name in passes if name.startswith(body)} == {16}, (
        "64 passes in rounds of four run every copy of the body 16 times"
    )


def test_tuning_repeats_the_body_of_a_long_byte_loop():
    source = "create buf 256 allot : main $5a buf 256 walk c@ xor rol8 next ;"
    plain = optimized(source)
    ticks = [
        run_image(a.image, a.org).ticks
        for a in (
            assemble(generate(plain), 0x8000),
            assemble(generate(tuned(plain, DEFAULT)), 0x8000),
        )
    ]

    assert ticks[0] - ticks[1] > 256 * 7, (
        "testing the counter once in several passes should save most of a "
        "DEC and a JP per pass"
    )


def test_small_level_does_not_repeat_loop_bodies():
    source = "create buf 256 allot : main $5a buf 256 walk c@ xor rol8 next ;"
    plain = optimize(lower(parse(source)), SMALL)
    blocks = [len(module.functions["main"].blocks) for module in (plain, tuned(plain, SMALL))]

    assert blocks[1] <= blocks[0], "-Os should not copy the body of a loop"
