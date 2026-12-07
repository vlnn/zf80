"""Multiplication, division and port routines, written in machine code.

A routine takes its arguments in HL and DE and returns its results in HL,
then DE, like any called word. Its name contains a space, so no word in a
program can share it. Each routine says how large its arguments may be; the
smaller the promise, the faster the routine.
"""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from functools import cache

from zf80.effects import effect
from zf80.instructions import Instruction, Item, Label, instruction
from zf80.labels import FRAME_COUNTER, PAGE_IN, PAGE_NOW, word_label
from zf80.pauses import delay

SMALL_MAX = 0x80
BYTE_MAX = 0xFF
CELL_MAX = 0xFFFF
BYTE_BITS = 8
CELL_BITS = 16
EVERY_PAIR = frozenset({"HL", "DE", "BC"})

MULTIPLY = "runtime multiply"
MULTIPLY_BYTES = "runtime multiply bytes"
MULTIPLY_TO_DOUBLE = "runtime multiply to double"
MULTIPLY_BY_BYTE_TO_DOUBLE = "runtime multiply by byte to double"
DIVIDE = "runtime divide"
DIVIDE_BY_BYTE = "runtime divide by byte"
DIVIDE_BY_SMALL = "runtime divide by small"
DIVIDE_BYTES = "runtime divide bytes"
DIVIDE_BYTE_BY_SMALL = "runtime divide byte by small"
PORT_OUT = "runtime port out"
PORT_IN = "runtime port in"
SYNC = "runtime sync"
FRAMES = "runtime frames"
PAUSE = "runtime pause"

Line = str | tuple[str, int | str]


PORT_ANSWER = "port answer"
FRAME_COUNT = "frame count"
# The routines that need the frame interrupt set up before they are used.
NEED_THE_FRAME_INTERRUPT = (SYNC, FRAMES)
PAGE_READ = "runtime page read"
PAGE_WRITE = "runtime page write"
PAGE_NUMBER = "page number"
NEED_THE_PAGING_ROUTINE = (PAGE_READ, PAGE_WRITE)
PRODUCT = ("mul",)
DOUBLE_PRODUCT = ("mul", "mulhi")
QUOTIENT_AND_REMAINDER = ("udiv", "umod")


@dataclass(frozen=True)
class Routine:
    """`returns` names the operation each result is, in the order returned.
    A routine that `acts` does something besides working out its results,
    so a call to it is never dropped, repeated or worked out when compiling.
    A `short` one is a few instructions that can stand where it is called,
    and one that is `never_called` only ever stands there. A routine that
    `keeps_everything` leaves every register and flag as it found them, so
    a call to it saves none. `takes` names the register pair each argument
    arrives in, which is HL then DE unless the routine wants another.
    `changes` is the register pairs it may return with changed, read off
    its code; a caller keeps what it holds in the others."""

    name: str
    returns: tuple[str, ...]
    limits: tuple[int, int]
    items: tuple[Item, ...]
    acts: bool = False
    short: bool = False
    keeps_everything: bool = False
    never_called: bool = False
    takes: tuple[str, ...] = ("HL", "DE")

    @property
    def body(self) -> tuple[Item, ...]:
        """The routine without its label and its return."""
        return self.items[1:-1]

    @property
    def changes(self) -> frozenset[str]:
        return frozenset() if self.keeps_everything else _pairs_written_by(self.body)

    def accepts(self, largest: tuple[int, int]) -> bool:
        return all(value <= limit for value, limit in zip(largest, self.limits))


@cache
def _pairs_written_by(body: tuple[Item, ...]) -> frozenset[str]:
    written = frozenset().union(
        *(effect(item.opcode.mnemonic).writes for item in body if isinstance(item, Instruction))
    )
    return frozenset(pair for pair in EVERY_PAIR if written & set(pair))


def _routine(
    name: str,
    returns: tuple[str, ...],
    limits: tuple[int, int],
    body: Iterable[Item],
    acts: bool = False,
    short: bool = False,
) -> Routine:
    items = (Label(word_label(name)), *body, instruction("RET"))
    return Routine(name, returns, limits, items, acts, short)


def _port_out() -> Iterator[Item]:
    """The low byte of HL to the port in BC, where it has to be for all
    sixteen bits of it to reach the address bus."""
    yield from _code("LD A,L", "OUT (C),A")


