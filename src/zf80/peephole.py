"""Clean-up of one word's machine code, from what its instructions do to registers."""

from collections.abc import Sequence
from itertools import islice, takewhile

from zf80.effects import ALL, effect
from zf80.instructions import Instruction, Item, Label
from zf80.labels import is_timing

SINGLES = "ABCDEHL"
PAIRS = ("BC", "DE", "HL")
COPIES = {
    f"LD {to},{source}": (to, source)
    for to in SINGLES
    for source in SINGLES
    if to != source
}
PLAIN_LOADS = (
    frozenset(COPIES)
    | {f"LD {register},n" for register in SINGLES}
    | {f"LD {pair},nn" for pair in PAIRS}
)
JUMP = "JP nn"
JUMPS = "JP"
RETURN = "RET"
ENDS = (RETURN, "HALT")

Equal = frozenset[frozenset[str]]
NOTHING_KNOWN: Equal = frozenset()


def tidy(items: Sequence[Item], returned: frozenset[str]) -> list[Item]:
    """Drops jumps to the next instruction, copies between registers already
    equal, and loads into registers nothing reads. The first item is the only
    way in from outside, and `returned` are the registers a caller reads after
    a return."""
    items = list(items)
    while True:
        improved = _without_dead_loads(
            _without_repeated_loads(_without_jumps_to_what_follows(items)), returned
        )
        if improved == items:
            return items
        items = improved


def _mnemonic(item: Item) -> str | None:
    return item.opcode.mnemonic if isinstance(item, Instruction) else None


def _without_jumps_to_what_follows(items: list[Item]) -> list[Item]:
    return [
        item
        for index, item in enumerate(items)
        if not _jumps_to_what_follows(items, index)
    ]


def _jumps_to_what_follows(items: list[Item], index: int) -> bool:
    item = items[index]
    if not (_mnemonic(item) or "").startswith(JUMPS) or is_timing(item.operand):
        return False
    following = islice(items, index + 1, None)
    labels = takewhile(lambda later: isinstance(later, Label), following)
    return item.operand in {label.name for label in labels}


def _positions(items: list[Item]) -> dict[str, int]:
    return {item.name: index for index, item in enumerate(items) if isinstance(item, Label)}


def _successors(items: list[Item]) -> list[tuple[int, ...] | None]:
    """Where control goes after each item; None where it may leave the word."""
    positions = _positions(items)

    def after(index: int, item: Item) -> tuple[int, ...] | None:
        mnemonic = _mnemonic(item) or ""
        falls_through = (index + 1,) if index + 1 < len(items) else None
        if mnemonic in ENDS:
            return ()
        if not mnemonic.startswith(JUMPS):
            return falls_through
        if item.operand not in positions or falls_through is None:
            return None
        target = (positions[item.operand],)
        return target if mnemonic == JUMP else target + falls_through

    return [after(index, item) for index, item in enumerate(items)]


def _without_repeated_loads(items: list[Item]) -> list[Item]:
    known = _equal_before(items)
    return [
        item
        for item, equal in zip(items, known)
        if not _copies_equals(item, equal)
    ]


def _copies_equals(item: Item, equal: Equal | None) -> bool:
    copy = COPIES.get(_mnemonic(item))
    return copy is not None and equal is not None and frozenset(copy) in equal


def _equal_before(items: list[Item]) -> list[Equal | None]:
    """Pairs of registers holding the same byte on every path to each item;
    None for an item nothing reaches."""
    successors = _successors(items)
    before: list[Equal | None] = [None] * len(items)
    before[0] = NOTHING_KNOWN
    pending = [0]
    while pending:
        index = pending.pop()
        after = _equal_after(before[index], _mnemonic(items[index]))
        for successor in successors[index] or ():
            known = before[successor]
            merged = after if known is None else known & after
            if merged != known:
                before[successor] = merged
                pending.append(successor)
    return before


def _equal_after(equal: Equal, mnemonic: str | None) -> Equal:
    if mnemonic is None:
        return equal
    written = effect(mnemonic).writes
    kept = frozenset(pair for pair in equal if not pair & written)
    if mnemonic not in COPIES:
        return kept
    to, source = COPIES[mnemonic]
    same = {source} | {other for pair in kept if source in pair for other in pair}
    return kept | {frozenset((to, other)) for other in same}


def _without_dead_loads(items: list[Item], returned: frozenset[str]) -> list[Item]:
    live = _live_after(items, returned)
    return [
        item
        for item, read_later in zip(items, live)
        if not _loads_unread(item, read_later)
    ]


def _loads_unread(item: Item, read_later: frozenset[str]) -> bool:
    mnemonic = _mnemonic(item)
    return mnemonic in PLAIN_LOADS and not effect(mnemonic).writes & read_later


def _live_after(items: list[Item], returned: frozenset[str]) -> list[frozenset[str]]:
    """Registers that may be read after each item before being overwritten."""
    successors = _successors(items)
    before: list[frozenset[str]] = [frozenset()] * len(items)
    after: list[frozenset[str]] = [frozenset()] * len(items)
    changed = True
    while changed:
        changed = False
        for index in reversed(range(len(items))):
            leaving = successors[index]
            after[index] = (
                ALL
                if leaving is None
                else frozenset().union(*(before[later] for later in leaving))
            )
            live = _live_before(after[index], _mnemonic(items[index]), returned)
            if live != before[index]:
                before[index], changed = live, True
    return after


def _live_before(
    after: frozenset[str], mnemonic: str | None, returned: frozenset[str]
) -> frozenset[str]:
    if mnemonic is None:
        return after
    if mnemonic == RETURN:
        return returned
    reads, writes = effect(mnemonic)
    return after - writes | reads
