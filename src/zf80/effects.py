"""Which 8-bit registers each instruction reads and overwrites."""

from functools import cache
from typing import NamedTuple

ALL = frozenset("ABCDEHL")
NONE: frozenset[str] = frozenset()
ACCUMULATOR = frozenset("A")
REGISTER_NAMES = ("A", "B", "C", "D", "E", "H", "L", "BC", "DE", "HL")
ARITHMETIC = ("ADD", "ADC", "SUB", "SBC", "AND", "OR", "XOR")
IN_PLACE = ("INC", "DEC", "RL", "RR", "SLA", "SRL")
ROTATE_A = ("RLCA", "RLA")
LEAVE_A_AS_IT_IS = ("OR A", "AND A")
TOUCH_NOTHING = ("NOP", "DI", "JP", "JR")
COUNT_IN_B = ("DJNZ",)
PORT = frozenset("BC")
PORT_ACCESS = {
    "IN A,(C)": (PORT, ACCUMULATOR),
    "OUT (C),A": (PORT | ACCUMULATOR, NONE),
}


class Effect(NamedTuple):
    reads: frozenset[str]
    writes: frozenset[str]


@cache
def effect(mnemonic: str) -> Effect:
    """An instruction this table does not know counts as reading and writing
    everything, which is also right for calls and returns."""
    name, _, rest = mnemonic.partition(" ")
    operands = tuple(rest.split(",")) if rest else ()
    if mnemonic in LEAVE_A_AS_IT_IS:
        return Effect(ACCUMULATOR, NONE)
    if name in TOUCH_NOTHING:
        return Effect(NONE, NONE)
    if mnemonic in PORT_ACCESS:
        return Effect(*PORT_ACCESS[mnemonic])
    if name == "LD":
        return _load(*operands)
    if name in ARITHMETIC:
        return _arithmetic(operands)
    if name == "CP":
        return Effect(ACCUMULATOR | _named(operands[0]), NONE)
    if name in IN_PLACE:
        return Effect(_named(operands[0]), _named(operands[0]))
    if name in COUNT_IN_B:
        return Effect(frozenset("B"), frozenset("B"))
    if name in ROTATE_A:
        return Effect(ACCUMULATOR, ACCUMULATOR)
    if name == "PUSH":
        return Effect(_named(operands[0]), NONE)
    if name == "POP":
        return Effect(NONE, _named(operands[0]))
    if name == "EX":
        exchanged = _named(operands[0]) | _named(operands[1])
        return Effect(exchanged, exchanged)
    return Effect(ALL, ALL)


def _load(to: str, source: str) -> Effect:
    if _is_memory(to):
        return Effect(_named(to) | _named(source), NONE)
    return Effect(_named(source), _named(to))


def _arithmetic(operands: tuple[str, ...]) -> Effect:
    to, source = operands if len(operands) == 2 else ("A", operands[0])
    return Effect(_named(to) | _named(source), _named(to))


def _is_memory(operand: str) -> bool:
    return operand.startswith("(")


def _named(operand: str) -> frozenset[str]:
    """The registers an operand mentions; an immediate or the stack mentions none."""
    name = operand.strip("()")
    if name == "AF":
        return ACCUMULATOR
    return frozenset(name) if name in REGISTER_NAMES else NONE
