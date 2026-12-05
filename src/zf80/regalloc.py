"""Register allocation over HL, DE and BC by graph colouring.

There is no spilling yet: a function whose values do not fit three pairs is
reported as unallocatable and the caller falls back to static slots.
"""

from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import count

from zf80.ir import (
    Binary,
    Block,
    BranchIfZero,
    Call,
    Const,
    Function,
    Instruction,
    Jump,
    Value,
    defined_values,
    operands,
    results,
)
from zf80.liveness import backwards, live_before_instructions, live_out

REGISTERS = ("HL", "DE", "BC")
DEFAULT_ORDER = ("BC", "DE", "HL")
ACCUMULATOR = "HL"
IN_PLACE_LIMIT = 3


@dataclass(frozen=True)
class Allocation:
    function: Function
    registers: dict[Value, str]
    immediates: dict[Value, int]

    def steps_in_place(self, binary: Binary) -> bool:
        return steps_in_place(binary, self.immediates)


def steps_in_place(binary: Binary, immediates: dict[Value, int]) -> bool:
    return (
        binary.left not in immediates
        and 1 <= immediates.get(binary.right, 0) <= IN_PLACE_LIMIT
    )


def allocate(function: Function) -> Allocation | None:
    if any(isinstance(i, Call) for b in function.blocks for i in b.instructions):
        return None
    legal, immediates = _legalised(function)
    constraints = _Constraints(legal, immediates)
    registers = _coloured(constraints)
    return None if registers is None else Allocation(legal, registers, immediates)


def _legalised(function: Function) -> tuple[Function, dict[Value, int]]:
    immediates = {
        i.result: i.value
        for block in function.blocks
        for i in block.instructions
        if isinstance(i, Const)
    }
    ids = count(max((v.id for v in defined_values(function)), default=-1) + 1)
    blocks = tuple(_legal_block(block, immediates, ids) for block in function.blocks)
    return replace(function, blocks=blocks), immediates


def _legal_block(block: Block, immediates: dict[Value, int], ids) -> Block:
    instructions: list[Instruction] = []

    def in_register(value: Value) -> Value:
        if value not in immediates:
            return value
        loaded = Value(next(ids))
        instructions.append(Const(loaded, immediates[value]))
        return loaded

    for instruction in block.instructions:
        if isinstance(instruction, Binary):
            binary = _constant_on_the_right(instruction, immediates)
            if not steps_in_place(binary, immediates):
                binary = replace(
                    binary,
                    left=in_register(binary.left),
                    right=in_register(binary.right),
                )
            instructions.append(binary)
    terminator = block.terminator
    if isinstance(terminator, BranchIfZero):
        terminator = replace(terminator, value=in_register(terminator.value))
    return replace(
        block,
        instructions=tuple(_steps_sunk(instructions, immediates)),
        terminator=terminator,
    )


def _constant_on_the_right(binary: Binary, immediates: dict[Value, int]) -> Binary:
    if binary.op == "add" and binary.left in immediates:
        return replace(binary, left=binary.right, right=binary.left)
    return binary


def _steps_sunk(
    instructions: list[Instruction], immediates: dict[Value, int]
) -> list[Instruction]:
    """Moves each in-place step below the other uses of its source.

    A step can reuse its source's register only once the source is dead.
    """
    ordered = list(instructions)
    for instruction in instructions:
        if isinstance(instruction, Binary) and steps_in_place(instruction, immediates):
            ordered.remove(instruction)
            ordered.insert(_first_use(ordered, instruction.result), instruction)
    return ordered


def _first_use(instructions: list[Instruction], value: Value) -> int:
    for index, instruction in enumerate(instructions):
        if value in operands(instruction):
            return index
    return len(instructions)


class _Constraints:
    def __init__(self, function: Function, immediates: dict[Value, int]) -> None:
        self.values = [v for v in defined_values(function) if v not in immediates]
        self.interferes: dict[Value, set[Value]] = defaultdict(set)
        self.forbidden: dict[Value, set[str]] = defaultdict(set)
        self.preferred: dict[Value, list[Value | str]] = defaultdict(list)
        self._immediates = immediates
        self._params = {block.name: block.params for block in function.blocks}
        after_block = live_out(function, immediates)
        for block in function.blocks:
            self._block(block, after_block[block.name])

    def _block(self, block: Block, live_after_block: frozenset[Value]) -> None:
        for item, live_after in backwards(block, live_after_block, self._immediates):
            if isinstance(item, Jump):
                self._jump(item)
                continue
            if isinstance(item, Const | Binary):
                self._definition(item.result, live_after)
            if isinstance(item, Binary):
                self._binary(item, live_after)
        entering = live_before_instructions(block, live_after_block, self._immediates)
        for param in block.params:
            self._definition(param, entering | set(block.params))

    def _definition(self, value: Value, live: frozenset[Value]) -> None:
        for other in live - {value}:
            self.interferes[value].add(other)
            self.interferes[other].add(value)

    def _binary(self, binary: Binary, live_after: frozenset[Value]) -> None:
        if steps_in_place(binary, self._immediates):
            self._prefer_same(binary.result, binary.left)
            return
        for survivor in live_after - {binary.result}:
            self.forbidden[survivor].add(ACCUMULATOR)
        if binary.op == "sub":
            self.forbidden[binary.right].add(ACCUMULATOR)
        self.preferred[binary.result].append(ACCUMULATOR)
        if binary.left not in live_after:
            self.preferred[binary.left].append(ACCUMULATOR)

    def _jump(self, jump: Jump) -> None:
        target = self._params[jump.target]
        for argument, param in zip(jump.arguments, target, strict=True):
            if argument not in self._immediates:
                self._prefer_same(argument, param)

    def _prefer_same(self, first: Value, second: Value) -> None:
        self.preferred[first].append(second)
        self.preferred[second].append(first)


def _coloured(constraints: _Constraints) -> dict[Value, str] | None:
    registers: dict[Value, str] = {}
    for value in reversed(_simplification_order(constraints)):
        taken = constraints.forbidden[value] | {
            registers[other]
            for other in constraints.interferes[value]
            if other in registers
        }
        free = [register for register in DEFAULT_ORDER if register not in taken]
        if not free:
            return None
        registers[value] = _choice(value, free, constraints, registers)
    return registers


def _simplification_order(constraints: _Constraints) -> list[Value]:
    remaining = set(constraints.values)
    order = []

    def pressure(value: Value) -> tuple[int, int]:
        neighbours = len(constraints.interferes[value] & remaining)
        return neighbours + len(constraints.forbidden[value]), value.id

    while remaining:
        easiest = min(remaining, key=pressure)
        remaining.remove(easiest)
        order.append(easiest)
    return order


def _choice(
    value: Value,
    free: list[str],
    constraints: _Constraints,
    registers: dict[Value, str],
) -> str:
    for wish in constraints.preferred[value]:
        register = wish if isinstance(wish, str) else registers.get(wish)
        if register in free:
            return register
    return free[0]
