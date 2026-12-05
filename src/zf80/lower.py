from collections.abc import Iterable
from functools import cache
from importlib import resources
from itertools import count

from zf80.errors import CompileError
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
    Module,
    Return,
    Store8,
    Terminator,
    Unary,
    Value,
)
from zf80.labels import data_label
from zf80.lexer import Token
from zf80.parser import parse
from zf80.syntax import Data, Definition, Node, Number, Program, Times, Walk, WordRef

ENTRY = "main"
LOOP_INDEX = "i"

STACK_WORDS = {
    "dup": (1, lambda a: (a, a)),
    "drop": (1, lambda a: ()),
    "swap": (2, lambda a, b: (b, a)),
    "over": (2, lambda a, b: (a, b, a)),
    "rot": (3, lambda a, b, c: (b, c, a)),
}
BINARY_WORDS = {"+": "add", "-": "sub", "and": "and", "or": "or", "xor": "xor"}
UNARY_WORDS = {"rol8": "rol8"}


def lower(program: Program) -> Module:
    definitions = _by_name(_prelude().definitions + program.definitions)
    data = _data_sizes(program.data, definitions)
    lowering = _Lowering(definitions, data)
    for definition in program.definitions:
        lowering.function(definition.name)
    return Module(_reachable_from_entry(lowering), data)


def _data_sizes(
    declarations: Iterable[Data], definitions: dict[str, Definition]
) -> dict[str, int]:
    sizes: dict[str, int] = {}
    for declaration in declarations:
        if declaration.name in sizes or declaration.name in definitions:
            raise CompileError(
                f"'{declaration.name}' is already defined", declaration.token
            )
        sizes[declaration.name] = declaration.size
    return sizes


@cache
def _prelude() -> Program:
    return parse(resources.files("zf80").joinpath("prelude.zf").read_text())


def _by_name(definitions: Iterable[Definition]) -> dict[str, Definition]:
    by_name: dict[str, Definition] = {}
    for definition in definitions:
        if definition.name in by_name:
            raise CompileError(
                f"'{definition.name}' is already defined", definition.token
            )
        by_name[definition.name] = definition
    return by_name


def _reachable_from_entry(lowering: "_Lowering") -> dict[str, Function]:
    entry = lowering.entry()
    reachable = {entry.name: entry}
    pending = [entry]
    while pending:
        for callee in _callees(pending.pop()):
            if callee not in reachable:
                reachable[callee] = lowering.function(callee)
                pending.append(reachable[callee])
    return reachable


def _callees(function: Function) -> list[str]:
    return [
        instruction.callee
        for block in function.blocks
        for instruction in block.instructions
        if isinstance(instruction, Call)
    ]


def _plural(amount: int, noun: str) -> str:
    return f"{amount} {noun}" if amount == 1 else f"{amount} {noun}s"


class _Lowering:
    def __init__(self, definitions: dict[str, Definition], data: dict[str, int]) -> None:
        self._definitions = definitions
        self._data = data
        self._functions: dict[str, Function] = {}
        self._in_progress: set[str] = set()

    def defines(self, name: str) -> bool:
        return name in self._definitions

    def has_data(self, name: str) -> bool:
        return name in self._data

    def function(self, name: str, caller: Token | None = None) -> Function:
        if name not in self._functions:
            self._functions[name] = self._lower(name, caller)
        return self._functions[name]

    def entry(self) -> Function:
        if not self.defines(ENTRY):
            raise CompileError(f"program has no '{ENTRY}' word")
        function = self.function(ENTRY)
        if function.params:
            raise CompileError(
                f"'{ENTRY}' cannot take inputs", self._definitions[ENTRY].token
            )
        return function

    def _lower(self, name: str, caller: Token | None) -> Function:
        if name in self._in_progress:
            raise CompileError("recursion is not supported yet", caller)
        self._in_progress.add(name)
        function = _WordLowering(self, self._definitions[name]).lower()
        self._in_progress.discard(name)
        return function


