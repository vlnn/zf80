"""Which values are bytes, and which can be computed in A without a register pair."""

from collections import Counter
from dataclasses import dataclass

from zf80.ir import (
    Binary,
    Block,
    BranchIfZero,
    Call,
    Const,
    Function,
    Instruction,
    Jump,
    Load8,
    Load16,
    Push,
    Return,
    Store8,
    Store16,
    StoreSlot,
    Terminator,
    Unary,
    Value,
    defined_values,
    operands,
    results,
)

ARITHMETIC = ("add", "sub")
IN_PLACE_LIMIT = 3
BYTE_MAX = 0xFF

STEP = "step"
BYTE = "byte"
WIDE_WITH_BYTE = "wide-with-byte"
THROUGH_HL = "through-hl"
CELL_LOGIC = "cell-logic"
COMPARE = "compare"
COMPARISONS = ("lt", "eq")
CARRY = "carry"
CARRIES = ("carry", "borrow")
WIDE_WITH_CONSTANT = "wide-with-constant"

Immediates = dict[Value, int | str]


@dataclass(frozen=True)
class ByteFacts:
    low_only: frozenset[Value]
    byte: frozenset[Value]
    in_a: frozenset[Value]

    def computable_in_a(self, value: Value) -> bool:
        return value in self.low_only or value in self.byte


def steps_in_place(binary: Binary, immediates: Immediates) -> bool:
    amount = immediates.get(binary.right)
    return (
        binary.op in ARITHMETIC
        and binary.left not in immediates
        and isinstance(amount, int)
        and 1 <= amount <= IN_PLACE_LIMIT
    )


def path(binary: Binary, facts: ByteFacts, immediates: Immediates) -> str:
    if binary.op in COMPARISONS:
        return COMPARE
    if binary.op in CARRIES:
        return CARRY
    computable = facts.computable_in_a(binary.result)
    if facts.in_a & {binary.result, binary.left, binary.right}:
        return BYTE if computable else WIDE_WITH_BYTE
    if steps_in_place(binary, immediates):
        return STEP
    if computable:
        return BYTE
    if binary.op not in ARITHMETIC:
        return CELL_LOGIC
    if isinstance(immediates.get(binary.right), int):
        return WIDE_WITH_CONSTANT
    return THROUGH_HL


def byte_facts(
    function: Function,
    immediates: Immediates,
    known_bytes: frozenset[Value] = frozenset(),
) -> ByteFacts:
    low_only = _low_only(function, immediates)
    byte = _byte(function, immediates, known_bytes)
    in_a = _in_a(function, immediates, low_only, byte)
    return ByteFacts(low_only, byte, in_a)


def _is_small(value: Value, immediates: Immediates) -> bool:
    amount = immediates.get(value)
    return isinstance(amount, int) and amount <= BYTE_MAX


def _low_only(function: Function, immediates: Immediates) -> frozenset[Value]:
    """Values whose high byte nobody reads: the largest set consistent with all uses."""
    params = {block.name: block.params for block in function.blocks}
    low = set(defined_values(function))

    def read_in_full(item: Instruction | Terminator) -> tuple[Value, ...]:
        match item:
            case Load8(_, address) | Store8(_, address) | Load16(_, address):
                return (address,)
            case Store16() | Unary("shr1" | "copy"):
                return operands(item)
            case Binary("and", _, left, right) if _is_small(right, immediates):
                return ()
            case Binary(op, _, left, right) if op in COMPARISONS + CARRIES:
                return (left, right)
            case Binary(_, result, left, right):
                return () if result in low else (left, right)
            case Jump(target, arguments):
                return tuple(
                    argument
                    for argument, param in zip(arguments, params[target])
                    if param not in low
                )
            case BranchIfZero() | Return() | Call() | StoreSlot() | Push():
                return operands(item)
            case _:
                return ()

    while True:
        wide = {
            value
            for block in function.blocks
            for item in (*block.instructions, block.terminator)
            for value in read_in_full(item)
        }
        if not low & wide:
            return frozenset(low)
        low -= wide


def _byte(
    function: Function, immediates: Immediates, known: frozenset[Value]
) -> frozenset[Value]:
    """Values whose high byte is zero: those already known to be, and the largest
    further set consistent with all definitions."""
    byte = set(defined_values(function)) - set(function.params) | known

    def is_byte(value: Value) -> bool:
        return value in byte or _is_small(value, immediates)

    def holds(item: Instruction) -> bool:
        match item:
            case Load8() | Unary("rol8" | "widen") | Binary("carry" | "borrow"):
                return True
            case Const(_, value):
                return isinstance(value, int) and value <= BYTE_MAX
            case Binary("and", _, left, right):
                return is_byte(left) or is_byte(right)
            case Binary("or" | "xor", _, left, right):
                return is_byte(left) and is_byte(right)
            case _:
                return False

    while True:
        refuted = {
            result
            for block in function.blocks
            for item in block.instructions
            for result in results(item)
            if not holds(item)
        }
        refuted |= {
            param
            for block in function.blocks
            for index, param in enumerate(block.params)
            if not all(map(is_byte, _incoming(function, block, index)))
        }
        refuted -= known
        if not byte & refuted:
            return frozenset(byte)
        byte -= refuted


def _incoming(function: Function, target: Block, index: int) -> list[Value]:
    return [
        block.terminator.arguments[index]
        for block in function.blocks
        if isinstance(block.terminator, Jump) and block.terminator.target == target.name
    ]


def _in_a(
    function: Function,
    immediates: Immediates,
    low_only: frozenset[Value],
    byte: frozenset[Value],
) -> frozenset[Value]:
    """Values produced in A and consumed from it by the very next instruction."""
    uses = Counter(
        value
        for block in function.blocks
        for item in (*block.instructions, block.terminator)
        for value in operands(item)
    )
    in_a: set[Value] = set()

    def computable(value: Value) -> bool:
        return value in low_only or value in byte

    def can_produce(item: Instruction) -> bool:
        match item:
            case Load8() | Unary("rol8"):
                return True
            case Binary(op, result, left, right):
                chained = bool(in_a & {left, right})
                return op not in COMPARISONS and computable(result) and (
                    chained or not steps_in_place(item, immediates)
                )
            case _:
                return False

    def can_consume(item: Instruction, value: Value) -> bool:
        match item:
            case Store8(stored, address):
                return stored == value and address != value
            case Unary("rol8"):
                return True
            case Binary(op) if op in COMPARISONS + CARRIES:
                return False
            case Binary(op, result, left, right) if computable(result):
                return op != "sub" or left == value
            case Binary("add" | "or" | "xor", _, left, right):
                other = right if left == value else left
                return value in byte and other != value and other not in immediates
            case _:
                return False

    for block in function.blocks:
        for item, following in zip(block.instructions, block.instructions[1:]):
            for result in results(item):
                read_next = operands(following).count(result)
                if (
                    read_next
                    and uses[result] == read_next
                    and can_produce(item)
                    and can_consume(following, result)
                ):
                    in_a.add(result)
    return frozenset(in_a)
