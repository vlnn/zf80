from dataclasses import replace

import pytest
from ir_interpreter import run_function
from programs import PROGRAMS

from zf80.ir import Binary, Load8, Load16, Store8, Store16
from zf80.labels import data_label
from zf80.lower import lower
from zf80.optimize import optimize, tidied
from zf80.parser import parse
from zf80.reuse import Cell, reading_once, reading_one_cell_once, summed_once


def optimized(source):
    return optimize(lower(parse(source)))


def extents_of(module):
    return {data_label(name): len(content) for name, content in module.data.items()}


def rewrites(module, function):
    extents = extents_of(module)
    yield from filter(None, [reading_once(function, extents), summed_once(function)])
    yield from reading_one_cell_once(function, extents)


def count(function, kind):
    return sum(isinstance(i, kind) for b in function.blocks for i in b.instructions)


def read_once(source, word="main"):
    module = optimized(source)
    function = module.functions[word]
    return reading_once(function, extents_of(module)) or function


@pytest.mark.parametrize(("source", "expected"), PROGRAMS)
@pytest.mark.parametrize("tidy", [False, True], ids=["raw", "tidied"])
def test_every_rewrite_preserves_results(source, expected, tidy):
    module = optimized(source)
    results = {
        run_function(
            replace(
                module,
                functions={**module.functions, name: tidied(rewritten) if tidy else rewritten},
            ),
            "main",
        )
        for name, function in module.functions.items()
        for rewritten in rewrites(module, function)
    }

    assert results <= {expected}, f"every reuse of a cell or a sum should still compute {expected}"


MEMORY_PROGRAMS = [
    pytest.param("create x 2 allot : main 5 x ! x @ x @ + ;", (10,), id="stored-then-fetched-twice"),
    pytest.param(
        "create x 4 allot : main 5 x ! 7 x 2 + ! x @ x 2 + @ + x @ + ;",
        (17,),
        id="two-cells-of-one-piece",
    ),
    pytest.param(
        "create x 4 allot : main 5 x ! 7 x 1+ ! x @ ;", (5 + 7 * 256 & 0xFFFF,), id="overlapping-store"
    ),
    pytest.param(
        "create a 2 allot create b 2 allot : main 3 b ! b @ 9 a 2 + ! b @ + ;",
        None,
        id="store-past-the-end-of-another-piece",
    ),
    pytest.param("create c 1 allot : main 300 c c! c c@ ;", (44,), id="byte-of-a-wide-constant"),
    pytest.param(
        "create c 1 allot create n 300 , : main n @ c c! c c@ ;", (44,), id="byte-of-a-wide-value"
    ),
    pytest.param(
        "create left 1 allot "
        ": main 3 left c! 0 6 times left c@ 0= if 8 left c! then left c@ 1- dup left c! + next ;",
        (2 + 1 + 0 + 7 + 6 + 5,),
        id="cell-written-on-one-arm-and-round-a-loop",
    ),
    pytest.param(
        "create v 2 allot : bump ( -- ) v @ 1+ v ! ; noinline "
        ": main 5 v ! v @ bump v @ + ;",
        (11,),
        id="call-between-two-fetches",
    ),
    pytest.param(
        "create t 8 allot "
        ": swap-if ( p -- ) p @ p 2 + @ > if p @ p 2 + @ p ! p 2 + ! then ; "
        ": main 9 t ! 4 t 2 + ! t swap-if t @ 10 * t 2 + @ + ;",
        (49,),
        id="pair-swapped-through-a-pointer",
    ),
    pytest.param(
        "create t 8 allot "
        ": main 1 t ! 2 t 2 + ! 0 t 2 times dup @ rot + swap 2 + next drop t @ + ;",
        (4,),
        id="pointer-that-moves-round-a-loop",
    ),
    pytest.param(
        "create x 2 allot : main 5 x ! x @ 1000 pause x @ + ;", (10,), id="pause-between-two-fetches"
    ),
    pytest.param(
        "create t 4 allot : poke ( p q -- n ) p @ 7 q ! p @ + ; noinline "
        ": main 1 t ! t t poke ;",
        (8,),
        id="store-through-another-pointer-to-the-same-cell",
    ),
]


@pytest.mark.parametrize(("source", "expected"), [p for p in MEMORY_PROGRAMS if p.values[1]])
def test_programs_that_read_what_they_wrote_keep_their_results(source, expected):
    module = optimized(source)
    results = {
        run_function(replace(module, functions={**module.functions, name: tidied(rewritten)}), "main")
        for name, function in module.functions.items()
        for rewritten in (function, *rewrites(module, function))
    }

    assert results == {expected}, f"with or without cells reused the program should give {expected}"


