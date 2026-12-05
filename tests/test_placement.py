from dataclasses import replace

import pytest

from plain_loops import ONE_BODY_PER_TEST

from zf80.bench import kernel_cost
from zf80.instructions import Instruction, Label
from zf80.labels import block_label
from zf80.loops import loop_depths
from zf80.lower import lower
from zf80.optimize import optimize
from zf80.parser import parse
from zf80.placement import block_weights, placed, weighted_ticks
from zf80.regalloc import allocate
from zf80.regcode import register_code

FETCH_AND_STORE = "create t 40 allot : main t 8 times dup @ 1+ over ! 2 + next drop ;"


def main_of(source):
    return optimize(lower(parse(source))).functions["main"]


def plain_ticks(allocation, depth=None):
    depths = {
        block_label("main", name): level
        for name, level in loop_depths(allocation.function).items()
    }
    current, total = 0, 0
    for item in register_code(allocation):
        if isinstance(item, Label):
            current = depths.get(item.name, current)
        elif isinstance(item, Instruction) and depth in (None, current):
            total += item.opcode.ticks
    return total


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(": main 0 9 times i + next ;", id="no-cells-reached"),
        pytest.param(
            "create t 40 allot : main t 8 times i over ! 2 + next drop ;",
            id="everything-fits-with-the-address-out-of-hl",
        ),
    ],
)
def test_placed_keeps_addresses_out_of_hl_when_that_needs_no_memory(source):
    main = main_of(source)

    assert placed(main) == allocate(main), (
        "placed should settle for keeping addresses out of HL when nothing spills"
    )


def test_placed_lets_an_address_stay_in_hl_when_that_is_cheaper():
    main = main_of(FETCH_AND_STORE)

    assert (bool(allocate(main).spill_slots), placed(main).spill_slots) == (True, ()), (
        "placed should let the pointer share HL with its accesses where keeping "
        "it elsewhere would put a value in memory"
    )


def test_placed_is_never_estimated_dearer_than_either_way_alone():
    main = main_of(FETCH_AND_STORE)
    ways = [allocate(main), allocate(main, addresses_may_stay_in_hl=True)]

    assert weighted_ticks(placed(main)) == min(map(weighted_ticks, ways)), (
        "placed should return the allocation whose code is estimated cheapest"
    )


def test_weighted_ticks_counts_straight_line_code_once():
    allocation = allocate(main_of("create b 2 allot : main b @ 3 + b ! ;"))

    assert weighted_ticks(allocation) == plain_ticks(allocation), (
        "code outside any loop should weigh its plain T-states"
    )


def test_weighted_ticks_counts_a_loop_of_unknown_length_eight_times_over():
    allocation = allocate(main_of("create b 1 allot : main 0 b c@ times 1+ next ;"))
    outside, inside = plain_ticks(allocation, depth=0), plain_ticks(allocation, depth=1)

    assert weighted_ticks(allocation) == outside + 8 * inside, (
        "code inside a loop whose count is not known should weigh eight times its T-states"
    )


def test_weighted_ticks_counts_a_loop_as_often_as_it_is_known_to_run():
    main = main_of("create b 1 allot : main b c@ 9 times 1+ next ;")
    allocation = allocate(replace(main, passes=block_weights(main)))
    outside, inside = plain_ticks(allocation, depth=0), plain_ticks(allocation, depth=1)

    assert weighted_ticks(allocation) == outside + 9 * inside, (
        "code inside a loop that runs nine times should weigh nine times its T-states"
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(": main 1 2 + ;", {1}, id="no-loop"),
        pytest.param("create b 1 allot : main b c@ 9 times 1+ next ;", {1, 9}, id="known-count"),
        pytest.param(
            "create b 1 allot : main 0 b c@ times 1+ next ;",
            {1, 8},
            id="unknown-count-taken-as-eight",
        ),
        pytest.param(
            "create b 1 allot : main b c@ 3 times 5 times 1+ next next ;",
            {1, 3, 15},
            id="nested-counts-multiply",
        ),
        pytest.param(
            "create b 1 allot : main 0 b c@ times 5 times 1+ next next ;",
            {1, 8, 40},
            id="known-inside-unknown",
        ),
        pytest.param(
            "create b 1 allot : main b c@ 100 times dup 5 < if 7 xor then rol8 next ;",
            {1, 100, 50},
            id="an-arm-of-an-if-runs-every-second-pass",
        ),
        pytest.param(
            "create b 1 allot : main b c@ 100 times dup 5 < if 7 xor else 9 + then rol8 next ;",
            {1, 100, 50},
            id="both-arms-of-an-if-else",
        ),
        pytest.param(
            "create b 1 allot : main b c@ 100 times dup 5 < if 6 times rol8 next then 3 + next ;",
            {1, 100, 50, 300},
            id="a-loop-in-an-arm-is-entered-every-second-pass",
        ),
        pytest.param(
            "create b 1 allot : main b c@ 10 times dup 5 < if dup 9 < if 7 xor then 1+ then rol8 next ;",
            {1, 10, 5},
            id="an-arm-inside-an-arm-is-not-halved-twice",
        ),
    ],
)
def test_block_weights_multiply_the_pass_counts_of_the_loops_round_a_block(source, expected):
    assert set(block_weights(main_of(source)).values()) == expected, (
        "a block should weigh the product of its loops' pass counts, eight "
        "standing in for a count that is not known, and half of that where "
        "a pass can go round it"
    )


def test_placed_remembers_its_answer_for_a_word():
    main = main_of(FETCH_AND_STORE)

    assert placed(main) is placed(main), (
        "placed should not allocate the same word twice"
    )


@pytest.mark.parametrize(
    "passes",
    [pytest.param(200, id="one-byte-count"), pytest.param(480, id="count-in-two-nested-bytes")],
)
def test_weighted_ticks_of_a_known_count_loop_is_close_to_what_the_run_takes(passes):
    source = f"create b 1 allot : main b c@ {passes} times rol8 next ;"
    main = main_of(source)
    estimate = weighted_ticks(placed(replace(main, passes=block_weights(main))))
    measured = kernel_cost(source, ONE_BODY_PER_TEST).ticks

    assert abs(estimate - measured) <= measured // 50, (
        "the estimate for a loop whose count is known should be within 2% of the "
        "run, also when the count is kept in two nested bytes whose outer one "
        "is touched once in 256 passes"
    )
