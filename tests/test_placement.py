import pytest

from zf80.instructions import Instruction, Label
from zf80.labels import block_label
from zf80.loops import loop_depths
from zf80.lower import lower
from zf80.optimize import optimize
from zf80.parser import parse
from zf80.placement import placed, weighted_ticks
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


def test_weighted_ticks_counts_a_loop_eight_times_over():
    allocation = allocate(main_of(": main 0 9 times i + next ;"))
    outside, inside = plain_ticks(allocation, depth=0), plain_ticks(allocation, depth=1)

    assert weighted_ticks(allocation) == outside + 8 * inside, (
        "code inside one loop should weigh eight times its T-states"
    )
