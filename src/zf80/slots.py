"""Loading and storing a word's spill slots only on the paths that need it.

The allocator keeps a spilled value in memory for its whole life: it is
stored where it is made and loaded before every use. Often the pair it
was made in still holds it at the use, on every path or on some. This
works on the word's machine code, where that can be seen:

- a load goes where the pair holds the slot's value however control
  arrived, and moves to the one path that lost the value where the
  others kept it;
- a store goes where the slot already holds the pair's value, or where
  nothing loads the slot again, and moves to the one branch that does.

A value then stays in its pair on the paths that leave the pair alone and
is in memory on the others. Only spill slots are handled: nothing but the
word's own `LD (nn),pair` and `LD pair,(nn)` reaches them.

Last, a slot's two bytes become the operand of the load of it that runs
most: `LD pair,nn` with the slot's label on the number, 10 T-states where
`LD HL,(nn)` takes 16 and `LD DE,(nn)` 20. The stores write the number.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass

from zf80.effects import effect
from zf80.flow import JUMP, JUMPS, live_after, mnemonic_of, successors
from zf80.instructions import Instruction, Item, Label, instruction
from zf80.labels import is_spill_slot, is_timing

PAIRS = ("BC", "DE", "HL")
LOADS = {f"LD {pair},(nn)": pair for pair in PAIRS}
STORES = {f"LD (nn),{pair}": pair for pair in PAIRS}
MOST_PATHS_GIVEN_A_COPY = 1

Fact = tuple[str, str]
Held = frozenset[Fact]
Access = Callable[[Item], Fact | None]


def loaded(item: Item) -> Fact | None:
    """The spill slot and the pair, when the item loads one into the other."""
    return _access(item, LOADS)


def stored(item: Item) -> Fact | None:
    return _access(item, STORES)


def _access(item: Item, forms: dict[str, str]) -> Fact | None:
    pair = forms.get(mnemonic_of(item))
    return (item.operand, pair) if pair and is_spill_slot(item.operand) else None


def _reaches_a_slot(items: list[Item]) -> bool:
    """Most words spill nothing, and then there is nothing to look for."""
    return any(isinstance(item, Instruction) and is_spill_slot(item.operand) for item in items)


def without_what_is_already_there(items: list[Item]) -> list[Item]:
    """Drops a load into the pair that holds the slot's value on every way
    here, copies another pair that does, and drops a store of what the
    slot holds."""
    if not _reaches_a_slot(items):
        return items
    return [
        instead
        for item, held in zip(items, _held_before(items))
        for instead in _instead_of(item, held)
    ]


def _instead_of(item: Item, held: Held | None) -> list[Item]:
    if held is None:
        return [item]
    if stored(item) in held or loaded(item) in held:
        return []
    wanted = loaded(item)
    holder = next((pair for slot, pair in sorted(held) if wanted and slot == wanted[0]), None)
    return [item] if holder is None else _copied(wanted[1], holder)


def _copied(to: str, source: str) -> list[Item]:
    return [instruction(f"LD {to[0]},{source[0]}"), instruction(f"LD {to[1]},{source[1]}")]


def _held_before(items: list[Item]) -> list[Held | None]:
    """The slots each pair is known to hold the value of on every path to
    each item; None for an item nothing reaches."""
    leaving_from = successors(items)
    before: list[Held | None] = [None] * len(items)
    before[0] = frozenset()
    pending = [0]
    while pending:
        index = pending.pop()
        after = _held_after(before[index], items[index])
        for successor in leaving_from[index] or ():
            known = before[successor]
            merged = after if known is None else known & after
            if merged != known:
                before[successor] = merged
                pending.append(successor)
    return before


def _held_after(held: Held, item: Item) -> Held:
    if not isinstance(item, Instruction):
        return held
    if fact := stored(item):
        return frozenset(known for known in held if known[0] != fact[0]) | {fact}
    if fact := loaded(item):
        return frozenset(known for known in held if known[1] != fact[1]) | {fact}
    written = effect(item.opcode.mnemonic).writes
    return frozenset(
        (slot, pair)
        for slot, pair in held
        if not written.intersection(pair) and slot != item.operand
    )


def without_stores_nothing_loads(items: list[Item]) -> list[Item]:
    if not _reaches_a_slot(items):
        return items
    wanted = _wanted_after(items)
    return [
        item
        for item, later in zip(items, wanted)
        if not ((fact := stored(item)) and fact[0] not in later)
    ]


def _wanted_after(items: list[Item]) -> list[frozenset[str]]:
    """The slots that may be loaded after each item before being stored
    again. None is once the word is left: a call that comes back into it
    has its slots saved round it by the code at the call."""
    leaving_from = successors(items)
    before: list[frozenset[str]] = [frozenset()] * len(items)
    after: list[frozenset[str]] = [frozenset()] * len(items)
    changed = True
    while changed:
        changed = False
        for index in reversed(range(len(items))):
            after[index] = frozenset().union(*(before[later] for later in leaving_from[index] or ()))
            wanted = _wanted_before(after[index], items[index])
            if wanted != before[index]:
                before[index], changed = wanted, True
    return after


def _wanted_before(after: frozenset[str], item: Item) -> frozenset[str]:
    if fact := stored(item):
        return after - {fact[0]}
    if isinstance(item, Instruction) and is_spill_slot(item.operand):
        return after | {item.operand}
    return after


def without_loads_nothing_reads(items: list[Item], returned: frozenset[str]) -> list[Item]:
    if not _reaches_a_slot(items):
        return items
    return [
        item
        for item, read_later in zip(items, live_after(items, returned))
        if not ((fact := loaded(item)) and not read_later.intersection(fact[1]))
    ]


@dataclass(frozen=True)
class _Head:
    """A run of labels and what can arrive at it: `falling` is the item
    control falls in from, `jumping` the jumps that name one of the labels."""

    start: int
    end: int
    falling: int | None
    jumping: tuple[int, ...]


def on_the_paths_that_lack_them(items: list[Item]) -> list[Item]:
    """Moves the first load or store under a label to the one way in that
    arrives without it done, when the other ways arrive with the pair and
    the slot already equal."""
    if not _reaches_a_slot(items):
        return items
    while (moved := _moved_to_a_way_in(items)) is not None:
        items = moved
    return items


def _moved_to_a_way_in(items: list[Item]) -> list[Item] | None:
    leaving_from = successors(items)
    held = [
        None if before is None else _held_after(before, item)
        for item, before in zip(items, _held_before(items))
    ]
    for head in _heads(items, leaving_from):
        for index, fact in _first_accesses(items, head.end):
            place = _way_in_lacking(items, head, fact, held)
            if place is not None:
                return _moved(items, index, place)
    return None


def _heads(items: list[Item], leaving_from: list[tuple[int, ...] | None]) -> Iterator[_Head]:
    arriving: dict[int, list[int]] = {}
    for index, leaving in enumerate(leaving_from):
        for target in (leaving or ())[: 1 if _jumps_inside(items[index], leaving) else 0]:
            arriving.setdefault(target, []).append(index)
    start = 1
    while start < len(items):
        end = start
        while end < len(items) and isinstance(items[end], Label):
            end += 1
        if end > start and not any(is_timing(items[index].name) for index in range(start, end)):
            jumping = tuple(jump for label in range(start, end) for jump in arriving.get(label, ()))
            yield _Head(start, end, _falling_into(start, leaving_from), jumping)
        start = end + 1


def _jumps_inside(item: Item, leaving: tuple[int, ...] | None) -> bool:
    return bool(leaving) and (mnemonic_of(item) or "").startswith(JUMPS)


def _falling_into(start: int, leaving_from: list[tuple[int, ...] | None]) -> int | None:
    before = leaving_from[start - 1]
    return start - 1 if before and before[-1] == start else None


def _first_accesses(items: list[Item], start: int) -> Iterator[tuple[int, Fact]]:
    """The loads and stores of slots that could as well run before the
    instructions that lead up to them from `start`."""
    read: frozenset[str] = frozenset()
    written: frozenset[str] = frozenset()
    touched: set[object] = set()
    for index in range(start, len(items)):
        item = items[index]
        mnemonic = mnemonic_of(item)
        if mnemonic is None or mnemonic.startswith(JUMPS):
            return
        reads, writes = effect(mnemonic)
        if (fact := loaded(item)) and not _stands_in_the_way(fact, read | written, touched):
            yield index, fact
        if (fact := stored(item)) and not _stands_in_the_way(fact, written, touched):
            yield index, fact
        read, written = read | reads, written | writes
        touched.add(item.operand)


def _stands_in_the_way(fact: Fact, registers: frozenset[str], touched: set[object]) -> bool:
    slot, pair = fact
    return slot in touched or bool(registers.intersection(pair))


def _way_in_lacking(
    items: list[Item], head: _Head, fact: Fact, held: list[Held | None]
) -> int | None:
    """Where to put the load or store so that it runs on the ways in that
    lack it: before the label for the way that falls in, before the jump
    for one that jumps. None when no way has it, more than one lacks it,
    or the one lacking it is a jump with a condition."""
    ways = [index for index in (head.falling, *head.jumping) if index is not None]
    reached = [index for index in ways if held[index] is not None]
    lacking = [index for index in reached if fact not in held[index]]
    if not reached or len(lacking) == len(reached) or len(lacking) != MOST_PATHS_GIVEN_A_COPY:
        return None
    (way,) = lacking
    if way == head.falling and way not in head.jumping:
        return head.start
    return way if mnemonic_of(items[way]) == JUMP else None


def _moved(items: list[Item], index: int, place: int) -> list[Item]:
    """`items` with the one at `index` taken out and put before `place`."""
    rest = [(position, item) for position, item in enumerate(items) if position != index]
    return [
        moved
        for position, item in rest
        for moved in ((items[index], item) if position == place else (item,))
    ]


def sunk_to_the_branch_that_loads(items: list[Item]) -> list[Item]:
    """Moves a store past a conditional jump to the one side of it that
    loads the slot again."""
    if not _reaches_a_slot(items):
        return items
    while (moved := _sunk(items)) is not None:
        items = moved
    return items


def _sunk(items: list[Item]) -> list[Item] | None:
    leaving_from = successors(items)
    wanted = _wanted_after(items)
    for index, item in enumerate(items):
        fact = stored(item)
        branch = _branch_after(items, index, fact, leaving_from) if fact else None
        if branch is None:
            continue
        place = _side_that_loads(items, branch, fact[0], leaving_from, wanted)
        if place is not None:
            return _moved(items, index, place)
    return None


def _branch_after(
    items: list[Item], index: int, fact: Fact, leaving_from: list[tuple[int, ...] | None]
) -> int | None:
    """The conditional jump the store's pair and slot reach untouched."""
    slot, pair = fact
    for later in range(index + 1, len(items)):
        mnemonic = mnemonic_of(items[later])
        if mnemonic is None:
            return None
        if mnemonic.startswith(JUMPS):
            leaving = leaving_from[later]
            return later if leaving and len(leaving) == 2 else None
        if effect(mnemonic).writes.intersection(pair) or items[later].operand == slot:
            return None
    return None


