"""Working a thing out once: a cell that was fetched, and a sum that was made.

**Memory.** A cell or byte that was fetched or stored is known until a
store that may be to the same place, or a call of a word. A routine of
the runtime, a pause among them, leaves it known. Until then a
fetch of it is the value already at hand. Where the ways into a block
bring different values for a cell, the block takes the value as a
parameter, so a cell written on one arm of an IF is still known after it.

Two places are told apart when they are the same address moved by
amounts that do not overlap, or lie inside two different pieces of data.
Anything else may be the same place.

**Sums.** An operation on the same two values as an earlier one that is
always run first is that earlier result.

Both keep values alive for longer, which can cost a register, so each is
offered as a rewrite and kept only where the estimate says it pays.
"""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace

from zf80.addresses import is_place, label_of, offset_of
from zf80.ir import (
    Binary,
    Block,
    BranchIfZero,
    Call,
    Const,
    Function,
    Instruction,
    Jump,
    Load8,
    Load16,
    Store8,
    Store16,
    Value,
    fresh_ids,
    results,
    reverse_postorder,
    substituted,
)
from zf80.loops import dominators, predecessors
from zf80.ranges import FULL, value_ranges
from zf80.runtime import PAGE_WRITE, routine_called

CELL_COUNT = 0x10000
BYTE_MAX = 0xFF
MOST_ROUNDS = 64
MOST_CELLS_TRIED_ALONE = 4
SHARE_OF_AN_ARM = 2
COMMUTATIVE = ("add", "and", "or", "xor", "eq", "mul")
SIZES = {Load8: 1, Store8: 1, Load16: 2, Store16: 2}

Base = Value | str | None


@dataclass(frozen=True)
class Cell:
    """`size` bytes at `base` moved by `offset`. The base is a value, the
    label of a piece of data, or nothing for an address that is a number."""

    base: Base
    offset: int
    size: int

    def may_be(self, other: "Cell", extents: Mapping[str, int]) -> bool:
        """Whether the two can share a byte."""
        if self.base == other.base:
            apart = (other.offset - self.offset) % CELL_COUNT
            return apart < self.size or CELL_COUNT - apart < other.size
        return not (self._lies_inside(extents) and other._lies_inside(extents))

    def _lies_inside(self, extents: Mapping[str, int]) -> bool:
        if not isinstance(self.base, str):
            return False
        return 0 <= self.offset and self.offset + self.size <= extents.get(self.base, 0)


Known = dict[Cell, Value]


def reading_once(function: Function, extents: Mapping[str, int]) -> Function | None:
    """The function with every known cell fetched once, or None when no
    fetch can be spared. `extents` gives the size of each piece of data by
    its label."""
    everything = _Memory(function, extents).rewritten()
    return None if everything is None else everything[0]


def reading_one_cell_once(function: Function, extents: Mapping[str, int]) -> Iterator[Function]:
    """The function with one known cell fetched once and the others as
    they were, for each cell when they are few. A word with no register
    for all of them may have one for the cell that is read most."""
    everything = _Memory(function, extents).rewritten()
    reused = set() if everything is None else everything[1]
    if 1 < len(reused) <= MOST_CELLS_TRIED_ALONE:
        for cell in sorted(reused, key=repr):
            alone = _Memory(function, extents, cell).rewritten()
            if alone is not None:
                yield alone[0]


