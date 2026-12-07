"""How control runs through one word's machine code, and which registers
are read later at each point of it."""

from zf80.effects import ALL, effect
from zf80.instructions import Instruction, Item, Label

JUMP = "JP nn"
JUMPS = "JP"
RETURN = "RET"
ENDS = (RETURN, "HALT")


def mnemonic_of(item: Item | None) -> str | None:
    return item.opcode.mnemonic if isinstance(item, Instruction) else None


def positions(items: list[Item]) -> dict[str, int]:
    return {item.name: index for index, item in enumerate(items) if isinstance(item, Label)}


def successors(items: list[Item]) -> list[tuple[int, ...] | None]:
    """Where control goes after each item; None where it may leave the word.
    A jump inside the word goes to its target first and then, if it has a
    condition, to what follows it."""
    found = positions(items)

    def after(index: int, item: Item) -> tuple[int, ...] | None:
        mnemonic = mnemonic_of(item) or ""
        falls_through = (index + 1,) if index + 1 < len(items) else None
        if mnemonic in ENDS:
            return ()
        if not mnemonic.startswith(JUMPS):
            return falls_through
        if item.operand not in found or falls_through is None:
            return None
        target = (found[item.operand],)
        return target if mnemonic == JUMP else target + falls_through

    return [after(index, item) for index, item in enumerate(items)]


def live_after(items: list[Item], returned: frozenset[str]) -> list[frozenset[str]]:
    """Registers that may be read after each item before being overwritten."""
    leaving_from = successors(items)
    before: list[frozenset[str]] = [frozenset()] * len(items)
    after: list[frozenset[str]] = [frozenset()] * len(items)
    changed = True
    while changed:
        changed = False
        for index in reversed(range(len(items))):
            leaving = leaving_from[index]
            after[index] = (
                ALL
                if leaving is None
                else frozenset().union(*(before[later] for later in leaving))
            )
            live = _live_before(after[index], mnemonic_of(items[index]), returned)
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