@pytest.mark.parametrize(
    ("source", "word", "kind", "left"),
    [
        pytest.param(
            "create x 2 allot : main 5 x ! x @ x @ + ;", "main", Load16, 0,
            id="a-stored-cell-is-not-fetched",
        ),
        pytest.param(
            ": w ( p -- n ) p @ p 2 + @ > if p @ p 2 + @ + else 0 then ; noinline : main 0 w ;",
            "w", Load16, 2,
            id="cells-fetched-for-a-test-serve-the-arm",
        ),
        pytest.param(
            ": w ( p -- n ) p @ 7 p 2 + ! p @ + ; noinline : main 0 w ;", "w", Load16, 1,
            id="a-store-beside-the-cell-leaves-it-known",
        ),
        pytest.param(
            "create a 2 allot create b 2 allot : main a @ 1 b ! a @ + ;", "main", Load16, 1,
            id="a-store-inside-another-piece-leaves-it-known",
        ),
        pytest.param(
            "create left 1 allot "
            ": main 3 left c! 0 6 times left c@ 0= if 8 left c! then left c@ 1- dup left c! + next ;",
            "main", Load8, 0,
            id="a-byte-written-on-one-arm-is-carried-to-where-the-arms-meet",
        ),
        pytest.param(
            "create c 1 allot create n 300 , : main n @ c c! c c@ ;", "main", Load8, 0,
            id="a-byte-stored-from-a-wide-value-is-that-value-masked",
        ),
    ],
)
def test_a_known_cell_is_not_fetched_again(source, word, kind, left):
    assert count(read_once(source, word), kind) == left, (
        f"{left} fetches should be left once known cells are reused"
    )


@pytest.mark.parametrize(
    ("source", "word"),
    [
        pytest.param(
            ": w ( p q -- n ) p @ 7 q ! p @ + ; noinline : main 0 0 w ;", "w",
            id="store-through-another-pointer",
        ),
        pytest.param(
            "create a 2 allot create b 2 allot : main b @ 9 a 2 + ! b @ + ;", "main",
            id="store-past-the-end-of-another-piece",
        ),
        pytest.param(
            "create v 2 allot : bump ( -- ) v @ 1+ v ! ; noinline : main v @ bump v @ + ;", "main",
            id="call-of-a-word",
        ),
        pytest.param(
            "create x 4 allot : main x @ 7 x 1+ ! x @ + ;", "main", id="store-over-half-the-cell"
        ),
    ],
)
def test_a_cell_that_may_have_changed_is_fetched_again(source, word):
    module = optimized(source)

    assert reading_once(module.functions[word], extents_of(module)) is None, (
        "nothing should be offered where a store or a call may have changed the cell"
    )


def test_a_store_of_what_the_cell_holds_is_dropped():
    rewritten = read_once("create x 2 allot : w ( -- n ) x @ dup x ! x @ + ; noinline : main w ;", "w")

    assert (count(rewritten, Store16), count(rewritten, Load16)) == (0, 1), (
        "storing back the value just fetched from the cell should not be done"
    )


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        pytest.param(Cell("data:a", 0, 2), Cell("data:a", 2, 2), False, id="side-by-side"),
        pytest.param(Cell("data:a", 0, 2), Cell("data:a", 1, 1), True, id="byte-inside-a-cell"),
        pytest.param(Cell("data:a", 0, 2), Cell("data:b", 0, 2), False, id="two-pieces"),
        pytest.param(Cell("data:a", 3, 2), Cell("data:b", 0, 2), True, id="past-the-end-of-a-piece"),
        pytest.param(Cell(None, 0x4000, 1), Cell("data:b", 0, 2), True, id="number-and-piece"),
        pytest.param(Cell(None, 0x4000, 1), Cell(None, 0x4001, 1), False, id="two-numbers"),
        pytest.param(Cell(None, 0xFFFF, 2), Cell(None, 0, 1), True, id="cell-wrapping-to-zero"),
    ],
)
def test_two_places_may_be_the_same_unless_they_are_known_apart(first, second, expected):
    extents = {"data:a": 4, "data:b": 4}

    assert (first.may_be(second, extents), second.may_be(first, extents)) == (expected, expected), (
        "may_be should not depend on which place is asked about the other"
    )


@pytest.mark.parametrize(
    ("source", "word", "additions"),
    [
        pytest.param(": w ( a b -- n ) a b + a b + xor ; noinline : main 1 2 w ;", "w", 1, id="same-sum"),
        pytest.param(": w ( a b -- n ) a b + b a + xor ; noinline : main 1 2 w ;", "w", 1, id="sides-swapped"),
        pytest.param(
            ": w ( a b -- n ) a b + a if b a + xor then ; noinline : main 1 2 w ;", "w", 1,
            id="repeated-on-an-arm",
        ),
    ],
)
def test_a_sum_made_on_every_way_here_is_not_made_again(source, word, additions):
    summed = summed_once(optimized(source).functions[word])

    assert sum(i.op == "add" for b in summed.blocks for i in b.instructions if isinstance(i, Binary)) == additions, (
        f"{additions} addition should be left"
    )


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(": w ( a b -- n ) a b - b a - xor ; noinline : main 1 2 w ;", id="difference-turned-round"),
        pytest.param(
            ": w ( a b -- n ) a if a b + else a b + 1+ then ; noinline : main 1 2 w ;",
            id="made-on-two-arms",
        ),
    ],
)
def test_a_sum_not_made_on_every_way_here_is_made_again(source):
    assert summed_once(optimized(source).functions["w"]) is None, (
        "nothing should be replaced where no earlier result is always there"
    )


def test_each_of_a_few_known_cells_is_also_offered_alone():
    module = optimized("create x 4 allot : main 5 x ! 7 x 2 + ! x @ x 2 + @ + x @ + ;")
    alone = list(reading_one_cell_once(module.functions["main"], extents_of(module)))

    assert sorted(count(rewritten, Load16) for rewritten in alone) == [1, 2], (
        "with two cells known, one rewrite should spare both fetches of the "
        "first and keep the fetch of the second, and the other the reverse"
    )