def _side_that_loads(
    items: list[Item],
    branch: int,
    slot: str,
    leaving_from: list[tuple[int, ...] | None],
    wanted: list[frozenset[str]],
) -> int | None:
    """Where the store goes: under the labels of the side that loads the
    slot when nothing else arrives there, else just after the jump for
    the side that falls through. None when both sides load it or neither."""
    target, falls_to = leaving_from[branch]
    loads_after_jumping = slot in _wanted_from(items, target, wanted)
    loads_after_falling = slot in _wanted_from(items, falls_to, wanted)
    if loads_after_jumping == loads_after_falling or is_timing(items[branch].operand):
        return None
    if loads_after_falling:
        under = _under_labels_only_reached_from(items, falls_to, branch, leaving_from)
        return falls_to if under is None else under
    return _under_labels_only_reached_from(items, target, branch, leaving_from)


def _wanted_from(items: list[Item], index: int, wanted: list[frozenset[str]]) -> frozenset[str]:
    return _wanted_before(wanted[index], items[index])


def _under_labels_only_reached_from(
    items: list[Item], start: int, only: int, leaving_from: list[tuple[int, ...] | None]
) -> int | None:
    """The place after the labels at `start`, when control gets to them
    from `only` and nowhere else."""
    end = start
    while end < len(items) and isinstance(items[end], Label):
        end += 1
    labels = range(start, end)
    others = [
        index
        for index, leaving in enumerate(leaving_from)
        if index != only and index not in labels and set(leaving or ()).intersection(labels)
    ]
    timed = any(is_timing(items[index].name) for index in labels)
    return None if others or timed or end == start else end


OPERAND_AHEAD = 1


def in_operands(code: list[Item], weights: list[int]) -> list[Item]:
    """`code` with each spill slot inside the load of it that weighs most;
    `weights` says how often each item runs."""
    heaviest: dict[str, int] = {}
    for index, item in enumerate(code):
        if fact := loaded(item):
            best = heaviest.setdefault(fact[0], index)
            if weights[index] > weights[best]:
                heaviest[fact[0]] = index
    chosen = set(heaviest.values())
    return [
        inside
        for index, item in enumerate(code)
        for inside in (_holding_its_slot(item) if index in chosen else (item,))
    ]


def _holding_its_slot(load: Instruction) -> tuple[Item, ...]:
    slot, pair = loaded(load)
    return Label(slot, ahead=OPERAND_AHEAD), instruction(f"LD {pair},nn", 0)


def slots_in_operands(code: list[Item]) -> frozenset[str]:
    """The spill slots that `code` holds inside itself."""
    return frozenset(
        item.name for item in code if isinstance(item, Label) and is_spill_slot(item.name)
    )
