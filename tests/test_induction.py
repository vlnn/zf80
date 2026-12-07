from dataclasses import replace

import pytest
from ir_interpreter import data_addresses, run_function
from programs import PROGRAMS

from zf80.addresses import Offset
from zf80.induction import (
    bound_replacements,
    exit_replacements,
    reductions,
    scaled_reductions,
)
from zf80.ir import Binary, Const
from zf80.loops import natural_loops
from zf80.lower import lower
from zf80.optimize import optimize, tidied
from zf80.parser import parse


def optimized(source):
    return optimize(lower(parse(source)))


def rewrites(function):
    for reduced in (*reductions(function), *scaled_reductions(function)):
        yield reduced
        yield from exit_replacements(tidied(reduced))
        yield from bound_replacements(tidied(reduced))
    yield from exit_replacements(function)
    yield from bound_replacements(function)


def holds_where_the_interpreter_puts_data(module, function):
    addresses = data_addresses(module)
    return all(addresses[label] + room <= 0xFFFF for label, room in function.assumes)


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
        if holds_where_the_interpreter_puts_data(module, rewritten)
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
            "create n 8 , : main 0 5 n @ times 3 + next + ;",
            id="steps-of-different-sizes-under-a-count-not-known",
        ),
        pytest.param(
            ": main 0 5 30000 times 3 + next + ;",
            id="steps-that-would-bring-the-other-value-round-again",
        ),
    ],
)
def test_exit_replacement_needs_a_spare_counter_and_a_matching_step(source):
    assert list(exit_replacements(optimized(source).functions["main"])) == [], (
        "exit_replacements should offer nothing here"
    )


STRIKES = (
    "create flags 64 allot create steps 3 c, "
    ": main steps c@ dup 2* begin dup 64 < while 1 over flags + c! over + repeat 2drop flags 6 + c@ ;"
)


def on_pointers(source):
    main = optimized(source).functions["main"]
    return [
        tidied(rewrite)
        for start in (main, *map(tidied, reductions(main)))
        for rewrite in bound_replacements(start)
    ]


def test_bound_replacement_ends_the_loop_on_its_pointer_and_lets_the_index_go():
    (rewritten,) = on_pointers(STRIKES)
    ops = sorted(i.op for i in loop_instructions(rewritten) if isinstance(i, Binary))
    limits = [
        i.value for i in loop_instructions(rewritten) if isinstance(i, Const) and not isinstance(i.value, int)
    ]

    assert (len(header_params(rewritten)), ops, limits) == (1, ["add", "ult"], [Offset("data:flags", 64)]), (
        "the loop should carry only the pointer and run while it is below "
        "the address 64 bytes past the data"
    )


def test_bound_replacement_says_what_it_assumes_of_the_layout():
    (rewritten,) = on_pointers(STRIKES)

    assert rewritten.assumes == (("data:flags", 2 * 255),), (
        "the index starts at twice a step read from a byte, so the data has "
        "to lie that far below the top of memory for the pointer not to wrap"
    )


def test_bound_replacement_with_a_distance_that_is_a_number_assumes_nothing():
    source = (
        "create steps 3 c, "
        ": both ( n -- q ) 0 100 begin over 64 < while n + swap n + swap repeat nip ; "
        ": main steps c@ both ;"
    )
    main = optimized(source).functions["main"]

    assert [rewrite.assumes for rewrite in bound_replacements(main)] == [()], (
        "a value a fixed number above the index can stand in for it with "
        "nothing assumed, since the sums are known not to pass 65535"
    )


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "create flags 64 allot create steps 3 c, "
            ": main 0 steps c@ dup 2* begin dup 64 < while rot over + rot rot 1 over flags + c! over + repeat 2drop ;",
            id="index-read-in-the-body",
        ),
        pytest.param(
            "create flags 64 allot create steps 3 c, 64 c, "
            ": main steps c@ dup 2* begin dup steps 1+ c@ < while 1 over flags + c! over + repeat 2drop flags 6 + c@ ;",
            id="bound-read-from-memory",
        ),
        pytest.param(
            "create flags 64 allot create steps 3 c, "
            ": main steps c@ dup 2* begin dup 64 < while 1 over flags + c! over + 1+ repeat 2drop flags 6 + c@ ;",
            id="pointer-not-stepped-apart",
        ),
        pytest.param(
            "create flags 64 allot create steps 3 , "
            ": main steps @ dup 2* begin dup 64 < while 1 over flags + c! over + repeat 2drop flags 6 + c@ ;",
            id="step-that-may-be-negative",
        ),
    ],
)
def test_bound_replacement_is_not_offered_where_it_could_change_the_loop(source):
    rewritten = on_pointers(source)
    still_on_the_index = [
        f for f in rewritten if any(i.op == "lt" for i in loop_instructions(f) if isinstance(i, Binary))
    ]

    assert rewritten == still_on_the_index, (
        "the loop should keep its test of the index when the index is read "
        "elsewhere, the bound is not a constant, or the order is not unsigned"
    )


