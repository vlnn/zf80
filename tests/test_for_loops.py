import pytest

from zf80.compiler import compile_source
from zf80.errors import CompileError
from zf80.harness import run_image
from zf80.levels import DEFAULT, LEVELS
from zf80.lower import lower
from zf80.parser import parse

ALL_LEVELS = [pytest.param(level, id=f"O{level.name}") for level in LEVELS.values()]


def left_by_main(source, level=DEFAULT):
    assembly = compile_source(source, level=level)
    run = run_image(assembly.image, assembly.org)
    count = lower(parse(source)).functions["main"].result_count
    return tuple(run.word(assembly.symbols[f"slot:main.r{k}"]) for k in range(count))


def message_for(source):
    with pytest.raises(CompileError) as raised:
        compile_source(source)
    return raised.value.message


@pytest.mark.parametrize(
    ("source", "left", "why"),
    [
        (
            ": main ( -- n ) 0  0 5 for x  10 * x +  next ;",
            (1234,),
            "FOR should count up from its first number, one pass for each of its count",
        ),
        (
            ": main ( -- n ) 0  3 4 for x  x +  next ;",
            (18,),
            "FOR should start at the first number given, not at 0",
        ),
        (": main ( -- n ) 7  0 0 for x  x +  next ;", (7,), "a count of 0 should run no pass"),
        (
            ": main ( -- n ) 0  0 4 for x by 10  x +  next ;",
            (60,),
            "BY should set the step between passes",
        ),
        (
            ": main ( -- n ) 0  9 3 for x by -1  10 * x +  next ;",
            (987,),
            "a negative BY should count down from the first number",
        ),
        (
            "3 constant wide : main ( -- n ) 0  0 4 for x by wide  x +  next ;",
            (18,),
            "BY should take a constant for its step",
        ),
        (
            ": main ( -- n ) 0  0 3 for row  0 3 for col  row 3 * col + +  next  next ;",
            (36,),
            "an inner loop should read the index of the outer one by its name",
        ),
        (
            ": main ( -- n ) 0  1 3 for a  1 3 for b  a b * +  next  next ;",
            (36,),
            "two indices should be usable in one expression",
        ),
        (
            ": main ( -- n ) 0  3 times  10 2 for x  i x * +  next  next ;",
            (63,),
            "I inside FOR should still be the count of the TIMES around it",
        ),
        (
            ": main ( -- n ) 0  0 3 for x  2 times  x i + +  next  next ;",
            (9,),
            "a FOR index should be readable inside a TIMES within it",
        ),
        (
            "create t 1 c, 2 c, 3 c, : main ( -- n ) 0  t 3 for p  p c@ +  next ;",
            (6,),
            "FOR should walk addresses as well as numbers",
        ),
        (
            "create t 100 , 200 , 300 , : main ( -- n ) 0  t 3 for p by 2  p @ +  next ;",
            (600,),
            "FOR with BY 2 should walk cells",
        ),
        (
            ": sum ( first count -- n ) 0  first count for x  x +  next ; : main ( -- n ) 5 3 sum ;",
            (18,),
            "FOR should take its range from the inputs of a word",
        ),
        (
            "0 value x : main ( -- n m ) 5 to x  0  1 2 for x  x +  next  x ;",
            (3, 5),
            "an index should hide a value of the same name only inside its loop",
        ),
        (
            ": main ( -- n ) 0  0 2 for x  x +  next  5 2 for x  x +  next ;",
            (12,),
            "a name should be free again after its loop",
        ),
        (
            ": main ( -- n ) 0  0 300 for x  x +  next ;",
            (44850,),
            "FOR should run more passes than a byte counts",
        ),
    ],
)
@pytest.mark.parametrize("level", ALL_LEVELS)
def test_for_runs_its_body_with_a_named_index(source, left, why, level):
    assert left_by_main(source, level) == left, why


