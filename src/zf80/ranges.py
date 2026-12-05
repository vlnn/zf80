"""Bounds on the unsigned value of each cell, found by iterating to a fixed point.

Bounds only ever grow, so the result holds however the program runs. A branch
narrows what it tested for the blocks it alone leads to.
"""

from collections import Counter
from collections.abc import Iterator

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
    Unary,
    Value,
    results,
)
from zf80.loops import dominators, loop_order, predecessors
from zf80.runtime import ROUTINES

Range = tuple[int, int]
Narrowing = tuple[str, Value, Value | None]

CELL_MAX = 0xFFFF
CELL_COUNT = 0x10000
BYTE_MAX = 0xFF
LARGEST_POSITIVE = 0x7FFF
FULL: Range = (0, CELL_MAX)
# LINES is a product that the compiler checks before it becomes one.
PRODUCTS = ("mul", "lines")
PATIENCE = 3
NARROWING_ROUNDS = 3

NONZERO, ZERO, LESS, NOT_LESS, EQUAL, DIFFERENT = (
    "nonzero",
    "zero",
    "less",
    "not-less",
    "equal",
    "different",
)
WHEN_TRUE = {"lt": LESS, "eq": EQUAL}
WHEN_FALSE = {"lt": NOT_LESS, "eq": DIFFERENT}


def value_ranges(function: Function) -> dict[Value, Range]:
    return _Ranges(function).solved()


def unsigned_comparisons(function: Function) -> frozenset[Value]:
    """Tests of order that the carry flag answers: the unsigned ones, and
    the signed ones whose two sides can never be negative where they are
    compared, so that unsigned order is the signed order."""
    ranges = _Ranges(function)
    ranges.solved()
    return frozenset(
        instruction.result
        for block in function.blocks
        for instruction in block.instructions
        if isinstance(instruction, Binary)
        and (
            instruction.op == "ult"
            or instruction.op == "lt"
            and all(
                (bounds := ranges.at(operand, block.name)) is not None
                and never_negative(bounds)
                for operand in (instruction.left, instruction.right)
            )
        )
    )


def never_negative(bounds: Range) -> bool:
    return bounds[1] <= LARGEST_POSITIVE


