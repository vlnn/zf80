from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import replace
from itertools import count

from zf80.ir import (
    defined_values,
    operands,
    results,
    reverse_postorder,
    substituted,
    with_operands,
    successors,
    Binary,
    Block,
    BranchIfZero,
    Call,
    Const,
    Function,
    Instruction,
    HasEffects,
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
from zf80.lower import ENTRY

CELL_MODULUS = 0x10000
LARGEST_ADDEND = 0x7FFF
SIGN_BIT = 0x8000


def _less(left: int, right: int) -> int:
    return 0xFFFF if (left ^ SIGN_BIT) < (right ^ SIGN_BIT) else 0


BITWISE = {"and": int.__and__, "or": int.__or__, "xor": int.__xor__, "lt": _less}

Rename = Callable[[Value], Value]
Affine = tuple[Value | None, int]


def optimize(module: Module) -> Module:
    inliner = _Inliner(module, _recursive(module))
    functions: dict[str, Function] = {}
    pending = [ENTRY]
    while pending:
        name = pending.pop()
        if name not in functions:
            functions[name] = _to_fixed_point(inliner.inlined(name))
            pending += _callees(functions[name])
    return Module(functions, _data_used(functions.values(), module.data))


def _callees(function: Function) -> list[str]:
    return [
        i.callee
        for block in function.blocks
        for i in block.instructions
        if isinstance(i, Call)
    ]


def _recursive(module: Module) -> frozenset[str]:
    """Words that can reach themselves through calls; these keep their calls."""

    def reaches_itself(name: str) -> bool:
        seen: set[str] = set()
        pending = _callees(module.functions[name])
        while pending:
            callee = pending.pop()
            if callee == name:
                return True
            if callee not in seen:
                seen.add(callee)
                pending += _callees(module.functions[callee])
        return False

    return frozenset(filter(reaches_itself, module.functions))


def _data_used(functions: Iterable[Function], data: dict[str, int]) -> dict[str, int]:
    labels = {
        i.value
        for function in functions
        for block in function.blocks
        for i in block.instructions
        if isinstance(i, Const)
    }
    return {name: size for name, size in data.items() if data_label(name) in labels}


def _with_results(instruction: Instruction, rename: Rename) -> Instruction:
    match instruction:
        case Const(result) | Binary(_, result) | Unary(_, result) | Load8(result):
            return replace(instruction, result=rename(result))
        case Store8():
            return instruction
        case Call(_, results):
            return replace(instruction, results=tuple(map(rename, results)))


def _fresh_ids(function: Function) -> Iterator[int]:
    return count(max((value.id for value in defined_values(function)), default=-1) + 1)


class _Inliner:
    def __init__(self, module: Module, recursive: frozenset[str]) -> None:
        self._module = module
        self._recursive = recursive
        self._done: dict[str, Function] = {}

    def inlined(self, name: str) -> Function:
        if name not in self._done:
            function = self._module.functions[name]
            while (site := _first_call(function, self._recursive)) is not None:
                function = _inlined(function, site, self.inlined(site[2].callee))
            self._done[name] = function
        return self._done[name]


CallSite = tuple[int, int, Call]


def _first_call(function: Function, kept: frozenset[str]) -> CallSite | None:
    for block_index, block in enumerate(function.blocks):
        for index, instruction in enumerate(block.instructions):
            if isinstance(instruction, Call) and instruction.callee not in kept:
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
        match with_operands(original, rename):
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
                _with_results(with_operands(i, rename), rename)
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
                self._instruction(with_operands(instruction, self._resolve))
            )
        terminator = with_operands(block.terminator, self._resolve)
        return replace(block, instructions=tuple(instructions), terminator=terminator)

    def _resolve(self, value: Value) -> Value:
        return self._alias.get(value, value)

    def _instruction(self, instruction: Instruction) -> list[Instruction]:
        match instruction:
            case Const(result, int(value)):
                self._affine[result] = (None, value)
                return [instruction]
            case Binary():
                return self._binary(instruction)
            case _:
                return [instruction]

    def _binary(self, binary: Binary) -> list[Instruction]:
        left, right = self._affine_of(binary.left), self._affine_of(binary.right)
        if binary.op in BITWISE and left[0] is None and right[0] is None:
            folded = BITWISE[binary.op](left[1], right[1])
            self._affine[binary.result] = (None, folded)
            return [Const(binary.result, folded)]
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
    return substituted(replace(function, blocks=blocks), mapping)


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
                if isinstance(i, HasEffects) or used.intersection(results(i))
            ),
        )
        for block in function.blocks
    )
    pruned = replace(function, blocks=blocks)
    return function if pruned == function else _without_dead_code(pruned)
