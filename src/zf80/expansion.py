"""Turns multiplication and division into what the machine can do.

A result whose range is a single number becomes that number. A constant
multiplier becomes shifts and adds, and a power of two as divisor a shift or a
mask. Everything else is a call to the fastest runtime routine that takes
arguments as large as the ranges say these can be.
"""

from dataclasses import replace

from zf80.ir import (
    Binary,
    Block,
    Call,
    Const,
    Function,
    Instruction,
    Unary,
    Value,
    fresh_ids,
    substituted,
)
from zf80.ranges import CELL_MAX, FULL, value_ranges
from zf80.errors import CompileError
from zf80.pauses import delay
from zf80.runtime import DIVIDERS, DOUBLE_MULTIPLIERS, MULTIPLIERS, PAUSE, fastest, pause_for

LINES = "lines"
PRODUCT, HIGH_PRODUCT = "mul", "mulhi"
QUOTIENT, REMAINDER = "udiv", "umod"
FAMILIES = {
    PRODUCT: PRODUCT,
    HIGH_PRODUCT: PRODUCT,
    QUOTIENT: QUOTIENT,
    REMAINDER: QUOTIENT,
}
KNOWN_BY_RANGE = (*FAMILIES, "carry", "borrow")

Partners = dict[tuple[str, Value, Value], dict[str, Value]]


def expanded(function: Function) -> Function:
    expansion = _Expansion(function)
    blocks = tuple(expansion.block(block) for block in function.blocks)
    return substituted(replace(function, blocks=blocks), expansion.same)


def _is_power_of_two(number: int | str | None) -> bool:
    return isinstance(number, int) and number > 0 and number & (number - 1) == 0


