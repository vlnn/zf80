from collections.abc import Container, Iterator

from zf80.ir import (
    Block,
    Function,
    Instruction,
    Terminator,
    Value,
    operands,
    results,
    successors,
)

Item = Instruction | Terminator


def live_out(function: Function, ignored: Container[Value]) -> dict[str, frozenset[Value]]:
    live_in: dict[str, frozenset[Value]] = {b.name: frozenset() for b in function.blocks}
    out: dict[str, frozenset[Value]] = dict(live_in)
    changed = True
    while changed:
        changed = False
        for block in reversed(function.blocks):
            out[block.name] = frozenset().union(
                *(live_in[name] for name in successors(block.terminator))
            )
            entering = _live_into(block, out[block.name], ignored)
            if entering != live_in[block.name]:
                live_in[block.name] = entering
                changed = True
    return out


def backwards(
    block: Block, live_after_block: frozenset[Value], ignored: Container[Value]
) -> Iterator[tuple[Item, frozenset[Value]]]:
    live = set(live_after_block)
    for item in reversed((*block.instructions, block.terminator)):
        yield item, frozenset(live)
        live -= set(_defined(item))
        live |= {value for value in operands(item) if value not in ignored}


def live_before_instructions(
    block: Block, live_after_block: frozenset[Value], ignored: Container[Value]
) -> frozenset[Value]:
    live = live_after_block
    for item, live_after in backwards(block, live_after_block, ignored):
        used = {value for value in operands(item) if value not in ignored}
        live = (live_after - set(_defined(item))) | used
    return live


def _live_into(
    block: Block, live_after_block: frozenset[Value], ignored: Container[Value]
) -> frozenset[Value]:
    return live_before_instructions(block, live_after_block, ignored) - set(block.params)


def _defined(item: Item) -> tuple[Value, ...]:
    return () if isinstance(item, Terminator) else results(item)
