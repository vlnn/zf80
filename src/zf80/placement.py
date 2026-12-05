"""Chooses how a word's values are placed by what its code is estimated to cost."""

from zf80.instructions import Instruction, Label
from zf80.ir import Function, Load16, Store16
from zf80.labels import block_label
from zf80.levels import DEFAULT, Level
from zf80.loops import loop_depths
from zf80.regalloc import LOOP_WEIGHT, Allocation, allocate
from zf80.regcode import register_code


def placed(
    function: Function, is_entry: bool = True, level: Level = DEFAULT
) -> Allocation | None:
    """Registers for a word's values, or None when three pairs are not enough.

    Addresses of cells are first kept out of HL. Only if that leaves values
    in memory is letting them stay there tried as well, and the cheaper code
    of the two wins.
    """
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


def weighted_ticks(allocation: Allocation, level: Level = DEFAULT) -> int:
    """T-states of the generated code, each loop level counted eight times over."""
    name = allocation.function.name
    depths = {
        block_label(name, block): depth
        for block, depth in loop_depths(allocation.function).items()
    }
    depth, total = 0, 0
    for item in register_code(allocation, level):
        if isinstance(item, Label):
            depth = depths.get(item.name, depth)
        elif isinstance(item, Instruction):
            total += item.opcode.ticks * LOOP_WEIGHT**depth
    return total