def _page_read() -> Iterator[Item]:
    """The page in the window, as a byte in HL."""
    yield from _code(("LD A,(nn)", PAGE_NOW), "LD L,A", ("LD H,n", 0))


def _page_write() -> Iterator[Item]:
    """Brings the page whose number is the low byte of HL into the window."""
    yield from _code("LD A,L", ("CALL nn", PAGE_IN))


def _sync() -> Iterator[Item]:
    """Stops until the next interrupt, which is the start of the next frame."""
    yield from _code("HALT")


def _frames() -> Iterator[Item]:
    """The frame counter, read in one instruction so the interrupt cannot
    change it between its two bytes."""
    yield from _code(("LD HL,(nn)", FRAME_COUNTER))


def _port_in() -> Iterator[Item]:
    """What the port in BC answers, as a byte in HL."""
    yield from _code("IN A,(C)", "LD L,A", ("LD H,n", 0))


def _code(*lines: Line) -> Iterator[Item]:
    for line in lines:
        yield instruction(line) if isinstance(line, str) else instruction(*line)


def _local(name: str, place: str) -> str:
    return f"{word_label(name)}.{place}"


def _add_if_carry(name: str, step: int) -> Iterator[Item]:
    skip = _local(name, f"skip{step}")
    yield from _code(("JP NC,nn", skip), "ADD HL,DE")
    yield Label(skip)


def _multiply_bytes(name: str) -> Iterator[Item]:
    """L times E. The multiplier leaves through the top of H while the product
    grows beneath it."""
    yield from _code("LD H,L", ("LD L,n", 0))
    for step in range(BYTE_BITS):
        yield instruction("ADD HL,HL")
        yield from _add_if_carry(name, step)


def _multiply(name: str) -> Iterator[Item]:
    """HL times DE, low cell. A multiplier below 256 skips its empty high byte."""
    low = _local(name, "low")
    yield from _code("LD A,H", "LD C,L", ("LD HL,nn", 0), "OR A", ("JP Z,nn", low))
    yield from _multiply_by_a(name, 0)
    yield Label(low)
    yield instruction("LD A,C")
    yield from _multiply_by_a(name, BYTE_BITS)


def _multiply_by_a(name: str, first_step: int) -> Iterator[Item]:
    for step in range(first_step, first_step + BYTE_BITS):
        yield from _code("ADD HL,HL", "RLA")
        yield from _add_if_carry(name, step)


def _multiply_to_double(name: str) -> Iterator[Item]:
    """HL times DE as 32 bits in DE:HL. DE starts as the multiplier and is
    replaced by the product's high cell a bit at a time."""
    again, following = _local(name, "again"), _local(name, "next")
    yield from _code("LD B,H", "LD C,L", ("LD HL,nn", 0), ("LD A,n", CELL_BITS))
    yield Label(again)
    yield from _code("ADD HL,HL", "RL E", "RL D", ("JP NC,nn", following))
    yield from _code("ADD HL,BC", ("JP NC,nn", following), "INC DE")
    yield Label(following)
    yield from _code("DEC A", ("JP NZ,nn", again))


def _add_into_a_if_carry(name: str, step: int) -> Iterator[Item]:
    """Adds DE to A:HL when the multiplier's bit was set. The sum cannot
    reach the bits of the multiplier still waiting in A: after k steps the
    product so far is less than 2 to the 16 + k."""
    skip = _local(name, f"skip{step}")
    yield from _code(("JP NC,nn", skip), "ADD HL,DE", ("ADC A,n", 0))
    yield Label(skip)


def _byte_step(name: str, step: int) -> Iterator[Item]:
    yield from _code("ADD HL,HL", "RLA")
    yield from _add_into_a_if_carry(name, step)


def _multiply_by_byte_to_double(name: str, spelled_out: bool = True) -> Iterator[Item]:
    """HL times E as 24 bits in DE:HL. A starts as the multiplier and is
    replaced by the product's third byte a bit at a time."""
    yield from _code("LD A,E", "EX DE,HL", ("LD HL,nn", 0))
    if spelled_out:
        for step in range(BYTE_BITS):
            yield from _byte_step(name, step)
    else:
        yield from _counted(name, BYTE_BITS, list(_byte_step(name, 0)))
    yield from _code("LD E,A", ("LD D,n", 0))