class _Ranges:
    def __init__(self, function: Function) -> None:
        self._function = function
        self._order = loop_order(function)
        self._blocks = {block.name: block for block in function.blocks}
        self._definition = {
            result: instruction
            for block in function.blocks
            for instruction in block.instructions
            for result in results(instruction)
        }
        self._narrowings = self._narrowings_by_block()
        self._thresholds = sorted({0, LARGEST_POSITIVE, CELL_MAX, *self._compared()})
        self._known: dict[Value, Range] = dict.fromkeys(function.params, FULL)
        self._growths: Counter[Value] = Counter()

    def solved(self) -> dict[Value, Range]:
        while any([self._grow(value, bounds) for value, bounds in self._recomputed()]):
            pass
        for _ in range(NARROWING_ROUNDS):
            for value, bounds in self._recomputed():
                if bounds is not None:
                    self._known[value] = bounds
        return self._known

    def _recomputed(self) -> Iterator[tuple[Value, Range | None]]:
        """Each value's bounds as its definition gives them from the bounds so far."""
        for block in self._order:
            for index, param in enumerate(block.params):
                yield param, self._joined(block, index)
            for instruction in block.instructions:
                yield from self._results_of(instruction, block.name)

    def _results_of(
        self, instruction: Instruction, block: str
    ) -> Iterator[tuple[Value, Range | None]]:
        match instruction:
            case Call(callee, returned, (left, right)) if callee in ROUTINES:
                for op, result in zip(ROUTINES[callee].returns, returned):
                    yield result, self._computed(Binary(op, result, left, right), block)
            case _:
                bounds = self._computed(instruction, block)
                for result in results(instruction):
                    yield result, bounds

    def _grow(self, value: Value, bounds: Range | None) -> bool:
        """Widens what is known to cover `bounds`, in leaps once a value keeps growing."""
        if bounds is None:
            return False
        known = self._known.get(value, bounds)
        low, high = min(known[0], bounds[0]), max(known[1], bounds[1])
        if value in self._known and (low, high) == known:
            return False
        self._growths[value] += 1
        if self._growths[value] > PATIENCE:
            if low < known[0]:
                low = max(t for t in self._thresholds if t <= low)
            if high > known[1]:
                high = min(t for t in self._thresholds if t >= high)
        self._known[value] = (low, high)
        return True

    def _joined(self, block: Block, index: int) -> Range | None:
        arriving = [
            bounds
            for source in self._order
            if isinstance(source.terminator, Jump)
            and source.terminator.target == block.name
            and (bounds := self.at(source.terminator.arguments[index], source.name))
        ]
        if not arriving:
            return None
        return min(low for low, _ in arriving), max(high for _, high in arriving)

    def _computed(self, instruction: Instruction, block: str) -> Range | None:
        match instruction:
            case Const(_, int(value)):
                return value, value
            case Binary(op, _, left, right):
                first, second = self.at(left, block), self.at(right, block)
                if first is None or second is None:
                    return None
                return _combined(op, first, second)
            case Unary(op, _, operand):
                bounds = self.at(operand, block)
                return None if bounds is None else _applied(op, bounds)
            case Load8():
                return 0, BYTE_MAX
            case _:
                return FULL

    def at(self, value: Value, block: str) -> Range | None:
        """What is known of a value inside a block; None while nothing reaches it."""
        bounds = self._known.get(value)
        for kind, subject, other in self._narrowings[block]:
            if bounds is None:
                return None
            if value == subject:
                bounds = self._narrowed(kind, bounds, other, is_subject=True)
            elif value == other:
                bounds = self._narrowed(kind, bounds, subject, is_subject=False)
        return bounds

    def _narrowed(
        self, kind: str, bounds: Range, against: Value | None, is_subject: bool
    ) -> Range | None:
        low, high = bounds
        if kind == NONZERO:
            low = max(low, 1)
        elif kind == ZERO:
            high = min(high, 0)
        else:
            other = self._known.get(against)
            if other is None:
                return None
            low, high = _compared(kind, bounds, other, is_subject)
        return (low, high) if low <= high else None

    def _narrowings_by_block(self) -> dict[str, list[Narrowing]]:
        incoming = predecessors(self._function)
        on_entry = {
            name: list(self._edge_narrowing(sources[0], name))
            for name, sources in incoming.items()
            if len(sources) == 1
        }
        return {
            name: [n for above in sorted(dominated_by) for n in on_entry.get(above, [])]
            for name, dominated_by in dominators(self._function).items()
        }

    def _edge_narrowing(self, source: str, target: str) -> Iterator[Narrowing]:
        branch = self._blocks[source].terminator
        if not isinstance(branch, BranchIfZero) or branch.if_zero == branch.otherwise:
            return
        holds = target == branch.otherwise
        tested = self._definition.get(branch.value)
        if isinstance(tested, Binary) and tested.op in WHEN_TRUE:
            kinds = WHEN_TRUE if holds else WHEN_FALSE
            yield kinds[tested.op], tested.left, tested.right
        else:
            yield (NONZERO if holds else ZERO), branch.value, None

    def _compared(self) -> Iterator[int]:
        for instruction in self._definition.values():
            if isinstance(instruction, Binary) and instruction.op in WHEN_TRUE:
                for operand in (instruction.left, instruction.right):
                    match self._definition.get(operand):
                        case Const(_, int(value)):
                            yield from (v for v in (value - 1, value, value + 1) if 0 <= v <= CELL_MAX)


def _compared(kind: str, bounds: Range, other: Range, is_subject: bool) -> Range:
    low, high = bounds
    signed_order_is_unsigned = never_negative(bounds) and never_negative(other)
    below = (kind == LESS) == is_subject
    if kind in (LESS, NOT_LESS) and signed_order_is_unsigned:
        strict = kind == LESS
        if below:
            high = min(high, other[1] - strict)
        else:
            low = max(low, other[0] + strict)
    elif kind == EQUAL:
        low, high = max(low, other[0]), min(high, other[1])
    elif kind == DIFFERENT and other[0] == other[1]:
        low += low == other[0]
        high -= high == other[0]
    return low, high


def _combined(op: str, left: Range, right: Range) -> Range:
    if op == "add" and left[1] + right[1] <= CELL_MAX:
        return left[0] + right[0], left[1] + right[1]
    if op == "sub" and left[0] >= right[1]:
        return left[0] - right[1], left[1] - right[0]
    if op == "and":
        return 0, min(left[1], right[1])
    if op in ("or", "xor"):
        return 0, (1 << max(left[1], right[1]).bit_length()) - 1
    if op in PRODUCTS and left[1] * right[1] <= CELL_MAX:
        return left[0] * right[0], left[1] * right[1]
    if op == "mulhi":
        return left[0] * right[0] // CELL_COUNT, left[1] * right[1] // CELL_COUNT
    if op == "udiv" and right[0]:
        return left[0] // right[1], left[1] // right[0]
    if op == "umod" and right[0]:
        return 0, min(left[1], right[1] - 1)
    if op == "carry":
        return (left[0] + right[0]) // CELL_COUNT, (left[1] + right[1]) // CELL_COUNT
    if op == "borrow":
        return int(left[1] < right[0]), int(left[0] < right[1])
    return FULL


def _applied(op: str, bounds: Range) -> Range:
    if op == "copy":
        return bounds
    if op == "shr1":
        return bounds[0] >> 1, bounds[1] >> 1
    if op == "widen":
        return bounds[0], min(bounds[1], BYTE_MAX)
    if op == "rol8":
        return 0, BYTE_MAX
    return FULL