class _WordLowering:
    def __init__(self, lowering: _Lowering, definition: Definition) -> None:
        self._lowering = lowering
        self._definition = definition
        self._value_ids = count()
        self._loop_numbers = count()
        self._params: list[Value] = []
        self._names: dict[str, Value] = {}
        self._named_input_used = False
        self._stack: list[Value] = []
        self._loop_indices: list[Value] = []
        self._loops_open = 0
        self._blocks: list[Block] = []
        self._open("entry", ())

    def lower(self) -> Function:
        self._bind_inputs()
        self._lower_nodes(self._definition.body)
        results = self._results()
        self._close(Return(results))
        return Function(
            self._definition.name,
            tuple(self._params),
            tuple(self._blocks),
            len(results),
        )

    def _bind_inputs(self) -> None:
        signature = self._definition.signature
        if signature is None:
            return
        for name in signature.inputs:
            if name in self._names:
                raise CompileError(
                    f"input name '{name}' is used twice", self._definition.token
                )
            self._names[name] = self._value()
        self._params = list(self._names.values())
        self._stack = list(self._params)

    def _results(self) -> tuple[Value, ...]:
        signature = self._definition.signature
        if signature is None:
            return tuple(self._stack)
        name, expected = self._definition.name, len(signature.outputs)
        if len(self._stack) < expected:
            raise self._error(
                f"'{name}' should leave {_plural(expected, 'value')} "
                f"but leaves {len(self._stack)}"
            )
        beneath = self._stack[: len(self._stack) - expected]
        if beneath != self._params[: len(beneath)]:
            raise self._error(
                f"'{name}' leaves {_plural(len(beneath), 'value')} "
                "beneath its results"
            )
        if beneath and not self._named_input_used:
            raise self._error(f"'{name}' does not consume all of its inputs")
        return tuple(self._stack[len(beneath) :])

    def _error(self, message: str) -> CompileError:
        return CompileError(message, self._definition.token)

    def _lower_nodes(self, nodes: Iterable[Node]) -> None:
        for node in nodes:
            match node:
                case Number(value):
                    self._push(self._const(value))
                case Times():
                    self._times(node)
                case Walk():
                    self._walk(node)
                case WordRef():
                    self._word(node)

    def _word(self, node: WordRef) -> None:
        name, token = node.name, node.token
        if name in self._names:
            self._named_input_used = True
            self._push(self._names[name])
        elif name == LOOP_INDEX:
            self._push(self._innermost_index(token))
        elif name in STACK_WORDS:
            arity, shuffle = STACK_WORDS[name]
            self._push(*shuffle(*self._pop(arity, token)))
        elif name in BINARY_WORDS:
            self._push(self._binary(BINARY_WORDS[name], *self._pop(2, token)))
        elif name in UNARY_WORDS:
            result = self._value()
            self._emit(Unary(UNARY_WORDS[name], result, *self._pop(1, token)))
            self._push(result)
        elif name == "c@":
            result = self._value()
            self._emit(Load8(result, *self._pop(1, token)))
            self._push(result)
        elif name == "c!":
            self._emit(Store8(*self._pop(2, token)))
        elif self._lowering.has_data(name):
            self._push(self._const(data_label(name)))
        elif self._lowering.defines(name):
            self._call(node)
        else:
            raise CompileError(f"unknown word '{name}'", token)

    def _innermost_index(self, token: Token) -> Value:
        if not self._loop_indices:
            raise CompileError("'I' outside a TIMES loop", token)
        return self._loop_indices[-1]

    def _call(self, node: WordRef) -> None:
        callee = self._lowering.function(node.name, node.token)
        arguments = tuple(self._pop(len(callee.params), node.token))
        results = tuple(self._value() for _ in range(callee.result_count))
        self._emit(Call(callee.name, results, arguments))
        self._push(*results)

    def _times(self, node: Times) -> None:
        (iterations,) = self._pop(1, node.token)
        number = next(self._loop_numbers)
        head, body, after = (
            f"times{number}.{part}" for part in ("head", "body", "after")
        )
        counter = self._value()
        carried = tuple(self._value() for _ in self._stack)
        self._close(Jump(head, (iterations, *self._stack)))
        self._open(head, (counter, *carried))
        self._close(BranchIfZero(counter, if_zero=after, otherwise=body))
        self._open(body, ())
        self._loop_body(node, head, counter, carried)
        self._open(after, ())
        self._stack = list(carried)

    def _loop_body(
        self, node: Times, head: str, counter: Value, carried: tuple[Value, ...]
    ) -> None:
        index = self._binary("sub", counter, self._const(1))
        self._stack = list(carried)
        self._loop_indices.append(index)
        self._loop_nodes(node, len(carried))
        self._loop_indices.pop()
        self._close(Jump(head, (index, *self._stack)))

    def _walk(self, node: Walk) -> None:
        start, iterations = self._pop(2, node.token)
        number = next(self._loop_numbers)
        head, body, after = (
            f"walk{number}.{part}" for part in ("head", "body", "after")
        )
        counter, pointer = self._value(), self._value()
        carried = tuple(self._value() for _ in self._stack)
        self._close(Jump(head, (iterations, start, *self._stack)))
        self._open(head, (counter, pointer, *carried))
        self._close(BranchIfZero(counter, if_zero=after, otherwise=body))
        self._open(body, ())
        self._stack = [*carried, pointer]
        self._loop_nodes(node, len(carried))
        index = self._binary("sub", counter, self._const(1))
        advanced = self._binary("add", pointer, self._const(1))
        self._close(Jump(head, (index, advanced, *self._stack)))
        self._open(after, ())
        self._stack = list(carried)

    def _loop_nodes(self, node: Times | Walk, expected_depth: int) -> None:
        self._loops_open += 1
        self._lower_nodes(node.body)
        self._loops_open -= 1
        drift = len(self._stack) - expected_depth
        if drift:
            raise CompileError(
                f"{node.token.text.upper()} body changes the stack depth by {drift}",
                node.token,
            )

    def _pop(self, amount: int, token: Token) -> list[Value]:
        while len(self._stack) < amount:
            self._stack.insert(0, self._implicit_input(token))
        taken = self._stack[len(self._stack) - amount :]
        del self._stack[len(self._stack) - amount :]
        return taken

    def _implicit_input(self, token: Token) -> Value:
        underflow = f"stack underflow at '{token.text}'"
        if self._loops_open:
            raise CompileError(f"{underflow} inside a loop", token)
        if self._definition.signature is not None:
            raise CompileError(underflow, token)
        value = self._value()
        self._params.insert(0, value)
        return value

    def _push(self, *values: Value) -> None:
        self._stack.extend(values)

    def _const(self, value: int | str) -> Value:
        result = self._value()
        self._emit(Const(result, value))
        return result

    def _binary(self, op: str, left: Value, right: Value) -> Value:
        result = self._value()
        self._emit(Binary(op, result, left, right))
        return result

    def _value(self) -> Value:
        return Value(next(self._value_ids))

    def _emit(self, instruction: Instruction) -> None:
        self._instructions.append(instruction)

    def _open(self, name: str, params: tuple[Value, ...]) -> None:
        self._block_name = name
        self._block_params = params
        self._instructions: list[Instruction] = []

    def _close(self, terminator: Terminator) -> None:
        self._blocks.append(
            Block(
                self._block_name,
                self._block_params,
                tuple(self._instructions),
                terminator,
            )
        )