def _divide(name: str) -> Iterator[Item]:
    """HL by DE. The dividend leaves A:C a bit at a time into the remainder in
    HL, and the quotient enters A:C behind it. A remainder that outgrows HL is
    certainly large enough to subtract from."""
    again, over, fits, following = (
        _local(name, place) for place in ("again", "over", "fits", "next")
    )
    yield from _code("LD A,H", "LD C,L", ("LD HL,nn", 0), ("LD B,n", CELL_BITS))
    yield Label(again)
    yield from _code("SLA C", "RLA", "ADC HL,HL", ("JP C,nn", over))
    yield from _code("SBC HL,DE", ("JP NC,nn", fits), "ADD HL,DE", ("JP nn", following))
    yield Label(over)
    yield from _code("OR A", "SBC HL,DE")
    yield Label(fits)
    yield instruction("INC C")
    yield Label(following)
    yield from _code("DEC B", ("JP NZ,nn", again))
    yield from _code("EX DE,HL", "LD H,A", "LD L,C")


def _counted(name: str, passes: int, step: Iterable[Item]) -> Iterator[Item]:
    """One step repeated with B as the count."""
    again = _local(name, "again")
    yield instruction("LD B,n", passes)
    yield Label(again)
    yield from step
    yield from _code("DEC B", ("JP NZ,nn", again))


def _multiply_bytes_compactly(name: str) -> Iterator[Item]:
    yield from _code("LD H,L", ("LD L,n", 0))
    step = [instruction("ADD HL,HL"), *_add_if_carry(name, 0)]
    yield from _counted(name, BYTE_BITS, step)


def _multiply_compactly(name: str) -> Iterator[Item]:
    """HL times DE, low cell. The multiplier leaves A:C a bit at a time."""
    yield from _code("LD A,H", "LD C,L", ("LD HL,nn", 0))
    step = [*_code("ADD HL,HL", "RL C", "RLA"), *_add_if_carry(name, 0)]
    yield from _counted(name, CELL_BITS, step)


def _divide_step(name: str, step: int, may_overflow: bool) -> Iterator[Item]:
    subtract, skip = _local(name, f"subtract{step}"), _local(name, f"skip{step}")
    yield from _code("ADD HL,HL", "RLA")
    if may_overflow:
        yield instruction("JP C,nn", subtract)
    yield from _code("CP E", ("JP C,nn", skip))
    yield Label(subtract)
    yield from _code("SUB E", "INC L")
    yield Label(skip)


def _divide_by_byte(
    name: str, bits: int, may_overflow: bool, spelled_out: bool = True
) -> Iterator[Item]:
    """HL, or L alone, by E. The dividend leaves HL into the remainder in A,
    and the quotient enters HL behind it. A divisor above 128 can push the
    remainder past A; it is then certainly large enough to subtract from."""
    if bits == BYTE_BITS:
        yield from _code("LD H,L", ("LD L,n", 0))
    yield instruction("XOR A")
    if spelled_out:
        for step in range(bits):
            yield from _divide_step(name, step, may_overflow)
    else:
        yield from _counted(name, bits, list(_divide_step(name, 0, may_overflow)))
    yield instruction("LD E,A")


BYTE_DIVISIONS = (
    (DIVIDE_BYTE_BY_SMALL, (BYTE_MAX, SMALL_MAX), BYTE_BITS, False),
    (DIVIDE_BYTES, (BYTE_MAX, BYTE_MAX), BYTE_BITS, True),
    (DIVIDE_BY_SMALL, (CELL_MAX, SMALL_MAX), CELL_BITS, False),
    (DIVIDE_BY_BYTE, (CELL_MAX, BYTE_MAX), CELL_BITS, True),
)


