"""Writing out the passes of a loop that runs a known number of times.

A loop qualifies when its header only tests a counter that starts at a
constant and loses one a pass, and when that test is the only way out. Its
blocks are then copied once per pass, each copy handing its values to the
next, and the counter is a different constant in each.

A loop too long for that can still have its body repeated a few times
between tests of a counter, which then counts rounds of several passes.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass, replace

from zf80.ir import (
    Binary,
    Block,
    BranchIfZero,
    Call,
    Const,
    Function,
    Jump,
    Load8,
    Load16,
    LoadSlot,
    Pop,
    Terminator,
    Value,
    fresh_ids,
    operands,
    results,
    substituted,
    successors,
    with_operands,
    with_results,
)
from zf80.loops import Loop, natural_loops
from zf80.runtime import PAUSE


RUNTIME_INPUTS = Load8 | Load16 | LoadSlot | Pop | Call


# A loop repeated twice can be repeated twice again, and the tuner weighs
# each doubling against the bytes it adds, so no larger factor is offered.
FACTORS = (2,)
COPY_NUMBER = re.compile(r"\.copy(\d+)")
FEWEST_ROUNDS = 2


@dataclass(frozen=True)
class Counted:
    loop: Loop
    passes: int


@dataclass(frozen=True)
class Repeated:
    """A counted loop to be run in rounds of `factor` passes."""

    loop: Loop
    passes: int
    factor: int


def unrollable(function: Function, limit: int) -> Iterator[Counted]:
    """Every counted loop without a loop inside it whose passes, written out,
    fit `limit` instructions.

    A loop that reads no memory and takes only constants from outside is left
    alone: written out it would fold to its result, and computing a loop when
    compiling is ruled out (DESIGN.md, section 2.3).
    """
    loops = natural_loops(function)
    for loop in loops:
        passes = known_passes(function, loop)
        if (
            passes
            and passes * _size(function, loop) <= limit
            and not _holds_another_loop(loop, loops)
            and not _computable_when_compiling(function, loop)
            and not _is_timed_by_hand(function, loop)
        ):
            yield Counted(loop, passes)


def repeatable(function: Function, limit: int) -> Iterator[Repeated]:
    """Every counted loop without a loop inside it, with each factor that
    divides its passes, leaves it a loop, and whose copies of the body fit
    `limit` instructions."""
    loops = natural_loops(function)
    for loop in loops:
        passes = known_passes(function, loop)
        if not passes or _holds_another_loop(loop, loops) or _is_timed_by_hand(function, loop):
            continue
        for factor in FACTORS:
            divides = passes % factor == 0 and passes // factor >= FEWEST_ROUNDS
            if divides and factor * _size(function, loop) <= limit:
                yield Repeated(loop, passes, factor)


def _is_timed_by_hand(function: Function, loop: Loop) -> bool:
    """A loop with a pause in it. Its passes are meant to take the same
    time, which they no longer do once some of them lose the counter's test."""
    return any(
        isinstance(item, Call) and item.callee.startswith(PAUSE)
        for block in function.blocks
        if block.name in loop.blocks
        for item in block.instructions
    )


def _holds_another_loop(loop: Loop, loops: list[Loop]) -> bool:
    return any(other.header in loop.blocks for other in loops if other is not loop)


def _computable_when_compiling(function: Function, loop: Loop) -> bool:
    inside = [block for block in function.blocks if block.name in loop.blocks]
    items = [item for block in inside for item in block.instructions]
    if any(isinstance(item, RUNTIME_INPUTS) for item in items):
        return False
    defined = {v for block in inside for v in block.params}
    defined.update(result for item in items for result in results(item))
    constants = {
        item.result
        for block in function.blocks
        for item in block.instructions
        if isinstance(item, Const)
    }
    entering = [function_block.terminator for function_block in function.blocks if function_block.name in loop.entries]
    read = {
        value
        for item in (*items, *(block.terminator for block in inside), *entering)
        for value in operands(item)
    }
    return read - defined <= constants


def _size(function: Function, loop: Loop) -> int:
    return max(
        1,
        sum(
            len(block.instructions)
            for block in function.blocks
            if block.name in loop.blocks
        ),
    )


