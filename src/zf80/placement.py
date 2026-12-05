"""Chooses how a word's values are placed by what its code is estimated to cost."""

from dataclasses import dataclass
from functools import lru_cache

from zf80.instructions import Instruction, Label, size_of
from zf80.ir import Function, Load16, Store16
from zf80.labels import PASSES_PER_ARRIVAL, block_label, is_seldom
from zf80.levels import DEFAULT, Level
from zf80.loops import natural_loops
from zf80.regalloc import LOOP_WEIGHT, Allocation, allocate
from zf80.regcode import register_code
from zf80.unrolling import known_passes

REMEMBERED = 4096


def placed(
    function: Function, is_entry: bool = True, level: Level = DEFAULT
) -> Allocation | None:
    """Registers for a word's values, or None when three pairs are not enough.

    Addresses of cells are first kept out of HL. Only if that leaves values
    in memory is letting them stay there tried as well, and the cheaper code
    of the two wins. The answer for a word is remembered, since tuning asks
    about the same one again and again.
    """
    return _placed(function, tuple(sorted(function.passes.items())), is_entry, level)


@lru_cache(maxsize=REMEMBERED)
def _placed(
    function: Function, passes: tuple[tuple[str, int], ...], is_entry: bool, level: Level
) -> Allocation | None:
    """`passes` is part of what is remembered: two words alike in everything
    else can still weigh their blocks differently."""
    apart = allocate(function, is_entry)
    if not _reaches_cells(function) or (apart is not None and not apart.spill_slots):
        return apart
    staying = allocate(function, is_entry, addresses_may_stay_in_hl=True)
    candidates = [allocation for allocation in (apart, staying) if allocation is not None]
    return min(candidates, key=lambda a: weighted_ticks(a, level), default=None)


def _reaches_cells(function: Function) -> bool:
    return any(
        isinstance(item, Load16 | Store16)
        for block in function.blocks
        for item in block.instructions
    )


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
    function = allocation.function
    weights = {
        block_label(function.name, block): weight
        for block, weight in (function.passes or block_weights(function)).items()
    }
    code = register_code(allocation, level)
    weight, total = 1, 0
    for item in code:
        if isinstance(item, Label):
            weight = _weight_from(item.name, weights, weight)
        elif isinstance(item, Instruction):
            total += item.opcode.ticks * weight
    return Estimate(total, size_of(code))


def _weight_from(label: str, weights: dict[str, int], so_far: int) -> int:
    """What code weighs from a label on. A label that is no block's keeps the
    weight before it, unless it marks code that is seldom reached."""
    if is_seldom(label):
        return so_far // PASSES_PER_ARRIVAL
    return weights.get(label, so_far)


def block_weights(function: Function) -> dict[str, int]:
    """How often each block runs for one run of the word: the product of its
    loops' pass counts, where a count that is not known is taken to be eight."""
    weights = {block.name: 1 for block in function.blocks}
    for loop in natural_loops(function):
        passes = known_passes(function, loop) or LOOP_WEIGHT
        for block in loop.blocks:
            weights[block] *= passes
    return weights