def _table(spelled_out: bool) -> dict[str, Routine]:
    """Every routine, with each step of the short ones spelled out or looped."""
    multiply_bytes = _multiply_bytes if spelled_out else _multiply_bytes_compactly
    multiply = _multiply if spelled_out else _multiply_compactly
    routines = [
        _routine(MULTIPLY_BYTES, PRODUCT, (BYTE_MAX, BYTE_MAX), multiply_bytes(MULTIPLY_BYTES)),
        _routine(MULTIPLY, PRODUCT, (CELL_MAX, CELL_MAX), multiply(MULTIPLY)),
        _routine(
            MULTIPLY_BY_BYTE_TO_DOUBLE,
            DOUBLE_PRODUCT,
            (CELL_MAX, BYTE_MAX),
            _multiply_by_byte_to_double(MULTIPLY_BY_BYTE_TO_DOUBLE, spelled_out),
        ),
        _routine(
            MULTIPLY_TO_DOUBLE,
            DOUBLE_PRODUCT,
            (CELL_MAX, CELL_MAX),
            _multiply_to_double(MULTIPLY_TO_DOUBLE),
        ),
        *(
            _routine(
                name,
                QUOTIENT_AND_REMAINDER,
                limits,
                _divide_by_byte(name, bits, may_overflow, spelled_out),
            )
            for name, limits, bits, may_overflow in BYTE_DIVISIONS
        ),
        _routine(DIVIDE, QUOTIENT_AND_REMAINDER, (CELL_MAX, CELL_MAX), _divide(DIVIDE)),
        replace(
            _routine(PORT_OUT, (), (CELL_MAX, CELL_MAX), _port_out(), acts=True, short=True),
            takes=("HL", "BC"),
        ),
        replace(
            _routine(PORT_IN, (PORT_ANSWER,), (CELL_MAX, CELL_MAX), _port_in(), acts=True, short=True),
            takes=("BC",),
        ),
        replace(
            _routine(SYNC, (), (CELL_MAX, CELL_MAX), _sync(), acts=True, short=True),
            keeps_everything=True,
        ),
        _routine(FRAMES, (FRAME_COUNT,), (CELL_MAX, CELL_MAX), _frames(), acts=True, short=True),
        _routine(PAGE_READ, (PAGE_NUMBER,), (CELL_MAX, CELL_MAX), _page_read(), acts=True, short=True),
        _routine(PAGE_WRITE, (), (CELL_MAX, CELL_MAX), _page_write(), acts=True, short=True),
    ]
    return {routine.name: routine for routine in routines}


ROUTINES = _table(spelled_out=True)
COMPACT = _table(spelled_out=False)
MULTIPLIERS = (MULTIPLY_BYTES, MULTIPLY)
DOUBLE_MULTIPLIERS = (MULTIPLY_BY_BYTE_TO_DOUBLE, MULTIPLY_TO_DOUBLE)
DIVIDERS = (DIVIDE_BYTE_BY_SMALL, DIVIDE_BYTES, DIVIDE_BY_SMALL, DIVIDE_BY_BYTE, DIVIDE)


def fastest(candidates: Iterable[str], largest: tuple[int, int]) -> str:
    """The first of `candidates`, listed fastest first, that takes arguments
    as large as these."""
    return next(name for name in candidates if ROUTINES[name].accepts(largest))


def pause_for(ticks: int) -> str:
    """The name of the pause of exactly that many T-states."""
    return f"{PAUSE} {ticks}"


@cache
def _pause(name: str) -> Routine | None:
    """The routine for a pause by name. Its code depends on its length, so
    each length is a routine of its own, made when first asked for."""
    body = delay(int(name.removeprefix(PAUSE)))
    if body is None:
        return None
    made = _routine(name, (), (CELL_MAX, CELL_MAX), body, acts=True, short=True)
    return replace(made, keeps_everything=True, never_called=True)


def routine_called(callee: str) -> Routine | None:
    """The routine of that name, if it is one that has code."""
    if callee.startswith(f"{PAUSE} "):
        return _pause(callee)
    return ROUTINES.get(callee)


def pairs_changed_by(callee: str, compact: bool) -> frozenset[str]:
    """The register pairs a call to `callee` may change: any of them if it
    is a word, and what its code writes if it is a routine, which depends
    on whether the routines are the compact ones."""
    routine = routine_called(callee)
    if routine is None:
        return EVERY_PAIR
    return (COMPACT.get(callee, routine) if compact else routine).changes


def argument_registers(callee: str, by_convention: tuple[str, ...]) -> tuple[str, ...]:
    """Where a call puts its arguments: where the routine says it takes
    them, or by the convention of words."""
    routine = routine_called(callee)
    return by_convention if routine is None else routine.takes


def is_routine(callee: str) -> bool:
    return callee in ROUTINES or callee.startswith(PAUSE)