def test_for_costs_what_a_walk_costs():
    with_for = compile_source("create t 9 allot : main ( -- n ) 0  t 9 for p  p c@ +  next ;")
    with_walk = compile_source("create t 9 allot : main ( -- n ) 0  t 9 walk  c@ +  next ;")
    assert len(with_for.image) == len(with_walk.image), (
        "FOR over bytes should compile to the code WALK compiles to"
    )


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (": main ( -- ) 0 3 for ;", "FOR needs a name for its index"),
        (": main ( -- ) 0 3 for", "FOR needs a name for its index"),
        (": main ( -- ) 0 3 for 5 next ;", "a name cannot be a number"),
        (": main ( -- ) 0 3 for next ;", "FOR needs a name for its index"),
        (": main ( -- ) 0 3 for if next ;", "'if' cannot be used as a name"),
        (": main ( -- ) 0 3 for x drop ;", "'FOR' is not closed with 'NEXT'"),
        (": main ( -- ) 0 3 for x by next ;", "BY needs a number or a constant after it"),
        (": main ( -- ) 0 3 for x by 0 next ;", "BY 0 would never move the index"),
        ("variable v : main ( -- ) 0 3 for x by v next ;", "'v' is not a constant, so BY cannot step by it"),
        (": main ( -- ) 0 3 for x by y next ;", "'y' is not a constant, so BY cannot step by it"),
        (": main ( -- ) 0 3 for x 1 next ;", "FOR body changes the stack depth by 1"),
        (": main ( -- ) 3 for x next ;", "stack underflow at 'for'"),
        (
            ": f ( x -- ) 0 3 for x next ; : main ( -- ) 1 f ;",
            "'x' is already an input of this word",
        ),
        (
            ": main ( -- ) 0 3 for x 0 3 for x next next ;",
            "'x' is already the index of a loop around this one",
        ),
        (": main ( -- ) 0 3 for x next x ;", "unknown word 'x'"),
        (": main ( -- ) 0 3 for x 1 to x next ;", "'x' is the index of a loop, so TO cannot store in it"),
        (": main ( -- ) by ;", "BY belongs after the name of a FOR index"),
    ],
)
def test_for_misused_is_rejected(source, message):
    assert message_for(source) == message, f"{source!r} should be refused with: {message}"


FENCE = "create seen 40 allot : mark ( n -- ) seen + 1 swap c! ; noinline "


@pytest.mark.parametrize(
    ("with_for", "by_hand"),
    [
        ("2 18 for row  row mark  next", "18 times  19 i - mark  next"),
        ("9 8 for row by -1  row mark  next", "8 times  i 2 + mark  next"),
        ("1 4 for rise by 2  rise mark  next", "4 times  7 i 2* - mark  next"),
        ("first 18 for row  row mark  next", "18 times  19 i - mark  next"),
        ("first passes for row  row mark  next", "passes times  19 i - mark  next"),
        ("2 18 for row  7 mark  next", "18 times  7 mark  next"),
        ("2 18 for row  row mark  0 mark  row mark  next", "18 times  19 i - mark  0 mark  19 i - mark  next"),
        ("0 9 for n  0 mark  n 2* mark  1 mark  next", "9 times  0 mark  8 i - 2* mark  1 mark  next"),
        (
            "28 4 for pitch by 6  0 mark  pitch mark  1 mark  next",
            "4 times  0 mark  46 i 6 * - mark  1 mark  next",
        ),
    ],
)
@pytest.mark.parametrize("level", ALL_LEVELS)
def test_for_over_a_range_known_when_compiling_costs_what_times_does(with_for, by_hand, level):
    constants = "2 constant first 18 constant passes "
    size = {
        body: len(compile_source(f"{constants}{FENCE}: main ( -- ) {body} ;", level=level).image)
        for body in (with_for, by_hand)
    }
    assert size[with_for] <= size[by_hand], (
        "FOR should not cost more than TIMES with the index worked out from I by hand"
    )


@pytest.mark.parametrize(
    ("loop", "marked"),
    [
        ("2 18 for row  row mark  next", range(2, 20)),
        ("9 8 for row by -1  row mark  next", range(2, 10)),
        ("1 4 for rise by 2  rise mark  next", (1, 3, 5, 7)),
        ("30 3 for n by -10  n mark  next", (30, 20, 10)),
        ("5 0 for n  n mark  next", ()),
        ("0 3 for a  10 2 for b by 3  a b + mark  next  next", (10, 11, 12, 13, 14, 15)),
        ("2 3 for n  n mark  n 20 + mark  next", (2, 3, 4, 22, 23, 24)),
    ],
)
@pytest.mark.parametrize("level", ALL_LEVELS)
def test_for_over_a_range_known_when_compiling_visits_each_index(loop, marked, level):
    assembly = compile_source(f"{FENCE}: main ( -- ) {loop} ;", level=level)
    run = run_image(assembly.image, assembly.org)
    seen = assembly.symbols["data:seen"]
    visited = tuple(n for n in range(40) if run.memory[seen + n])
    assert visited == tuple(sorted(marked)), f"{loop!r} should give its body each index once"