def known_passes(function: Function, loop: Loop) -> int | None:
    """How often the loop runs, when that is a constant and the header's test
    of its counter is the only way out."""
    blocks = {block.name: block for block in function.blocks}
    header = blocks[loop.header]
    counter = _tested_parameter(header, loop)
    if counter is None or len(loop.entries) != 1 or _leaves_elsewhere(blocks, loop):
        return None
    definitions = {
        result: item
        for block in function.blocks
        for item in block.instructions
        for result in results(item)
    }
    param = header.params[counter]
    stepped = [blocks[latch].terminator.arguments[counter] for latch in loop.latches]
    if not all(_is_one_less(definitions.get(step), param, definitions) for step in stepped):
        return None
    start = definitions.get(blocks[loop.entries[0]].terminator.arguments[counter])
    return start.value if _is_number(start) and start.value > 0 else None


def _tested_parameter(header: Block, loop: Loop) -> int | None:
    match header:
        case Block(_, params, (), BranchIfZero(value, if_zero, otherwise)) if (
            value in params and if_zero not in loop.blocks and otherwise in loop.blocks
        ):
            return params.index(value)
        case _:
            return None


def _leaves_elsewhere(blocks: dict[str, Block], loop: Loop) -> bool:
    return any(
        target not in loop.blocks
        for name in loop.blocks - {loop.header}
        for target in successors(blocks[name].terminator)
    )


def _is_number(item: object) -> bool:
    return isinstance(item, Const) and isinstance(item.value, int)


def _is_one_less(step: object, param: Value, definitions: dict) -> bool:
    match step:
        case Binary("sub", _, left, right):
            amount = definitions.get(right)
            return left == param and _is_number(amount) and amount.value == 1
        case _:
            return False


def unrolled(function: Function, counted: Counted) -> Function:
    loop = counted.loop
    blocks = [block for block in function.blocks if block.name in loop.blocks]
    header = next(block for block in blocks if block.name == loop.header)
    ids = fresh_ids(function)
    suffixes = [f".pass{number}" for number in range(counted.passes)]
    done = ".done"
    headers = [header.name + suffix for suffix in (*suffixes, done)]
    copies = [
        copy
        for suffix, following in zip(suffixes, headers[1:])
        for copy in _pass(blocks, header, suffix, following, ids)
    ]
    leaving = replace(header, terminator=Jump(header.terminator.if_zero, ()))
    last = _renamed([leaving], done, {}, ids)
    before, after = _around(function, loop)
    entering = [_entering(block, header, headers[0]) for block in before]
    rebuilt = (*entering, *copies, *last, *after)
    carried_out = dict(zip(header.params, last[0].params))
    passes = _passes_of_copies(function, blocks, (*suffixes, done), counted.passes)
    return substituted(replace(function, blocks=rebuilt, passes=passes), carried_out)


