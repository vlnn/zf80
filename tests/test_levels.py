from pathlib import Path

import pytest
from programs import PROGRAMS

from zf80.bench import kernel_cost
from zf80.compiler import compile_source
from zf80.harness import run_image
from zf80.ir import successors
from zf80.levels import DEFAULT, FAST, LEVELS, SMALL
from zf80.lower import lower
from zf80.optimize import optimize
from zf80.parser import parse
from zf80.tuning import tuned
from zf80.x80cc_reference import KERNEL_FIGURES

KERNELS = sorted((Path(__file__).parent.parent / "kernels").glob("k_*.zf"))
CHECKSUMS = {figure.name: figure.checksum for figure in KERNEL_FIGURES}
OTHER_LEVELS = [pytest.param(SMALL, id="Os"), pytest.param(FAST, id="O3")]
SCRAMBLE = "create b 1 allot : main b c@ 24 times rol8 7 xor rol8 1 xor rol8 next ;"
BIG_WORD = ": big ( a b -- c ) a b + a xor b and a or b xor a + b - a and b or ; "


def left_by_main(source, level):
    assembly = compile_source(source, level=level)
    run = run_image(assembly.image, assembly.org)
    count = lower(parse(source)).functions["main"].result_count
    return tuple(run.word(assembly.symbols[f"slot:main.r{k}"]) for k in range(count))


def optimized(source, level):
    return optimize(lower(parse(source)), level)


def tuned_main(source, level):
    return tuned(optimized(source, level), level).functions["main"]


def test_levels_are_named_as_their_flags_are():
    assert sorted(LEVELS) == ["2", "3", "s"], (
        "the levels should be -Os, -O2 and -O3, as x80cc names its own"
    )


@pytest.mark.parametrize("level", OTHER_LEVELS)
@pytest.mark.parametrize(("source", "expected"), PROGRAMS)
def test_every_level_computes_the_same_results(level, source, expected):
    assert left_by_main(source, level) == expected, (
        f"-O{level.name} should change how a program is compiled, not what it computes"
    )


@pytest.mark.parametrize("level", OTHER_LEVELS)
@pytest.mark.parametrize("path", KERNELS, ids=lambda path: path.stem)
def test_every_level_returns_each_kernel_checksum(level, path):
    assembly = compile_source(path.read_text(), level=level)

    assert run_image(assembly.image, assembly.org).registers.hl == CHECKSUMS[path.stem], (
        f"{path.stem} should return the x80cc checksum at -O{level.name}"
    )


def suite(level):
    costs = [kernel_cost(path.read_text(), level) for path in KERNELS]
    return sum(cost.ticks for cost in costs), sum(cost.size for cost in costs)


def test_small_is_smaller_and_fast_is_faster_than_the_default():
    (small_ticks, small_size), (ticks, size), (fast_ticks, fast_size) = map(
        suite, (SMALL, DEFAULT, FAST)
    )

    assert (small_size < size, fast_ticks < ticks) == (True, True), (
        "over the kernels, -Os should take fewer bytes than -O2 and -O3 fewer T-states"
    )


@pytest.mark.parametrize(
    ("source", "level", "kept"),
    [
        pytest.param(BIG_WORD + ": main 1 2 big 3 4 big + ;", DEFAULT, [], id="default-inlines-everything"),
        pytest.param(BIG_WORD + ": main 1 2 big 3 4 big + ;", SMALL, ["big"], id="small-calls-a-big-word-used-twice"),
        pytest.param(BIG_WORD + ": main 1 2 big ;", SMALL, [], id="small-inlines-a-word-used-once"),
        pytest.param(": tiny ( a -- b ) 1+ ; : main 1 tiny 2 tiny + ;", SMALL, [], id="small-inlines-a-tiny-word"),
        pytest.param(
            ": wide ( a b c d -- e ) a b + c xor d and a or b xor c + d - a and b or ; "
            ": main 1 2 3 4 wide 5 6 7 8 wide + ;",
            SMALL,
            [],
            id="small-inlines-what-takes-more-than-three-inputs",
        ),
    ],
)
def test_words_stay_calls_only_where_the_level_limits_inlining(source, level, kept):
    functions = optimized(source, level).functions

    assert sorted(name for name in functions if name != "main") == kept, (
        "a word should be kept as a call only when it is used in several places, "
        "is larger than the level's limit and fits three registers each way"
    )


def test_small_uses_the_compact_routines():
    source = "create b 2 allot : main b c@ b 1+ c@ * ;"
    sizes = [len(compile_source(source, level=level).image) for level in (SMALL, DEFAULT)]

    assert sizes[0] < sizes[1] - 20, (
        "-Os should include the looped multiply, which is over 20 bytes shorter"
    )


@pytest.mark.parametrize(
    ("source", "level", "loops_left"),
    [
        pytest.param("create b 4 allot : main 0 b 4 walk c@ + next ;", SMALL, True, id="small-keeps-the-loop"),
        pytest.param("create b 4 allot : main 0 b 4 walk c@ + next ;", DEFAULT, True, id="default-keeps-four-passes-run-once"),
        pytest.param("create b 4 allot : main 0 b 4 walk c@ + next ;", FAST, False, id="fast-writes-out-four-passes"),
        pytest.param(
            "create b 4 allot : main 0 200 times b 4 walk c@ + next next ;",
            DEFAULT,
            True,
            id="default-keeps-the-outer-loop",
        ),
        pytest.param("create b 99 allot : main 0 b 99 walk c@ + next ;", DEFAULT, True, id="default-keeps-ninety-nine-passes"),
        pytest.param(SCRAMBLE, DEFAULT, True, id="default-keeps-twenty-four-longer-passes"),
        pytest.param(SCRAMBLE, FAST, False, id="fast-writes-out-twenty-four-longer-passes"),
        pytest.param(
            "create b 16 allot : main 0 b 16 walk c@ + next ;",
            FAST,
            False,
            id="fast-writes-out-sixteen-passes",
        ),
        pytest.param(
            ": main 0 4 times i + next ;",
            FAST,
            True,
            id="loop-that-could-be-computed-when-compiling",
        ),
        pytest.param(
            "create b 1 allot : main b c@ 3 times 2 times rol8 7 xor next rol8 next ;",
            FAST,
            False,
            id="inner-loop-first-then-the-one-around-it",
        ),
        pytest.param(
            "create b 1 allot : main 0 b c@ times 1+ next ;",
            FAST,
            True,
            id="count-not-known-when-compiling",
        ),
        pytest.param(
            "create b 4 allot : main 0 b 4 walk c@ dup 9 = if drop exit then + next ;",
            FAST,
            True,
            id="loop-with-a-second-way-out",
        ),
    ],
)
def test_loops_with_a_known_count_are_written_out_within_the_level_limit(source, level, loops_left):
    blocks = tuned_main(source, level).blocks
    seen: set[str] = set()
    jumps_back = False
    for block in blocks:
        seen.add(block.name)
        jumps_back = jumps_back or bool(seen.intersection(successors(block.terminator)))

    assert jumps_back == loops_left, (
        "a loop should be replaced by its passes one after another exactly when "
        "its count is known, it has one way out and the copies fit the level's limit"
    )
