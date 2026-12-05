"""Naive code generation: every value lives in its own static 16-bit slot."""

from collections.abc import Iterator

from zf80.instructions import OPCODES, Address, Bytes, Item, Label, Space, instruction
from zf80.ir import (
    Binary,
    Block,
    BranchIfZero,
    Call,
    Const,
    Function,
    Jump,
    Load8,
    Load16,
    Module,
    Return,
    Store8,
    Store16,
    Unary,
    Value,
    defined_values,
)
from zf80.labels import (
    ENTRY_LABEL,
    UNSET_VECTOR,
    data_label,
    START_LABEL,
    vector_label,
    block_label,
    result_slot,
    value_slot,
    word_label,
)
from zf80.levels import DEFAULT, Level
from zf80.lower import ENTRY
from zf80.errors import CompileError
from zf80.placement import placed
from zf80.regalloc import ABI_REGISTERS
from zf80.regcode import register_code
from zf80.runtime import COMPACT, ROUTINES, Routine, is_routine

SLOT_SIZE = 2
JUMP = OPCODES["JP nn"].encoding

CARRY_FLAG_AS_A_CELL = (
    "SBC A,A",
    "LD E,A",
    "LD D,A",
    "XOR A",
    "LD H,A",
    "LD L,A",
    "SBC HL,DE",
)
COMPUTE_HL_OP_DE = {
    "add": ("ADD HL,DE",),
    "sub": ("OR A", "SBC HL,DE"),
    "and": ("LD A,L", "AND E", "LD L,A", "LD A,H", "AND D", "LD H,A"),
    "or": ("LD A,L", "OR E", "LD L,A", "LD A,H", "OR D", "LD H,A"),
    "xor": ("LD A,L", "XOR E", "LD L,A", "LD A,H", "XOR D", "LD H,A"),
    "carry": ("ADD HL,DE", *CARRY_FLAG_AS_A_CELL),
    "borrow": ("OR A", "SBC HL,DE", *CARRY_FLAG_AS_A_CELL),
}


def generate(module: Module, level: Level = DEFAULT) -> list[Item]:
    code: list[Item] = []
    slots: list[Item] = []
    for function in module.functions.values():
        allocation = placed(function, function.name == ENTRY, level)
        if allocation is None and function.name != ENTRY:
            raise CompileError(
                f"'{function.name}' is recursive and needs more than three "
                "register pairs at once, which is not supported yet"
            )
        if allocation is None:
            code += _code(function, module)
            slots += _slots(function)
        else:
            code += register_code(allocation, level)
            slots += _result_slots(function)
            for slot in allocation.spill_slots:
                slots += [Label(slot), Space(SLOT_SIZE)]
    return [
        *_startup(module.functions[ENTRY]),
        *code,
        *_routines_called(module, COMPACT if level.compact_routines else ROUTINES),
        *_vectors(module),
        *slots,
        *_data(module),
    ]


def _vectors(module: Module) -> Iterator[Item]:
    """Each vector is a jump whose target IS overwrites. Until then it leads
    to a plain return."""
    for name in module.vectors:
        yield Label(word_label(name))
        yield Bytes(JUMP)
        yield Label(vector_label(name))
        yield Address(UNSET_VECTOR)
    if module.vectors:
        yield Label(UNSET_VECTOR)
        yield instruction("RET")


def _routines_called(module: Module, routines: dict[str, Routine]) -> Iterator[Item]:
    called = {
        item.callee
        for function in module.functions.values()
        for block in function.blocks
        for item in block.instructions
        if isinstance(item, Call) and is_routine(item.callee)
    }
    for name in sorted(called):
        yield from routines[name].items


def _data(module: Module) -> Iterator[Item]:
    for name, content in module.data.items():
        yield Label(data_label(name))
        yield Bytes(content)


def _startup(main: Function) -> Iterator[Item]:
    yield Label(ENTRY_LABEL)
    yield instruction("CALL nn", word_label(main.name))
    if main.result_count:
        yield instruction("LD HL,(nn)", result_slot(main.name, main.result_count - 1))
    yield instruction("RET")
    yield Label(START_LABEL)
    yield instruction("CALL nn", ENTRY_LABEL)
    yield instruction("DI")
    yield instruction("HALT")


def _code(function: Function, module: Module) -> Iterator[Item]:
    code = _FunctionCode(function, module)
    yield Label(word_label(function.name))
    for block in function.blocks:
        yield from code.block(block)


def _slots(function: Function) -> Iterator[Item]:
    for value in defined_values(function):
        yield Label(value_slot(function.name, value))
        yield Space(SLOT_SIZE)
    yield from _result_slots(function)


def _result_slots(function: Function) -> Iterator[Item]:
    for index in range(function.result_count):
        yield Label(result_slot(function.name, index))
        yield Space(SLOT_SIZE)