def _passes_of_copies(
    function: Function, blocks: list[Block], suffixes: tuple[str, ...], passes: int
) -> dict[str, int]:
    """Each copy runs as often as the loop used to be entered."""
    if not function.passes:
        return {}
    copied = {
        block.name + suffix: max(1, function.passes.get(block.name, passes) // passes)
        for suffix in suffixes
        for block in blocks
    }
    return function.passes | copied


def _around(function: Function, loop: Loop) -> tuple[list[Block], list[Block]]:
    """The blocks outside the loop, split at where the loop begins."""
    start = next(
        index for index, block in enumerate(function.blocks) if block.name in loop.blocks
    )
    outside = [
        (index < start, block)
        for index, block in enumerate(function.blocks)
        if block.name not in loop.blocks
    ]
    return (
        [block for is_before, block in outside if is_before],
        [block for is_before, block in outside if not is_before],
    )


def _pass(
    blocks: list[Block], header: Block, suffix: str, following: str, ids: Iterator[int]
) -> list[Block]:
    """One copy of the loop. Its header goes straight on, since the counter is
    known not to be zero yet, and its way back leads to the next copy."""
    onward = replace(header, terminator=Jump(header.terminator.otherwise, ()))
    this_pass = [onward if block is header else block for block in blocks]
    return _renamed(this_pass, suffix, {header.name: following}, ids)


def _renamed(
    blocks: list[Block], suffix: str, elsewhere: dict[str, str], ids: Iterator[int]
) -> list[Block]:
    """Copies of `blocks` with fresh values and `suffix` after each name, which
    keeps the words a name starts with readable. A jump to a block named in
    `elsewhere` goes where that says."""
    inside = {block.name for block in blocks}
    fresh: dict[Value, Value] = {}
    for block in blocks:
        defined = (*block.params, *(r for item in block.instructions for r in results(item)))
        fresh.update((value, Value(next(ids))) for value in defined)

    def rename(value: Value) -> Value:
        return fresh.get(value, value)

    def target(name: str) -> str:
        if name in elsewhere:
            return elsewhere[name]
        return name + suffix if name in inside else name

    def retargeted(terminator: Terminator) -> Terminator:
        match with_operands(terminator, rename):
            case Jump(name, arguments):
                return Jump(target(name), arguments)
            case BranchIfZero(value, if_zero, otherwise):
                return BranchIfZero(value, target(if_zero), target(otherwise))
            case other:
                return other

    return [
        Block(
            block.name + suffix,
            tuple(map(rename, block.params)),
            tuple(with_results(with_operands(i, rename), rename) for i in block.instructions),
            retargeted(block.terminator),
        )
        for block in blocks
    ]


def _entering(block: Block, header: Block, first: str) -> Block:
    match block.terminator:
        case Jump(target, arguments) if target == header.name:
            return replace(block, terminator=Jump(first, arguments))
        case _:
            return block


def repeated(function: Function, wanted: Repeated) -> Function:
    """The loop with `factor` copies of its body in a row and one test for
    all of them. A new counter counts the rounds; the old one goes on losing
    one a pass for whatever still reads it."""
    loop, factor = wanted.loop, wanted.factor
    blocks = [block for block in function.blocks if block.name in loop.blocks]
    header = next(block for block in blocks if block.name == loop.header)
    ids = fresh_ids(function)
    rounds = Value(next(ids))
    suffixes = _unused_suffixes(function, factor - 1)
    copy_headers = [header.name + suffix for suffix in suffixes]
    tested = Block(
        header.name,
        (*header.params, rounds),
        (),
        replace(header.terminator, value=rounds),
    )
    first = [
        _entering(block, header, copy_headers[0]) for block in blocks if block is not header
    ]
    copies = [
        _pass(blocks, header, suffix, following, ids)
        for suffix, following in zip(suffixes, (*copy_headers[1:], header.name))
    ]
    last = [_counting_a_round(block, header.name, rounds, ids) for block in copies[-1]]
    before, after = _around(function, loop)
    entering = [
        _starting_rounds(block, header.name, wanted.passes // factor, ids) for block in before
    ]
    inside = [tested, *first, *(block for copy in copies[:-1] for block in copy), *last]
    passes = _passes_of_rounds(function, blocks, ("", *suffixes))
    return replace(function, blocks=(*entering, *inside, *after), passes=passes)


def _unused_suffixes(function: Function, wanted: int) -> list[str]:
    """Suffixes for the copies of a loop that no block name carries yet, so
    a loop repeated before can be repeated again."""
    taken = {
        int(number)
        for block in function.blocks
        for number in COPY_NUMBER.findall(block.name)
    }
    first = max(taken, default=0) + 1
    return [f".copy{number}" for number in range(first, first + wanted)]


def _starting_rounds(block: Block, header: str, rounds: int, ids: Iterator[int]) -> Block:
    """A block that enters the loop also says how many rounds it will run."""
    match block.terminator:
        case Jump(target, arguments) if target == header:
            start = Value(next(ids))
            return replace(
                block,
                instructions=(*block.instructions, Const(start, rounds)),
                terminator=Jump(target, (*arguments, start)),
            )
        case _:
            return block


def _counting_a_round(block: Block, header: str, rounds: Value, ids: Iterator[int]) -> Block:
    """A block that goes back to the header takes one round off the count."""
    match block.terminator:
        case Jump(target, arguments) if target == header:
            one, left = Value(next(ids)), Value(next(ids))
            counting = (Const(one, 1), Binary("sub", left, rounds, one))
            return replace(
                block,
                instructions=(*block.instructions, *counting),
                terminator=Jump(target, (*arguments, left)),
            )
        case _:
            return block


def _passes_of_rounds(
    function: Function, blocks: list[Block], suffixes: tuple[str, ...]
) -> dict[str, int]:
    """Every block of the loop, and every copy, runs once a round."""
    if not function.passes:
        return {}
    factor = len(suffixes)
    a_round = {
        block.name + suffix: max(1, function.passes.get(block.name, factor) // factor)
        for suffix in suffixes
        for block in blocks
    }
    return function.passes | a_round