class _Expansion:
    def __init__(self, function: Function) -> None:
        self._ranges = value_ranges(function)
        self._constants = {
            i.result: i.value
            for block in function.blocks
            for i in block.instructions
            if isinstance(i, Const)
        }
        self._ids = fresh_ids(function)
        self._computed: set[Value] = set()
        self.same: dict[Value, Value] = {}

    def block(self, block: Block) -> Block:
        block = replace(block, instructions=tuple(map(self._as_a_product, block.instructions)))
        partners = self._partners(block)
        instructions = [
            expanded
            for instruction in block.instructions
            for expanded in self._instruction(instruction, partners)
        ]
        return replace(block, instructions=tuple(instructions))

    def _as_a_product(self, item: Instruction) -> Instruction:
        """LINES is a multiplication, checked while it still says what it
        is: a count known now must not come to more than a cell holds."""
        if not isinstance(item, Binary) or item.op != LINES:
            return item
        count, per_line = self._only_value(item.left), self._only_value(item.right)
        if count is not None and per_line is not None and count * per_line > CELL_MAX:
            raise CompileError(
                f"{count} LINES is {count * per_line} T-states, more than the "
                f"{CELL_MAX} a cell holds"
            )
        return replace(item, op=PRODUCT)

    def _pause(self, call: Call) -> list[Instruction]:
        """A pause of a count known now becomes the code of that exact
        length, which takes no argument when the program runs. A pause of
        nothing is no code, and stays to mark its loop as timed by hand."""
        (count,) = call.arguments
        ticks = self._only_value(count)
        if ticks is None:
            raise CompileError("PAUSE needs a number of T-states that is known when compiling")
        if delay(ticks) is None:
            raise CompileError(
                f"PAUSE cannot take exactly {ticks} T-states; it can take 4, "
                "any even number from 8, 21, 25, and anything from 28"
            )
        return [Call(pause_for(ticks), (), ())]

    def _partners(self, block: Block) -> Partners:
        """Results that one call can deliver together: both cells of a product,
        or the quotient and remainder of one division."""
        partners: Partners = {}
        for item in block.instructions:
            if self._needs_work(item):
                key = (FAMILIES[item.op], item.left, item.right)
                partners.setdefault(key, {})[item.op] = item.result
        return partners

    def _needs_work(self, item: Instruction) -> bool:
        return (
            isinstance(item, Binary)
            and item.op in FAMILIES
            and self._only_value(item.result) is None
        )

    def _instruction(self, item: Instruction, partners: Partners) -> list[Instruction]:
        if isinstance(item, Call) and item.callee == PAUSE:
            return self._pause(item)
        if not isinstance(item, Binary) or item.op not in KNOWN_BY_RANGE:
            return [item]
        if item.result in self._computed:
            return []
        known = self._only_value(item.result)
        if known is not None:
            return [Const(item.result, known)]
        if item.op not in FAMILIES:
            return [item]
        together = partners[FAMILIES[item.op], item.left, item.right]
        if FAMILIES[item.op] == PRODUCT:
            return self._multiplication(item, together)
        return self._division(item, together)

    def _only_value(self, value: Value) -> int | None:
        low, high = self._ranges.get(value, FULL)
        return low if low == high else None

    def _largest(self, value: Value) -> int:
        return self._ranges.get(value, FULL)[1]

    def _fresh(self) -> Value:
        return Value(next(self._ids))

    def _delivered(
        self, item: Binary, together: dict[str, Value], ops: tuple[str, str]
    ) -> tuple[Value, ...]:
        """What one call returns: this instruction's own result, and beside it
        the partner's unless an earlier call has delivered that already."""
        results = tuple(
            item.result if op == item.op else self._still_wanted(together.get(op))
            for op in ops
        )
        self._computed.update(results)
        return results

    def _still_wanted(self, partner: Value | None) -> Value:
        if partner is None or partner in self._computed:
            return self._fresh()
        return partner

    def _needs_both_cells(self, item: Binary, together: dict[str, Value]) -> bool:
        return item.op == HIGH_PRODUCT or (
            HIGH_PRODUCT in together and together[HIGH_PRODUCT] not in self._computed
        )

    def _multiplication(self, item: Binary, together: dict[str, Value]) -> list[Instruction]:
        if self._needs_both_cells(item, together):
            results = self._delivered(item, together, (PRODUCT, HIGH_PRODUCT))
            larger_first = tuple(sorted((item.left, item.right), key=self._largest, reverse=True))
            routine = fastest(DOUBLE_MULTIPLIERS, tuple(map(self._largest, larger_first)))
            return [Call(routine, results, larger_first)]
        for value, multiplier in ((item.left, item.right), (item.right, item.left)):
            if isinstance(self._constants.get(multiplier), int):
                return self._shifts_and_adds(item.result, value, self._constants[multiplier])
        smaller_first = tuple(sorted((item.left, item.right), key=self._largest))
        routine = fastest(MULTIPLIERS, tuple(map(self._largest, smaller_first)))
        return [Call(routine, (item.result,), smaller_first)]

    def _shifts_and_adds(self, result: Value, value: Value, multiplier: int) -> list[Instruction]:
        """Multiplies by a constant, its highest bit first."""
        steps: list[Binary] = []

        def add(left: Value, right: Value) -> Value:
            steps.append(Binary("add", self._fresh(), left, right))
            return steps[-1].result

        product = value
        for bit in f"{multiplier:b}"[1:]:
            product = add(product, product)
            if bit == "1":
                product = add(product, value)
        if not steps:
            self.same[result] = value
            return []
        return [*steps[:-1], replace(steps[-1], result=result)]

    def _division(self, item: Binary, together: dict[str, Value]) -> list[Instruction]:
        divisor = self._constants.get(item.right)
        if _is_power_of_two(divisor):
            return self._shift_or_mask(item, divisor)
        results = self._delivered(item, together, (QUOTIENT, REMAINDER))
        routine = fastest(DIVIDERS, (self._largest(item.left), self._largest(item.right)))
        return [Call(routine, results, (item.left, item.right))]

    def _shift_or_mask(self, item: Binary, divisor: int) -> list[Instruction]:
        if item.op == REMAINDER:
            mask = self._fresh()
            return [Const(mask, divisor - 1), Binary("and", item.result, item.left, mask)]
        halvings = divisor.bit_length() - 1
        if not halvings:
            self.same[item.result] = item.left
            return []
        steps = [item.left, *(self._fresh() for _ in range(halvings - 1)), item.result]
        return [Unary("shr1", after, before) for before, after in zip(steps, steps[1:])]
