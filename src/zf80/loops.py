"""Dominators and natural loops of a function's blocks."""

from dataclasses import dataclass

from zf80.ir import Block, Function, reverse_postorder, successors


@dataclass(frozen=True)
class Loop:
    header: str
    blocks: frozenset[str]
    latches: tuple[str, ...]
    entries: tuple[str, ...]


def predecessors(function: Function) -> dict[str, list[str]]:
    reachable = reverse_postorder(function)
    incoming: dict[str, list[str]] = {block.name: [] for block in reachable}
    for block in reachable:
        for target in successors(block.terminator):
            incoming[target].append(block.name)
    return incoming


def dominators(function: Function) -> dict[str, frozenset[str]]:
    order = [block.name for block in reverse_postorder(function)]
    incoming = predecessors(function)
    everything = frozenset(order)
    dominated_by = {name: everything for name in order}
    dominated_by[order[0]] = frozenset({order[0]})
    changed = True
    while changed:
        changed = False
        for name in order[1:]:
            common = frozenset.intersection(*(dominated_by[p] for p in incoming[name]))
            updated = common | {name}
            if updated != dominated_by[name]:
                dominated_by[name], changed = updated, True
    return dominated_by


def natural_loops(function: Function) -> list[Loop]:
    """Loops with a single entry block, the innermost of any nest first."""
    order = [block.name for block in reverse_postorder(function)]
    incoming = predecessors(function)
    dominated_by = dominators(function)
    loops = [
        _loop(header, latches, incoming)
        for header in order
        if (latches := [p for p in incoming[header] if header in dominated_by[p]])
    ]
    return sorted(loops, key=lambda loop: (len(loop.blocks), order.index(loop.header)))


def _loop(header: str, latches: list[str], incoming: dict[str, list[str]]) -> Loop:
    blocks = {header}
    pending = list(latches)
    while pending:
        name = pending.pop()
        if name not in blocks:
            blocks.add(name)
            pending += incoming[name]
    entries = tuple(p for p in incoming[header] if p not in blocks)
    return Loop(header, frozenset(blocks), tuple(latches), entries)


def loop_depths(function: Function) -> dict[str, int]:
    """How many loops surround each block."""
    loops = natural_loops(function)
    return {
        block.name: sum(block.name in loop.blocks for loop in loops)
        for block in function.blocks
    }


def loop_order(function: Function) -> list[Block]:
    """A reverse postorder that keeps each loop together, right after its header."""
    by_name = {block.name: block for block in function.blocks}
    loops = natural_loops(function)
    visited: set[str] = set()
    postorder: list[Block] = []

    def shared_loops(name: str, successor: str) -> int:
        return sum(name in loop.blocks and successor in loop.blocks for loop in loops)

    def visit(name: str) -> None:
        if name in visited:
            return
        visited.add(name)
        leaving_first = sorted(
            successors(by_name[name].terminator),
            key=lambda successor: shared_loops(name, successor),
        )
        for successor in leaving_first:
            visit(successor)
        postorder.append(by_name[name])

    visit(function.blocks[0].name)
    return postorder[::-1]
