"""Code that takes an exact number of T-states and changes nothing else.

Short pauses are rows of instructions that touch neither registers nor
flags. Odd counts need an instruction of 7 T-states, which changes the
flags, so those save and restore AF around it. Long pauses count round a
loop in B, or round two nested loops, with AF and BC saved.
"""

from collections.abc import Iterator
from functools import cache
from itertools import count

from zf80.instructions import Item, Label, instruction
from zf80.labels import timing_label

NOP, JUMP_ON, COMPARE = 4, 10, 7
SAVING_AF = 11 + 10
SAVING_AF_AND_BC = 11 + 11 + 10 + 10
LOADING_A_COUNT = 7
A_PASS = 4 + 10
MOST_PASSES = 256
A_FULL_INNER_LOOP = LOADING_A_COUNT + MOST_PASSES * A_PASS + A_PASS
AROUND_NESTED_LOOPS = SAVING_AF_AND_BC + LOADING_A_COUNT
SHORTEST_LOOP = SAVING_AF_AND_BC + LOADING_A_COUNT + 2 * A_PASS


def delay(ticks: int) -> tuple[Item, ...] | None:
    """Instructions that take exactly `ticks` T-states and leave every
    register and flag as it was, or None when no such instructions exist."""
    if ticks in IMPOSSIBLE or ticks < 0:
        return None
    return tuple(_Delay().items(ticks))


class _Delay:
    def __init__(self) -> None:
        self._labels = count()

    def items(self, ticks: int) -> Iterator[Item]:
        while ticks > AROUND_NESTED_LOOPS + A_FULL_INNER_LOOP + SHORTEST_LOOP:
            fitting = (ticks - AROUND_NESTED_LOOPS - SHORTEST_LOOP) // A_FULL_INNER_LOOP
            rounds = min(MOST_PASSES, fitting)
            yield from self._nested(rounds)
            ticks -= AROUND_NESTED_LOOPS + rounds * A_FULL_INNER_LOOP
        if ticks >= SHORTEST_LOOP:
            yield from self._loop(ticks)
        elif ticks % 2 == 0:
            yield from self._untouched(ticks)
        else:
            yield instruction("PUSH AF")
            yield from self._padding(ticks - SAVING_AF)
            yield instruction("POP AF")

    def _nested(self, rounds: int) -> Iterator[Item]:
        """`rounds` times a full loop of 256 passes."""
        outer, inner = self._label(), self._label()
        yield from (instruction("PUSH AF"), instruction("PUSH BC"))
        yield instruction("LD C,n", rounds % MOST_PASSES)
        yield Label(outer)
        yield instruction("LD B,n", 0)
        yield Label(inner)
        yield instruction("DEC B")
        yield instruction("JP NZ,nn", inner)
        yield instruction("DEC C")
        yield instruction("JP NZ,nn", outer)
        yield from (instruction("POP BC"), instruction("POP AF"))

    def _loop(self, ticks: int) -> Iterator[Item]:
        """One loop of as many passes as fit, and padding inside the saved
        region for what is left over."""
        inside = ticks - SAVING_AF_AND_BC - LOADING_A_COUNT
        passes = min(MOST_PASSES, inside // A_PASS)
        if (inside - passes * A_PASS) in UNPADDABLE:
            passes -= 1
        again = self._label()
        yield from (instruction("PUSH AF"), instruction("PUSH BC"))
        yield instruction("LD B,n", passes % MOST_PASSES)
        yield Label(again)
        yield instruction("DEC B")
        yield instruction("JP NZ,nn", again)
        yield from self._padding(inside - passes * A_PASS)
        yield from (instruction("POP BC"), instruction("POP AF"))

    def _untouched(self, ticks: int) -> Iterator[Item]:
        """An even count from instructions that change no flag."""
        jumps = 1 if ticks % 4 else 0
        yield from self._jumps_on(jumps)
        yield from (instruction("NOP") for _ in range((ticks - jumps * JUMP_ON) // NOP))

    def _padding(self, ticks: int) -> Iterator[Item]:
        """Any count that 4, 7 and 10 add up to, where the flags are free."""
        compares, jumps = _sevens_and_tens(ticks)
        yield from (instruction("CP n", 0) for _ in range(compares))
        yield from self._jumps_on(jumps)
        left = ticks - compares * COMPARE - jumps * JUMP_ON
        yield from (instruction("NOP") for _ in range(left // NOP))

    def _jumps_on(self, jumps: int) -> Iterator[Item]:
        for _ in range(jumps):
            onward = self._label()
            yield instruction("JP nn", onward)
            yield Label(onward)

    def _label(self) -> str:
        return timing_label(next(self._labels))


@cache
def _sevens_and_tens(ticks: int) -> tuple[int, int]:
    """How many instructions of 7 and of 10 T-states make the rest a
    multiple of 4, using as few as will do."""
    for compares in range(4):
        for jumps in range(2):
            left = ticks - compares * COMPARE - jumps * JUMP_ON
            if left >= 0 and left % NOP == 0:
                return compares, jumps
    raise ValueError(f"no padding of {ticks} T-states")


def _paddable(ticks: int) -> bool:
    try:
        _sevens_and_tens(ticks)
    except ValueError:
        return False
    return True


UNPADDABLE = frozenset(ticks for ticks in range(A_PASS) if not _paddable(ticks))
IMPOSSIBLE = frozenset(
    ticks
    for ticks in range(1, SHORTEST_LOOP)
    if (ticks % 2 == 0 and ticks in (2, 6))
    or (ticks % 2 == 1 and (ticks < SAVING_AF or not _paddable(ticks - SAVING_AF)))
)
