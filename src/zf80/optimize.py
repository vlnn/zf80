from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import replace
from itertools import count

from zf80.ir import (
    Binary,
    Block,
    BranchIfZero,
    Call,
    Const,
    Function,
    Instruction,
    Jump,
    Module,
    Return,
    Terminator,
    Value,
)
from zf80.lower import ENTRY

CELL_MODULUS = 0x10000
LARGEST_ADDEND = 0x7FFF

Rename = Callable[[Value], Value]
Affine = tuple[Value | None, int]


def optimize(module: Module) -> Module:
    main = _Inliner(module).call_free(ENTRY)
    return Module({ENTRY: _to_fixed_point(main)})


def operands(item: Instruction | Terminator) -> tuple[Value, ...]:
    match item:
        case Const():
            return ()
        case Binary(_, _, left, right):
            return (left, right)
        case Call(_, _, arguments) | Jump(_, arguments):
            return arguments
        case BranchIfZero(value):
            return (value,)
        case Return(values):
            return values


def successors(terminator: Terminator) -> tuple[str, ...]:
    match terminator:
        case Jump(target):
            return (target,)
        case BranchIfZero(_, if_zero, otherwise):
            return (if_zero, otherwise)
        case Return():
            return ()


def defined_values(function: Function) -> Iterator[Value]:
    yield from function.params
    for block in function.blocks:
        yield from block.params
        for instruction in block.instructions:
            yield from _results(instruction)


def reverse_postorder(function: Function) -> list[Block]:
    by_name = {block.name: block for block in function.blocks}
    visited: set[str] = set()
    postorder: list[Block] = []

    def visit(name: str) -> None:
        if name in visited:
            return
        visited.add(name)
        for successor in successors(by_name[name].terminator):
            visit(successor)
        postorder.append(by_name[name])

    visit(function.blocks[0].name)
    return postorder[::-1]


def _results(instruction: Instruction) -> tuple[Value, ...]:
    match instruction:
        case Const(result) | Binary(_, result):
            return (result,)
        case Call(_, results):
            return results


def _with_operands(item, rename: Rename):
    match item:
        case Const():
            return item
        case Binary(_, _, left, right):
            return replace(item, left=rename(left), right=rename(right))
        case Call(_, _, arguments) | Jump(_, arguments):
            return replace(item, arguments=tuple(map(rename, arguments)))
        case BranchIfZero(value):
            return replace(item, value=rename(value))
        case Return(values):
            return replace(item, values=tuple(map(rename, values)))


def _with_results(instruction: Instruction, rename: Rename) -> Instruction:
    match instruction:
        case Const(result) | Binary(_, result):
            return replace(instruction, result=rename(result))
        case Call(_, results):
            return replace(instruction, results=tuple(map(rename, results)))


def _substituted(function: Function, mapping: dict[Value, Value]) -> Function:
    def resolve(value: Value) -> Value:
        while value in mapping:
            value = mapping[value]
        return value

    blocks = tuple(
        replace(
            block,
            instructions=tuple(_with_operands(i, resolve) for i in block.instructions),
            terminator=_with_operands(block.terminator, resolve),
        )
        for block in function.blocks
    )
    return replace(function, blocks=blocks)


def _fresh_ids(function: Function) -> Iterator[int]:
    return count(max((value.id for value in defined_values(function)), default=-1) + 1)


class _Inliner:
    def __init__(self, module: Module) -> None:
        self._module = module
        self._call_free: dict[str, Function] = {}

    def call_free(self, name: str) -> Function:
        if name not in self._call_free:
            function = self._module.functions[name]
            while (site := _first_call(function)) is not None:
                callee = self.call_free(site[2].callee)
                function = _inlined(function, site, callee)
            self._call_free[name] = function
        return self._call_free[name]


CallSite = tuple[int, int, Call]


def _first_call(function: Function) -> CallSite | None:
    for block_index, block in enumerate(function.blocks):
        for index, instruction in enumerate(block.instructions):
            if isinstance(instruction, Call):
                return block_index, index, instruction
    return None


def _inlined(function: Function, site: CallSite, callee: Function) -> Function:
    block_index, index, call = site
    block = function.blocks[block_index]
    prefix = f"inline{len(function.blocks)}."
    after_call = f"{prefix}return"
    before = replace(
        block,
        instructions=block.instructions[:index],
        terminator=Jump(prefix + callee.blocks[0].name, ()),
    )
    after = Block(
        after_call, call.results, block.instructions[index + 1 :], block.terminator
    )
    body = _copied_blocks(callee, call, prefix, after_call, _fresh_ids(function))
    blocks = (
        *function.blocks[:block_index],
        before,
        *body,
        after,
        *function.blocks[block_index + 1 :],
    )
    return replace(function, blocks=blocks)


