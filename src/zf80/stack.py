"""How deep a program's stack can go, read off its machine code.

Every way through the calls is followed from where the program starts,
counting what is pushed and the two bytes of each return address. A frame
interrupt can come at the deepest point, so it adds its own. A call
through a vector counts for the deepest word whose address the program
takes, since IS may have pointed the vector at any of them.

A word that can reach itself, or a loop that pushes on every pass, has no
bound, and then no number is given.
"""

from collections.abc import Iterable

from zf80.instructions import Instruction, Item, Label
from zf80.labels import INTERRUPT_HANDLER, START_LABEL

RETURN_ADDRESS = 2
PAIR = 2
JUMP = "JP nn"
ALWAYS_LEAVE = (JUMP, "JR e", "RET")
BRANCHES = ("JP", "JR", "DJNZ")
DEEPEST_FOLLOWED = 0x4000


class _NoBound(Exception):
    pass


def stack_need(items: Iterable[Item], start: str = START_LABEL) -> int | None:
    """The most bytes the stack holds at once in a program that starts at
    the label `start`, or None when nothing bounds it."""
    code = _Code(list(items))
    try:
        return code.need_from(start) + code.interrupt()
    except _NoBound:
        return None


class _Code:
    def __init__(self, items: list[Item]) -> None:
        self._items = items
        self._at = {
            item.name: index
            for index, item in enumerate(items)
            if isinstance(item, Label) and not item.ahead
        }
        self._behind_vectors = self._addresses_taken()
        self._needs: dict[int, int] = {}
        self._entered: set[int] = set()

    def need_from(self, label: str) -> int:
        return self._need(self._at[label]) if label in self._at else 0

    def interrupt(self) -> int:
        if INTERRUPT_HANDLER not in self._at:
            return 0
        return RETURN_ADDRESS + self.need_from(INTERRUPT_HANDLER)

    def _addresses_taken(self) -> list[int]:
        """Where the words are whose address something other than a call
        or a jump holds."""
        return sorted(
            {
                self._at[item.operand]
                for item in self._items
                if isinstance(item, Instruction)
                and isinstance(item.operand, str)
                and item.operand in self._at
                and not _mnemonic(item).startswith(("CALL", *BRANCHES))
                and item.operand.startswith("word:")
            }
        )

    def _need(self, entry: int) -> int:
        """The deepest the stack gets below where it is at `entry`, until
        what is entered there returns."""
        if entry in self._needs:
            return self._needs[entry]
        if entry in self._entered:
            raise _NoBound
        self._entered.add(entry)
        deepest = 0
        depth_at: dict[int, int] = {}
        pending = [(entry, 0)]
        while pending:
            index, depth = pending.pop()
            if index >= len(self._items) or depth_at.get(index, -1) >= depth:
                continue
            if depth > DEEPEST_FOLLOWED:
                raise _NoBound
            depth_at[index] = depth
            after, reached = self._step(index, depth)
            deepest = max(deepest, reached)
            pending += after
        self._entered.discard(entry)
        self._needs[entry] = deepest
        return deepest

    def _step(self, index: int, depth: int) -> tuple[list[tuple[int, int]], int]:
        """Where control goes from the item at `index` and how deep the
        stack is there, and the deepest it gets on account of the item."""
        item = self._items[index]
        mnemonic = _mnemonic(item)
        onward = [(index + 1, depth)]
        if mnemonic.startswith("PUSH"):
            return [(index + 1, depth + PAIR)], depth + PAIR
        if mnemonic.startswith("POP"):
            return [(index + 1, depth - PAIR)], depth
        if mnemonic.startswith("CALL"):
            called = max(map(self._need, self._targets(index)), default=0)
            return onward, depth + RETURN_ADDRESS + called
        if mnemonic.startswith("RET"):
            return ([] if mnemonic == "RET" else onward), depth
        if mnemonic.startswith(BRANCHES):
            jumped = [(target, depth) for target in self._targets(index)]
            return (jumped if mnemonic in ALWAYS_LEAVE else jumped + onward), depth
        return onward, depth

    def _targets(self, index: int) -> list[int]:
        """Where a call or jump leads. One to a vector leads wherever the
        vector's own jump can be pointed."""
        operand = self._items[index].operand
        if operand not in self._at:
            return []
        target = self._at[operand]
        return [target, *self._behind_vectors] if self._is_a_vector(target) else [target]

    def _is_a_vector(self, index: int) -> bool:
        """A vector is a jump with a label on its operand, which IS overwrites."""
        following = self._items[index + 1 : index + 3]
        return (
            len(following) == 2
            and isinstance(following[0], Label)
            and bool(following[0].ahead)
            and _mnemonic(following[1]) == JUMP
        )


def _mnemonic(item: Item) -> str:
    return item.opcode.mnemonic if isinstance(item, Instruction) else ""
