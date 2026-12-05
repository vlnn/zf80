"""Induction variables: stepping a value around a loop instead of rebuilding it.

A header parameter that every pass moves by the same amount is an induction
variable. A value built from it by adding or subtracting something the loop
never changes moves in step with it, so it can become a parameter of its own.
"""

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, replace
from itertools import groupby

from zf80.ir import (
    Binary,
    Block,
    BranchIfZero,
    Const,
    Function,
    Instruction,
    Value,
    fresh_ids,
    operands,
    results,
    substituted,
)
from zf80.loops import Loop, natural_loops

PLUS = "plus"
MINUS = "minus"
FROM = "from"
OPPOSITE = {"add": "sub", "sub": "add"}


@dataclass(frozen=True)
class Induction:
    loop: Loop
    param: Value
    index: int
    stepped: Value
    op: str
    amount: Value


@dataclass(frozen=True)
class Derived:
    binary: Binary
    form: str
    source: Value
    other: Value


class _Shape:
    def __init__(self, function: Function) -> None:
        self.function = function
        self.blocks = {block.name: block for block in function.blocks}
        self.definition: dict[Value, Instruction] = {}
        self.home: dict[Value, str] = {}
        self.uses: Counter[Value] = Counter()
        for block in function.blocks:
            self.home.update(dict.fromkeys(block.params, block.name))
            for item in (*block.instructions, block.terminator):
                self.uses.update(operands(item))
            for instruction in block.instructions:
                for result in results(instruction):
                    self.definition[result] = instruction
                    self.home[result] = block.name

    def constant(self, value: Value) -> int | str | None:
        definition = self.definition.get(value)
        return definition.value if isinstance(definition, Const) else None

    def invariant(self, value: Value, loop: Loop) -> bool:
        return self.constant(value) is not None or self.home.get(value) not in loop.blocks

    def identity(self, value: Value) -> int | str | Value:
        constant = self.constant(value)
        return value if constant is None else constant

    def inductions(self, loop: Loop) -> Iterator[Induction]:
        for index, param in enumerate(self.blocks[loop.header].params):
            passed = {
                self.blocks[latch].terminator.arguments[index] for latch in loop.latches
            }
            step = self.definition.get(next(iter(passed)))
            amount = _step_amount(step, param)
            if len(passed) == 1 and amount is not None and self.invariant(amount, loop):
                yield Induction(loop, param, index, step.result, step.op, amount)

    def derived(self, induction: Induction) -> Iterator[Derived]:
        sources = (induction.param, induction.stepped)
        for name in sorted(induction.loop.blocks):
            for item in self.blocks[name].instructions:
                if not isinstance(item, Binary) or item.result == induction.stepped:
                    continue
                for form, source, other in _forms(item):
                    if source in sources and self.invariant(other, induction.loop):
                        yield Derived(item, form, source, other)
                        break


def _step_amount(step: Instruction | None, param: Value) -> Value | None:
    match step:
        case Binary("add" | "sub", _, left, right) if left == param != right:
            return right
        case Binary("add", _, left, right) if right == param != left:
            return left
        case _:
            return None


def _forms(binary: Binary) -> list[tuple[str, Value, Value]]:
    match binary:
        case Binary("add", _, left, right):
            return [(PLUS, left, right), (PLUS, right, left)]
        case Binary("sub", _, left, right):
            return [(MINUS, left, right), (FROM, right, left)]
        case _:
            return []


def reductions(function: Function) -> Iterator[Function]:
    """Every way of turning derived values of one induction variable into
    parameters: all of its families at once, then each family alone."""
    shape = _Shape(function)
    for loop in natural_loops(function):
        for induction in shape.inductions(loop):
            families = _families(shape, induction)
            if families:
                yield _reduced(shape, induction, families)
            if len(families) > 1:
                for family in families:
                    yield _reduced(shape, induction, [family])


def _families(shape: _Shape, induction: Induction) -> list[list[Derived]]:
    def family(derived: Derived) -> tuple[str, str]:
        return derived.form, repr(shape.identity(derived.other))

    members = sorted(shape.derived(induction), key=family)
    return [list(group) for _, group in groupby(members, key=family)]


