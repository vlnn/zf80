"""Naive code generation: every value lives in its own static 16-bit slot."""

from collections.abc import Iterator

from zf80.instructions import Item, Label, Space, instruction
from zf80.ir import (
    Binary,
    Block,
    BranchIfZero,
    Call,
    Const,
    Function,
    Jump,
    Module,
    Return,
    Value,
)
from zf80.lower import ENTRY

ENTRY_LABEL = "entry"
START_LABEL = "start"
SLOT_SIZE = 2

COMPUTE_HL_OP_DE = {
    "add": ("ADD HL,DE",),
    "sub": ("OR A", "SBC HL,DE"),
}


def generate(module: Module) -> list[Item]:
    functions = module.functions.values()
    return [
        *_startup(module.functions[ENTRY]),
        *(item for function in functions for item in _code(function, module)),
        *(item for function in functions for item in _slots(function)),
    ]


def word_label(name: str) -> str:
    return f"word:{name}"


def result_slot(function: str, index: int) -> str:
    return f"slot:{function}.r{index}"


def _value_slot(function: str, value: Value) -> str:
    return f"slot:{function}.v{value.id}"


def _block_label(function: str, block: str) -> str:
    return f"block:{function}/{block}"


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
    for value in _defined_values(function):
        yield Label(_value_slot(function.name, value))
        yield Space(SLOT_SIZE)
    for index in range(function.result_count):
        yield Label(result_slot(function.name, index))
        yield Space(SLOT_SIZE)


def _defined_values(function: Function) -> Iterator[Value]:
    yield from function.params
    for block in function.blocks:
        yield from block.params
        for item in block.instructions:
            match item:
                case Const(result) | Binary(_, result):
                    yield result
                case Call(_, results):
                    yield from results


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
                case Binary(op, result, left, right):
                    yield from self._binary(op, result, left, right)
                case Call():
                    yield from self._call(item)
        yield from self._terminator(block)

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

    def _call(self, call: Call) -> Iterator[Item]:
        callee = self._module.functions[call.callee]
        for argument, param in zip(call.arguments, callee.params, strict=True):
            yield self._load(argument)
            yield instruction("LD (nn),HL", _value_slot(callee.name, param))
        yield instruction("CALL nn", word_label(callee.name))
        for index, result in enumerate(call.results):
            yield instruction("LD HL,(nn)", result_slot(callee.name, index))
            yield self._store(result)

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
        return _value_slot(self._function.name, value)

    def _label(self, block_name: str) -> str:
        return _block_label(self._function.name, block_name)