def _copied_blocks(
    callee: Function, call: Call, prefix: str, after_call: str, ids: Iterator[int]
) -> list[Block]:
    renamed = dict(zip(callee.params, call.arguments, strict=True))

    def rename(value: Value) -> Value:
        if value not in renamed:
            renamed[value] = Value(next(ids))
        return renamed[value]

    def terminator(original: Terminator) -> Terminator:
        match _with_operands(original, rename):
            case Return(values):
                return Jump(after_call, values)
            case Jump(target, arguments):
                return Jump(prefix + target, arguments)
            case BranchIfZero(value, if_zero, otherwise):
                return BranchIfZero(value, prefix + if_zero, prefix + otherwise)

    return [
        Block(
            prefix + block.name,
            tuple(map(rename, block.params)),
            tuple(
                _with_results(_with_operands(i, rename), rename)
                for i in block.instructions
            ),
            terminator(block.terminator),
        )
        for block in callee.blocks
    ]


def _to_fixed_point(function: Function) -> Function:
    while True:
        improved = _without_dead_code(_with_merged_blocks(_simplified(function)))
        if improved == function:
            return function
        function = improved


def _simplified(function: Function) -> Function:
    return _Simplifier(function).run()


class _Simplifier:
    """Tracks every value as base + offset, folding chains of constant add/sub."""

    def __init__(self, function: Function) -> None:
        self._function = function
        self._ids = _fresh_ids(function)
        self._affine: dict[Value, Affine] = {}
        self._alias: dict[Value, Value] = {}

    def run(self) -> Function:
        blocks = tuple(self._block(b) for b in reverse_postorder(self._function))
        return replace(self._function, blocks=blocks)

    def _block(self, block: Block) -> Block:
        instructions: list[Instruction] = []
        for instruction in block.instructions:
            instructions.extend(
                self._instruction(_with_operands(instruction, self._resolve))
            )
        terminator = _with_operands(block.terminator, self._resolve)
        return replace(block, instructions=tuple(instructions), terminator=terminator)

    def _resolve(self, value: Value) -> Value:
        return self._alias.get(value, value)

    def _instruction(self, instruction: Instruction) -> list[Instruction]:
        match instruction:
            case Const(result, value):
                self._affine[result] = (None, value)
                return [instruction]
            case Binary():
                return self._binary(instruction)
            case Call():
                return [instruction]

    def _binary(self, binary: Binary) -> list[Instruction]:
        left, right = self._affine_of(binary.left), self._affine_of(binary.right)
        combined = _combined(binary.op, left, right)
        if combined is None:
            return [binary]
        base, offset = combined[0], combined[1] % CELL_MODULUS
        self._affine[binary.result] = (base, offset)
        if base is None:
            return [Const(binary.result, offset)]
        if offset == 0:
            self._alias[binary.result] = base
            return []
        if base == binary.left and right[0] is None:
            return [binary]
        return self._offset_from(binary.result, base, offset)

    def _affine_of(self, value: Value) -> Affine:
        return self._affine.get(value, (value, 0))

    def _offset_from(self, result: Value, base: Value, offset: int) -> list[Instruction]:
        op, amount = (
            ("add", offset)
            if offset <= LARGEST_ADDEND
            else ("sub", CELL_MODULUS - offset)
        )
        constant = Value(next(self._ids))
        self._affine[constant] = (None, amount)
        return [Const(constant, amount), Binary(op, result, base, constant)]


def _combined(op: str, left: Affine, right: Affine) -> Affine | None:
    (left_base, left_offset), (right_base, right_offset) = left, right
    if op == "add":
        if right_base is None:
            return left_base, left_offset + right_offset
        if left_base is None:
            return right_base, left_offset + right_offset
    if op == "sub":
        if right_base is None:
            return left_base, left_offset - right_offset
        if left_base == right_base:
            return None, left_offset - right_offset
    return None


def _with_merged_blocks(function: Function) -> Function:
    entry = function.blocks[0].name
    incoming = Counter(
        target for block in function.blocks for target in successors(block.terminator)
    )
    by_name = {block.name: block for block in function.blocks}
    for block in function.blocks:
        match block.terminator:
            case Jump(target, arguments) if (
                incoming[target] == 1 and target not in (entry, block.name)
            ):
                return _with_merged_blocks(
                    _merged(function, block, by_name[target], arguments)
                )
    return function


def _merged(
    function: Function, first: Block, second: Block, arguments: tuple[Value, ...]
) -> Function:
    joined = replace(
        first,
        instructions=first.instructions + second.instructions,
        terminator=second.terminator,
    )
    blocks = tuple(
        joined if block is first else block
        for block in function.blocks
        if block is not second
    )
    mapping = dict(zip(second.params, arguments, strict=True))
    return _substituted(replace(function, blocks=blocks), mapping)


def _without_dead_code(function: Function) -> Function:
    used = {
        value
        for block in function.blocks
        for item in (*block.instructions, block.terminator)
        for value in operands(item)
    }
    blocks = tuple(
        replace(
            block,
            instructions=tuple(
                i
                for i in block.instructions
                if isinstance(i, Call) or i.result in used
            ),
        )
        for block in function.blocks
    )
    pruned = replace(function, blocks=blocks)
    return function if pruned == function else _without_dead_code(pruned)
