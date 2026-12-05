"""Multiplication and division routines, written in machine code.

A routine takes its two arguments in HL and DE and returns its results in HL,
then DE, like any called word. Its name contains a space, so no word in a
program can share it. Each routine says how large its arguments may be; the
smaller the promise, the faster the routine.
"""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from zf80.instructions import Item, Label, instruction
from zf80.labels import word_label

SMALL_MAX = 0x80
BYTE_MAX = 0xFF
CELL_MAX = 0xFFFF
BYTE_BITS = 8
CELL_BITS = 16

MULTIPLY = "runtime multiply"
MULTIPLY_BYTES = "runtime multiply bytes"
MULTIPLY_TO_DOUBLE = "runtime multiply to double"
DIVIDE = "runtime divide"
DIVIDE_BY_BYTE = "runtime divide by byte"
DIVIDE_BY_SMALL = "runtime divide by small"
DIVIDE_BYTES = "runtime divide bytes"
DIVIDE_BYTE_BY_SMALL = "runtime divide byte by small"

Line = str | tuple[str, int | str]


PRODUCT = ("mul",)
DOUBLE_PRODUCT = ("mul", "mulhi")
QUOTIENT_AND_REMAINDER = ("udiv", "umod")


@dataclass(frozen=True)
class Routine:
    """`returns` names the operation each result is, in the order returned."""

    name: str
    returns: tuple[str, ...]
    limits: tuple[int, int]
    items: tuple[Item, ...]

    def accepts(self, largest: tuple[int, int]) -> bool:
        return all(value <= limit for value, limit in zip(largest, self.limits))


def _routine(
    name: str, returns: tuple[str, ...], limits: tuple[int, int], body: Iterable[Item]
) -> Routine:
    items = (Label(word_label(name)), *body, instruction("RET"))
    return Routine(name, returns, limits, items)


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


def _divide_by_byte(name: str, bits: int, may_overflow: bool) -> Iterator[Item]:
    """HL, or L alone, by E. The dividend leaves HL into the remainder in A,
    and the quotient enters HL behind it. A divisor above 128 can push the
    remainder past A; it is then certainly large enough to subtract from."""
    if bits == BYTE_BITS:
        yield from _code("LD H,L", ("LD L,n", 0))
    yield instruction("XOR A")
    for step in range(bits):
        subtract, skip = _local(name, f"subtract{step}"), _local(name, f"skip{step}")
        yield from _code("ADD HL,HL", "RLA")
        if may_overflow:
            yield instruction("JP C,nn", subtract)
        yield from _code("CP E", ("JP C,nn", skip))
        yield Label(subtract)
        yield from _code("SUB E", "INC L")
        yield Label(skip)
    yield instruction("LD E,A")


ROUTINES = {
    routine.name: routine
    for routine in (
        _routine(MULTIPLY_BYTES, PRODUCT, (BYTE_MAX, BYTE_MAX), _multiply_bytes(MULTIPLY_BYTES)),
        _routine(MULTIPLY, PRODUCT, (CELL_MAX, CELL_MAX), _multiply(MULTIPLY)),
        _routine(
            MULTIPLY_TO_DOUBLE,
            DOUBLE_PRODUCT,
            (CELL_MAX, CELL_MAX),
            _multiply_to_double(MULTIPLY_TO_DOUBLE),
        ),
        _routine(
            DIVIDE_BYTE_BY_SMALL,
            QUOTIENT_AND_REMAINDER,
            (BYTE_MAX, SMALL_MAX),
            _divide_by_byte(DIVIDE_BYTE_BY_SMALL, BYTE_BITS, may_overflow=False),
        ),
        _routine(
            DIVIDE_BYTES,
            QUOTIENT_AND_REMAINDER,
            (BYTE_MAX, BYTE_MAX),
            _divide_by_byte(DIVIDE_BYTES, BYTE_BITS, may_overflow=True),
        ),
        _routine(
            DIVIDE_BY_SMALL,
            QUOTIENT_AND_REMAINDER,
            (CELL_MAX, SMALL_MAX),
            _divide_by_byte(DIVIDE_BY_SMALL, CELL_BITS, may_overflow=False),
        ),
        _routine(
            DIVIDE_BY_BYTE,
            QUOTIENT_AND_REMAINDER,
            (CELL_MAX, BYTE_MAX),
            _divide_by_byte(DIVIDE_BY_BYTE, CELL_BITS, may_overflow=True),
        ),
        _routine(DIVIDE, QUOTIENT_AND_REMAINDER, (CELL_MAX, CELL_MAX), _divide(DIVIDE)),
    )
}
MULTIPLIERS = (MULTIPLY_BYTES, MULTIPLY)
DIVIDERS = (DIVIDE_BYTE_BY_SMALL, DIVIDE_BYTES, DIVIDE_BY_SMALL, DIVIDE_BY_BYTE, DIVIDE)


def fastest(candidates: Iterable[str], largest: tuple[int, int]) -> str:
    """The first of `candidates`, listed fastest first, that takes arguments
    as large as these."""
    return next(name for name in candidates if ROUTINES[name].accepts(largest))


def is_routine(callee: str) -> bool:
    return callee in ROUTINES