READS_CELLS = "create buf 16 allot : main 0 8 times buf i 2* + @ + next ;"
RECORDS = (
    "create p 20 allot "
    ": main 4 times i 3 * p i 5 * + ! i p i 5 * + 2 + ! 7 p i 5 * + 4 + c! next ;"
)


@pytest.mark.parametrize(
    ("source", "expected_variants"),
    [
        pytest.param(READS_AT_INDEX, 0, id="index-not-scaled"),
        pytest.param(READS_CELLS, 1, id="one-scaled-address"),
        pytest.param(RECORDS, 3, id="a-product-and-the-fields-of-one-record"),
        pytest.param(
            "create t 16 allot create step 2 c, "
            ": main 0 begin dup 8 < while dup 2* t + c@ drop step c@ + repeat ;",
            0,
            id="step-not-a-constant",
        ),
        pytest.param(
            ": main 0 8 times i 2* i - + next ;", 0, id="scales-that-cancel"
        ),
    ],
)
def test_scaled_reductions_offers_each_choice_of_families(source, expected_variants):
    variants = list(scaled_reductions(optimized(source).functions["main"]))

    assert len(variants) == expected_variants, (
        f"scaled_reductions should offer {expected_variants} rewrites"
    )


def subtracted_in_the_loop(function):
    constants = {
        i.result: i.value for b in function.blocks for i in b.instructions if isinstance(i, Const)
    }
    return sorted(
        constants[i.right]
        for i in loop_instructions(function)
        if isinstance(i, Binary) and i.op == "sub"
    )


def test_a_scaled_address_is_a_pointer_stepped_by_the_scale():
    (reduced,) = map(tidied, scaled_reductions(optimized(READS_CELLS).functions["main"]))
    labels = [
        i for i in loop_instructions(reduced)
        if isinstance(i, Const) and isinstance(i.value, str)
    ]

    assert (len(header_params(reduced)), subtracted_in_the_loop(reduced), labels) == (
        3,
        [1, 2],
        [],
    ), (
        "the loop should carry counter, total and pointer, take 2 off the "
        "pointer where it took 1 off the counter, and no longer name the buffer"
    )


def test_the_fields_of_a_record_share_one_pointer():
    reduced = tidied(next(scaled_reductions(optimized(RECORDS).functions["main"])))
    additions = [i for i in loop_instructions(reduced) if isinstance(i, Binary) and i.op == "add"]

    assert (len(header_params(reduced)), subtracted_in_the_loop(reduced), len(additions)) == (
        3,
        [1, 3, 5],
        2,
    ), (
        "the loop should carry the counter, three times it and one pointer "
        "to the record, and reach the other two fields by adding to that"
    )


def test_exit_replacement_ends_a_count_on_a_pointer_stepped_by_several():
    (reduced,) = map(tidied, scaled_reductions(optimized(READS_CELLS).functions["main"]))
    (retested,) = map(tidied, exit_replacements(reduced))
    limits = [
        i.value
        for b in retested.blocks
        for i in b.instructions
        if isinstance(i, Const) and not isinstance(i.value, int)
    ]

    assert (len(header_params(retested)), limits) == (2, [Offset("data:buf", 16), "data:buf"]), (
        "the loop should carry only total and pointer, start 16 bytes past "
        "the buffer and end when the pointer is back at its start"
    )