class _FunctionCode:
    def __init__(self, function: Function, module: Module) -> None:
        self._function = function
        self._module = module

    def block(self, block: Block) -> Iterator[Item]:
        yield Label(self._label(block.name))
        for item in block.instructions:
            match item:
                case Const(result, value):
                    yield instruction("LD HL,nn", value)
                    yield self._store(result)
                case Binary("lt", result, left, right):
                    yield from self._less(result, left, right)
                case Binary("eq", result, left, right):
                    same = f"{self._slot(result)}.same"
                    yield self._load(left)
                    yield instruction("LD DE,(nn)", self._slot(right))
                    yield instruction("OR A")
                    yield instruction("SBC HL,DE")
                    yield instruction("LD HL,nn", 0)
                    yield instruction("JP NZ,nn", same)
                    yield instruction("DEC HL")
                    yield Label(same)
                    yield self._store(result)
                case Unary("shr1", result, operand):
                    yield self._load(operand)
                    yield instruction("SRL H")
                    yield instruction("RR L")
                    yield self._store(result)
                case Load16(result, address):
                    yield self._load(address)
                    for mnemonic in ("LD A,(HL)", "INC HL", "LD H,(HL)", "LD L,A"):
                        yield instruction(mnemonic)
                    yield self._store(result)
                case Store16(value, address):
                    yield instruction("LD DE,(nn)", self._slot(value))
                    yield self._load(address)
                    for mnemonic in ("LD (HL),E", "INC HL", "LD (HL),D"):
                        yield instruction(mnemonic)
                case Binary(op, result, left, right):
                    yield from self._binary(op, result, left, right)
                case Unary("rol8", result, operand):
                    yield self._load(operand)
                    yield instruction("LD A,L")
                    yield instruction("RLCA")
                    yield from self._store_byte_in_a(result)
                case Load8(result, address):
                    yield self._load(address)
                    yield instruction("LD A,(HL)")
                    yield from self._store_byte_in_a(result)
                case Store8(value, address):
                    yield self._load(value)
                    yield instruction("LD A,L")
                    yield self._load(address)
                    yield instruction("LD (HL),A")
                case Call():
                    yield from self._call(item)
        yield from self._terminator(block)

    def _store_byte_in_a(self, result: Value) -> Iterator[Item]:
        yield instruction("LD L,A")
        yield instruction("LD H,n", 0)
        yield self._store(result)

    def _terminator(self, block: Block) -> Iterator[Item]:
        match block.terminator:
            case Return(values):
                yield from self._return(values)
            case Jump(target, arguments):
                yield from self._jump(target, arguments)
            case BranchIfZero(value, if_zero, otherwise):
                yield self._load(value)
                yield instruction("LD A,H")
                yield instruction("OR L")
                yield instruction("JP Z,nn", self._label(if_zero))
                yield instruction("JP nn", self._label(otherwise))

    def _binary(
        self, op: str, result: Value, left: Value, right: Value
    ) -> Iterator[Item]:
        yield self._load(left)
        yield instruction("LD DE,(nn)", self._slot(right))
        for mnemonic in COMPUTE_HL_OP_DE[op]:
            yield instruction(mnemonic)
        yield self._store(result)

    def _less(self, result: Value, left: Value, right: Value) -> Iterator[Item]:
        plain = f"{self._slot(result)}.signed"
        yield self._load(left)
        yield instruction("LD DE,(nn)", self._slot(right))
        yield instruction("OR A")
        yield instruction("SBC HL,DE")
        yield instruction("JP PO,nn", plain)
        yield instruction("LD A,H")
        yield instruction("XOR n", 0x80)
        yield instruction("LD H,A")
        yield Label(plain)
        yield instruction("ADD HL,HL")
        yield instruction("SBC HL,HL")
        yield self._store(result)

    def _call(self, call: Call) -> Iterator[Item]:
        for argument, register in zip(call.arguments, ABI_REGISTERS):
            yield instruction(f"LD {register},(nn)", self._slot(argument))
        yield instruction("CALL nn", word_label(call.callee))
        for result, register in zip(call.results, ABI_REGISTERS):
            yield instruction(f"LD (nn),{register}", self._slot(result))

    def _return(self, values: tuple[Value, ...]) -> Iterator[Item]:
        for index, value in enumerate(values):
            yield self._load(value)
            yield instruction("LD (nn),HL", result_slot(self._function.name, index))
        yield instruction("RET")

    def _jump(self, target: str, arguments: tuple[Value, ...]) -> Iterator[Item]:
        # Arguments may be the target's own parameters in another order, so
        # all of them are read before any parameter is written.
        for argument in arguments:
            yield self._load(argument)
            yield instruction("PUSH HL")
        for param in reversed(self._params_of(target)):
            yield instruction("POP HL")
            yield self._store(param)
        yield instruction("JP nn", self._label(target))

    def _params_of(self, block_name: str) -> tuple[Value, ...]:
        return next(
            block.params
            for block in self._function.blocks
            if block.name == block_name
        )

    def _load(self, value: Value) -> Item:
        return instruction("LD HL,(nn)", self._slot(value))

    def _store(self, value: Value) -> Item:
        return instruction("LD (nn),HL", self._slot(value))

    def _slot(self, value: Value) -> str:
        return value_slot(self._function.name, value)

    def _label(self, block_name: str) -> str:
        return block_label(self._function.name, block_name)
