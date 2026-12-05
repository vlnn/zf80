"""Induction variables: stepping a value around a loop instead of rebuilding it.

A header parameter that every pass moves by the same amount is an induction
variable. A value built from it by adding or subtracting something the loop
never changes moves in step with it, so it can become a parameter of its own.
"""

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, replace
from itertools import groupby

from zf80.addresses import Place, label_of, moved, offset_of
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
from zf80.ranges import CELL_COUNT, CELL_MAX, FULL, unsigned_comparisons, value_ranges

# An assumption that a label lies further than this below the top of memory
# would fail for most layouts, so a rewrite that needs it is not offered.
MOST_ROOM_ASSUMED = 0x3FFF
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


def bound_replacements(function: Function) -> Iterator[Function]:
    """Every way of ending a loop that runs while an index is below a
    constant on a pointer instead, which lets the index go.

    The pointer has to move in step with the index and start a constant
    distance from it, so it is below the bound moved by that distance
    exactly when the index is below the bound. That holds as long as
    neither sum passes the top of memory. For a distance that is a number
    this is checked here. For one that is an address only the layout can
    tell, so the rewritten word says what it assumes.
    """
    shape = _Shape(function)
    unsigned = unsigned_comparisons(function)
    ranges = value_ranges(function)
    for loop in natural_loops(function):
        inductions = [found for found in shape.inductions(loop) if found.op == "add"]
        for index in inductions:
            test = _bound_test(shape, index, unsigned)
            if test is None:
                continue
            highest = max(ranges.get(index.param, FULL)[1], shape.constant(test.right))
            for pointer in inductions:
                moved_bound = _moved_bound(shape, index, pointer, test, highest)
                if moved_bound is not None:
                    yield _ending_on(shape, pointer, test, *moved_bound)


def _bound_test(shape: _Shape, index: Induction, unsigned: frozenset[Value]) -> Binary | None:
    """The header's test of the index against a constant, when the header
    does nothing else, leaves the loop when the test fails, and nothing
    but the test and the step reads the index."""
    header = shape.blocks[index.loop.header]
    tests = [item for item in header.instructions if not isinstance(item, Const)]
    match tests, header.terminator:
        case [Binary("lt" | "ult", flag, left, right) as test], BranchIfZero(tested, if_zero):
            reads_in_order = left == index.param and isinstance(shape.constant(right), int)
            as_unsigned = test.op == "ult" or flag in unsigned
            leaves_when_not_below = tested == flag and if_zero not in index.loop.blocks
            only_counts = (
                len(index.loop.entries) == 1
                and shape.uses[index.param] == 2
                and shape.uses[index.stepped] == len(index.loop.latches)
            )
            if reads_in_order and as_unsigned and leaves_when_not_below and only_counts:
                return test
    return None


def _moved_bound(
    shape: _Shape, index: Induction, pointer: Induction, test: Binary, highest: int
) -> tuple[int | Place, tuple[tuple[str, int], ...]] | None:
    """The bound as the pointer sees it, with what that assumes of the
    layout; None when the pointer does not shadow the index or a sum could
    pass the top of memory."""
    in_step = shape.identity(pointer.amount) == shape.identity(index.amount)
    if pointer == index or not in_step:
        return None
    entering = shape.blocks[index.loop.entries[0]].terminator.arguments
    distance = _distance(shape, entering[index.index], entering[pointer.index])
    if distance is None:
        return None
    bound = shape.constant(test.right)
    if isinstance(distance, int):
        fits = 0 <= distance and distance + highest <= CELL_MAX
        return (distance + bound, ()) if fits else None
    room = offset_of(distance) + highest
    if offset_of(distance) < 0 or room > MOST_ROOM_ASSUMED:
        return None
    return moved(distance, bound), ((label_of(distance), room),)


def _distance(shape: _Shape, index_start: Value, pointer_start: Value) -> int | Place | None:
    """How far the pointer starts above the index, when that is a constant."""
    index, pointer = shape.constant(index_start), shape.constant(pointer_start)
    if isinstance(index, int) and isinstance(pointer, int):
        return pointer - index
    if isinstance(index, int) and pointer is not None:
        return moved(pointer, -index)
    match shape.definition.get(pointer_start):
        case Binary("add", _, left, right) if index_start in (left, right):
            other = shape.constant(right if left == index_start else left)
            return other
    return None


def _ending_on(
    shape: _Shape,
    pointer: Induction,
    test: Binary,
    bound: int | Place,
    assumed: tuple[tuple[str, int], ...],
) -> Function:
    ids = fresh_ids(shape.function)
    limit = Value(next(ids))
    header = shape.blocks[pointer.loop.header]
    retested = (
        Const(limit, bound % CELL_COUNT if isinstance(bound, int) else bound),
        Binary("ult", test.result, pointer.param, limit),
    )
    kept = tuple(item for item in header.instructions if item is not test)
    rebuilt = replace(header, instructions=(*kept, *retested))
    blocks = tuple(
        rebuilt if block.name == header.name else block for block in shape.function.blocks
    )
    function = shape.function
    return replace(function, blocks=blocks, assumes=(*function.assumes, *assumed))