class _Memory:
    def __init__(
        self, function: Function, extents: Mapping[str, int], only: Cell | None = None
    ) -> None:
        self._function = function
        self._extents = extents
        self._only = only
        self._ids = fresh_ids(function)
        self._blocks = reverse_postorder(function)
        self._arriving = predecessors(function)
        self._by_name = {block.name: block for block in function.blocks}
        self._ranges = value_ranges(function)
        self._addresses = _Addresses(function)
        self._merged_values: dict[tuple[str, Cell], Value] = {}
        self._masked: dict[tuple[str, int], tuple[Value, Value]] = {}
        self._origin: dict[str, str] = {}

    def rewritten(self) -> tuple[Function, set[Cell]] | None:
        """The function with known cells not fetched again, and the cells
        that were reused; None when there are none."""
        leaving = self._solved()
        if leaving is None:
            return None
        same: dict[Value, Value] = {}
        reused: set[Cell] = set()
        blocks = {}
        for block in self._blocks:
            known = self._entering(block, leaving)
            kept = [
                instead
                for index, item in enumerate(block.instructions)
                for instead in self._instead_of(block.name, index, item, known, same, reused)
            ]
            blocks[block.name] = replace(block, instructions=tuple(kept))
        if not same:
            return None
        order = [block.name for block in self._function.blocks if block.name in blocks]
        for (name, cell), value in self._wanted_merges(same, leaving).items():
            self._pass(blocks, order, name, cell, value, leaving)
        rebuilt = replace(
            self._function, blocks=tuple(blocks[name] for name in order), passes=self._passes()
        )
        return substituted(rebuilt, same), reused

    def _passes(self) -> dict[str, int]:
        """A block made between a branch and its target is taken to run on
        every second pass of the branch."""
        passes = self._function.passes
        if not passes:
            return passes
        return passes | {
            between: max(1, passes.get(branching, 1) // SHARE_OF_AN_ARM)
            for between, branching in self._origin.items()
        }

    def _solved(self) -> dict[str, Known] | None:
        """What is known at the end of each block, once that no longer
        changes; None if it does not settle."""
        leaving: dict[str, Known] = {}
        for _ in range(MOST_ROUNDS):
            before = dict(leaving)
            for block in self._blocks:
                known = self._entering(block, leaving)
                for index, item in enumerate(block.instructions):
                    self._instead_of(block.name, index, item, known, {}, set())
                leaving[block.name] = known
            if leaving == before:
                return leaving
        return None

    def _entering(self, block: Block, leaving: dict[str, Known]) -> Known:
        arriving = [leaving[p] for p in self._arriving[block.name] if p in leaving]
        if not arriving:
            return {}
        first, *others = arriving
        known: Known = {}
        for cell, value in first.items():
            values = {value, *(other.get(cell) for other in others)}
            if None in values:
                continue
            if len(values) == 1:
                known[cell] = value
            else:
                known[cell] = self._merged_value(block.name, cell)
        return known

    def _merged_value(self, block: str, cell: Cell) -> Value:
        key = (block, cell)
        if key not in self._merged_values:
            self._merged_values[key] = Value(next(self._ids))
        return self._merged_values[key]

    def _instead_of(
        self,
        block: str,
        index: int,
        item: Instruction,
        known: Known,
        same: dict[Value, Value],
        reused: set[Cell],
    ) -> tuple[Instruction, ...]:
        """Brings `known` up to date with `item`, and gives what is to run
        in its place: nothing for a fetch of a known cell, which is noted
        in `same`, and for a store of what the cell holds."""
        self._forget_values_made_again(item, known)
        match item:
            case Load8(result, address) | Load16(result, address):
                cell = self._cell(item, address)
                if cell in known:
                    same[result] = known[cell]
                    reused.add(cell)
                    return ()
                self._note(known, cell, result)
            case Store8(value, address) | Store16(value, address):
                cell = self._cell(item, address)
                if known.get(cell) == value:
                    return ()
                self._forget_what_may_be(cell, known)
                if cell.size == 2 or self._ranges.get(value, FULL)[1] <= BYTE_MAX:
                    self._note(known, cell, value)
                    return (item,)
                mask, low_byte = self._byte_stored(block, index)
                self._note(known, cell, low_byte)
                return item, Const(mask, BYTE_MAX), Binary("and", low_byte, value, mask)
            case Call(callee) if _may_store(callee):
                known.clear()
        return (item,)

    def _byte_stored(self, block: str, index: int) -> tuple[Value, Value]:
        """The values for 255 and for the byte that the store at `index`
        puts in memory, when what it is given may be wider."""
        if (block, index) not in self._masked:
            self._masked[block, index] = Value(next(self._ids)), Value(next(self._ids))
        return self._masked[block, index]

    def _note(self, known: Known, cell: Cell, value: Value) -> None:
        if self._only in (None, cell):
            known[cell] = value

    def _cell(self, item: Instruction, address: Value) -> Cell:
        base, offset = self._addresses.of(address)
        return Cell(base, offset, SIZES[type(item)])

    def _forget_what_may_be(self, stored: Cell, known: Known) -> None:
        for cell in [cell for cell in known if cell.may_be(stored, self._extents)]:
            del known[cell]

    def _forget_values_made_again(self, item: Instruction, known: Known) -> None:
        """A value made again, on a later pass of a loop, is no longer
        what a cell was noted to hold or where it was noted to be."""
        made = set(results(item))
        for cell in [c for c, value in known.items() if value in made or c.base in made]:
            del known[cell]

    def _wanted_merges(
        self, same: dict[Value, Value], leaving: dict[str, Known]
    ) -> dict[tuple[str, Cell], Value]:
        """The merged values something reads: those a fetch was replaced
        by, and those passed on to another that is read."""
        by_value = {value: key for key, value in self._merged_values.items()}
        wanted: dict[tuple[str, Cell], Value] = {}
        pending = [value for value in same.values() if value in by_value]
        while pending:
            value = pending.pop()
            key = by_value[value]
            if key in wanted:
                continue
            wanted[key] = value
            name, cell = key
            passed = (leaving[p][cell] for p in self._arriving[name])
            pending += [value for value in passed if value in by_value]
        return wanted

    def _pass(
        self,
        blocks: dict[str, Block],
        order: list[str],
        name: str,
        cell: Cell,
        value: Value,
        leaving: dict[str, Known],
    ) -> None:
        """Makes `value` a parameter of the block `name`, handed what the
        cell holds by every block that leads there. One that branches there
        does so by way of a new block, which can hand a value on."""
        blocks[name] = replace(blocks[name], params=(*blocks[name].params, value))
        for arriving in self._arriving[name]:
            block = blocks[arriving]
            if isinstance(block.terminator, BranchIfZero):
                arriving = self._by_way_of(blocks, order, arriving, name)
                block = blocks[arriving]
            jump = block.terminator
            held = leaving[self._origin.get(arriving, arriving)][cell]
            blocks[arriving] = replace(
                block, terminator=replace(jump, arguments=(*jump.arguments, held))
            )

    def _by_way_of(
        self, blocks: dict[str, Block], order: list[str], branching: str, target: str
    ) -> str:
        """The name of a block between `branching` and `target`, made if
        it is not there yet."""
        between = f"{target}.from.{branching}"
        if between not in blocks:
            params = blocks[target].params[: len(self._by_name[target].params)]
            blocks[between] = Block(between, (), (), Jump(target, params))
            order.insert(order.index(target), between)
            test = blocks[branching].terminator
            blocks[branching] = replace(
                blocks[branching],
                terminator=BranchIfZero(
                    test.value,
                    between if test.if_zero == target else test.if_zero,
                    between if test.otherwise == target else test.otherwise,
                ),
            )
            self._origin[between] = branching
        return between


def _may_store(callee: str) -> bool:
    """A word may store anywhere. No routine of the runtime stores where a
    fetch can reach: the frame counter is read through a routine of its
    own. The one that changes the page in the window counts all the same,
    since every address there then holds something else."""
    return routine_called(callee) is None or callee == PAGE_WRITE


class _Addresses:
    """Each address as a base moved by a number."""

    def __init__(self, function: Function) -> None:
        self._definitions = {
            result: item
            for block in function.blocks
            for item in block.instructions
            for result in results(item)
        }

    def of(self, value: Value) -> tuple[Base, int]:
        moved = 0
        while True:
            match self._definitions.get(value):
                case Const(_, int(number)):
                    return None, (number + moved) % CELL_COUNT
                case Const(_, place) if is_place(place):
                    return label_of(place), offset_of(place) + moved
                case Binary("add", _, left, right) if (number := self._number(right)) is not None:
                    value, moved = left, moved + number
                case Binary("add", _, left, right) if (number := self._number(left)) is not None:
                    value, moved = right, moved + number
                case Binary("sub", _, left, right) if (number := self._number(right)) is not None:
                    value, moved = left, moved - number
                case _:
                    return value, moved % CELL_COUNT

    def _number(self, value: Value) -> int | None:
        match self._definitions.get(value):
            case Const(_, int(number)):
                return number
            case _:
                return None


def summed_once(function: Function) -> Function | None:
    """The function with each operation that repeats an earlier one, run
    on every way to it, replaced by that one's result; None when there is
    no such operation."""
    constants = {
        item.result: item.value
        for block in function.blocks
        for item in block.instructions
        if isinstance(item, Const)
    }
    dominated_by = dominators(function)
    first: dict[tuple, tuple[Value, str]] = {}
    same: dict[Value, Value] = {}
    for block in reverse_postorder(function):
        for item in block.instructions:
            if not isinstance(item, Binary):
                continue
            key = _operation(item, constants, same)
            earlier = first.get(key)
            if earlier is not None and earlier[1] in dominated_by[block.name]:
                same[item.result] = earlier[0]
            elif earlier is None:
                first[key] = (item.result, block.name)
    if not same:
        return None
    blocks = tuple(
        replace(
            block,
            instructions=tuple(i for i in block.instructions if not same.keys() & results(i)),
        )
        for block in function.blocks
    )
    return substituted(replace(function, blocks=blocks), same)


def _operation(binary: Binary, constants: dict[Value, object], same: dict[Value, Value]) -> tuple:
    """What tells one operation from another: its name and its two sides,
    a constant by what it is, in either order where the order is free."""

    def side(value: Value) -> object:
        value = same.get(value, value)
        return ("constant", constants[value]) if value in constants else value

    sides = [side(binary.left), side(binary.right)]
    if binary.op in COMMUTATIVE:
        sides.sort(key=repr)
    return (binary.op, *sides)
