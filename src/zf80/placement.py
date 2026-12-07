"""Chooses how a word's values are placed by what its code is estimated to cost."""

from dataclasses import dataclass, replace
from functools import lru_cache

from zf80.instructions import Instruction, Item, Label, size_of
from zf80.ir import Call, Function, Load16, Store16
from zf80.labels import PASSES_PER_ARRIVAL, block_label, is_seldom
from zf80.levels import DEFAULT, Level
from zf80.loops import Loop, dominators, natural_loops
from zf80.regalloc import LOOP_WEIGHT, Allocation, Routines, allocate
from zf80.regcode import register_code
from zf80.slots import in_operands
from zf80.unrolling import known_passes

REMEMBERED = 4096


def placed(
    function: Function, is_entry: bool = True, level: Level = DEFAULT
) -> Allocation | None:
    """Registers for a word's values, or None when three pairs are not enough.

    Addresses of cells are first kept out of HL. Only if that leaves values
    in memory is letting them stay there tried as well, and the cheaper code
    of the two wins. A word that calls a routine which leaves register pairs
    alone is placed with values held in them. If that leaves values in
    memory it is placed once more with those values parked on the stack,
    its addresses where the first placement had them, and again the cheaper
    code wins. The answer for a word is remembered, since tuning asks about
    the same one again and again.
    """
    return _placed(function, tuple(sorted(function.passes.items())), is_entry, level)


@lru_cache(maxsize=REMEMBERED)
def _placed(
    function: Function, passes: tuple[tuple[str, int], ...], is_entry: bool, level: Level
) -> Allocation | None:
    """`passes` is part of what is remembered: two words alike in everything
    else can still weigh their blocks differently."""
    parking = Routines(level.compact_routines)
    holding = replace(parking, hold=True)
    if not any(map(holding.holds_through, _calls(function))):
        return _with_addresses_either_way(function, is_entry, level, parking)[1]
    stay, held = _with_addresses_either_way(function, is_entry, level, holding)
    if held is None:
        return _with_addresses_either_way(function, is_entry, level, parking)[1]
    if not held.spill_slots:
        return held
    parked = allocate(function, is_entry, stay, parking)
    return min(_present(held, parked), key=lambda a: weighted_ticks(a, level))


def _calls(function: Function) -> list[Call]:
    return [
        item for block in function.blocks for item in block.instructions if isinstance(item, Call)
    ]


def _with_addresses_either_way(
    function: Function, is_entry: bool, level: Level, routines: Routines
) -> tuple[bool, Allocation | None]:
    """The cheaper placement of the two, and whether it is the one whose
    addresses may stay in HL."""
    apart = allocate(function, is_entry, routines=routines)
    if not _reaches_cells(function) or (apart is not None and not apart.spill_slots):
        return False, apart
    staying = allocate(function, is_entry, addresses_may_stay_in_hl=True, routines=routines)
    if apart is None or staying is None:
        return staying is not None, apart or staying
    stay = weighted_ticks(staying, level) < weighted_ticks(apart, level)
    return stay, staying if stay else apart


def _present(*allocations: Allocation | None) -> list[Allocation]:
    return [allocation for allocation in allocations if allocation is not None]


def _reaches_cells(function: Function) -> bool:
    return any(
        isinstance(item, Load16 | Store16)
        for block in function.blocks
        for item in block.instructions
    )


SHARE_OF_AN_ARM = 2


@dataclass(frozen=True)
class Estimate:
    """What a word's generated code is estimated to cost."""

    ticks: float
    size: int


def weighted_ticks(allocation: Allocation, level: Level = DEFAULT) -> int:
    """T-states of the generated code, each block counted as often as its
    loops are estimated to run it."""
    return estimate(allocation, level).ticks


def estimate(allocation: Allocation, level: Level = DEFAULT) -> Estimate:
    """The weighted T-states of the generated code and its bytes."""
    code = word_code(allocation, level)
    total = sum(
        item.opcode.ticks * weight
        for item, weight in zip(code, _item_weights(code, label_weights(allocation.function)))
        if isinstance(item, Instruction)
    )
    return Estimate(total, size_of(code))


def word_code(allocation: Allocation, level: Level = DEFAULT) -> list[Item]:
    """The word's code, each spill slot inside the load of it that runs most."""
    code = register_code(allocation, level)
    return in_operands(code, _item_weights(code, label_weights(allocation.function)))


def _item_weights(code: list[Item], weights: dict[str, int]) -> list[int]:
    """How often each item of the code runs for one run of the word."""
    weight = 1
    weighed: list[int] = []
    for item in code:
        if isinstance(item, Label):
            weight = weight_from(item.name, weights, weight)
        weighed.append(weight)
    return weighed


def label_weights(function: Function) -> dict[str, int]:
    """How often the code under each block's label runs for one run of the word."""
    return {
        block_label(function.name, block): weight
        for block, weight in (function.passes or block_weights(function)).items()
    }


def weight_from(label: str, weights: dict[str, int], so_far: int) -> int:
    """What code weighs from a label on. A label that is no block's keeps the
    weight before it, unless it marks code that is seldom reached."""
    if is_seldom(label):
        return so_far // PASSES_PER_ARRIVAL
    return weights.get(label, so_far)


def block_weights(function: Function) -> dict[str, int]:
    """How often each block runs for one run of the word: the product of its
    loops' pass counts, where a count that is not known is taken to be eight.
    A block that a pass of its loop can go round, such as the arm of an IF,
    is taken to run on every second pass."""
    weights = {block.name: 1 for block in function.blocks}
    dominated_by = dominators(function)
    loops = natural_loops(function)
    for loop in loops:
        passes = known_passes(function, loop) or LOOP_WEIGHT
        for block in loop.blocks:
            reached = _reached_as(block, loop, loops)
            on_every_pass = all(reached in dominated_by[latch] for latch in loop.latches)
            weights[block] *= passes if on_every_pass else max(1, passes // SHARE_OF_AN_ARM)
    return weights


def _reached_as(block: str, loop: Loop, loops: list[Loop]) -> str:
    """The block a pass of `loop` has to come through to run `block`: the
    header of the widest loop inside `loop` that holds it, or the block
    itself. A loop inside may run no pass at all without being an arm."""
    inside = [
        other
        for other in loops
        if block in other.blocks and other.blocks < loop.blocks
    ]
    return max(inside, key=lambda other: len(other.blocks)).header if inside else block