def _reduced(
    shape: _Shape, induction: Induction, families: list[list[Derived]]
) -> Function:
    ids = fresh_ids(shape.function)
    blocks = dict(shape.blocks)
    loop = induction.loop
    aliases: dict[Value, Value] = {}
    for members in families:
        current, following = Value(next(ids)), Value(next(ids))
        form, other = members[0].form, members[0].other
        header = blocks[loop.header]
        blocks[loop.header] = replace(header, params=(*header.params, current))
        for name in loop.entries:
            start = blocks[name].terminator.arguments[induction.index]
            initial = Value(next(ids))
            invariant, loading = _available(shape, other, ids)
            blocks[name] = _passing(
                blocks[name], initial, (*loading, _formed(form, initial, start, invariant))
            )
        for name in loop.latches:
            blocks[name] = _passing(blocks[name], following)
        op = OPPOSITE[induction.op] if form == FROM else induction.op
        step = Binary(op, following, current, induction.amount)
        home = shape.home[induction.stepped]
        blocks[home] = _with_step_after(blocks[home], induction.stepped, step)
        for member in members:
            aliases[member.binary.result] = (
                current if member.source == induction.param else following
            )
    rebuilt = tuple(
        replace(
            blocks[block.name],
            instructions=tuple(
                i
                for i in blocks[block.name].instructions
                if not aliases.keys() & results(i)
            ),
        )
        for block in shape.function.blocks
    )
    return substituted(replace(shape.function, blocks=rebuilt), aliases)


def _available(
    shape: _Shape, value: Value, ids: Iterator[int]
) -> tuple[Value, tuple[Instruction, ...]]:
    constant = shape.constant(value)
    if constant is None:
        return value, ()
    loaded = Value(next(ids))
    return loaded, (Const(loaded, constant),)


def _formed(form: str, result: Value, start: Value, other: Value) -> Binary:
    if form == PLUS:
        return Binary("add", result, start, other)
    if form == MINUS:
        return Binary("sub", result, start, other)
    return Binary("sub", result, other, start)


def _passing(
    block: Block, argument: Value, computed: tuple[Instruction, ...] = ()
) -> Block:
    jump = block.terminator
    return replace(
        block,
        instructions=(*block.instructions, *computed),
        terminator=replace(jump, arguments=(*jump.arguments, argument)),
    )


def _with_step_after(block: Block, stepped: Value, step: Binary) -> Block:
    position = next(
        index
        for index, instruction in enumerate(block.instructions)
        if stepped in results(instruction)
    )
    instructions = block.instructions
    return replace(
        block,
        instructions=(*instructions[: position + 1], step, *instructions[position + 1 :]),
    )


def exit_replacements(function: Function) -> Iterator[Function]:
    """Every way of ending a counted loop on another induction variable instead,
    which lets the counter go."""
    shape = _Shape(function)
    for loop in natural_loops(function):
        inductions = list(shape.inductions(loop))
        for counter in inductions:
            if not _only_counts(shape, counter):
                continue
            for other in inductions:
                if other != counter and shape.identity(other.amount) == shape.identity(
                    counter.amount
                ):
                    yield _retested(shape, counter, other)


def _only_counts(shape: _Shape, counter: Induction) -> bool:
    header = shape.blocks[counter.loop.header]
    return (
        not header.instructions
        and isinstance(header.terminator, BranchIfZero)
        and header.terminator.value == counter.param
        and len(counter.loop.entries) == 1
        and shape.uses[counter.param] == 2
        and shape.uses[counter.stepped] == len(counter.loop.latches)
    )


def _retested(shape: _Shape, counter: Induction, other: Induction) -> Function:
    """The counter reaches zero exactly when `other` reaches a value fixed at entry."""
    ids = fresh_ids(shape.function)
    loop = counter.loop
    limit, flag = Value(next(ids)), Value(next(ids))
    entry = shape.blocks[loop.entries[0]]
    arguments = entry.terminator.arguments
    op = "sub" if other.op == counter.op else "add"
    at_zero = Binary(op, limit, arguments[other.index], arguments[counter.index])
    header = shape.blocks[loop.header]
    test = header.terminator
    changed = {
        entry.name: replace(entry, instructions=(*entry.instructions, at_zero)),
        header.name: replace(
            header,
            instructions=(Binary("eq", flag, other.param, limit),),
            terminator=BranchIfZero(flag, test.otherwise, test.if_zero),
        ),
    }
    blocks = tuple(changed.get(block.name, block) for block in shape.function.blocks)
    return replace(shape.function, blocks=blocks)
