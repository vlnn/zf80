from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace

from zf80.addresses import Offset
from itertools import count


@dataclass(frozen=True)
class Value:
    id: int


@dataclass(frozen=True)
class Const:
    """A number, or an address the assembler works out: a label, or a
    label moved by an offset."""

    result: Value
    value: int | str | Offset


@dataclass(frozen=True)
class Binary:
    op: str
    result: Value
    left: Value
    right: Value


@dataclass(frozen=True)
class Call:
    callee: str
    results: tuple[Value, ...]
    arguments: tuple[Value, ...]


@dataclass(frozen=True)
class Unary:
    op: str
    result: Value
    operand: Value


@dataclass(frozen=True)
class Load8:
    result: Value
    address: Value


@dataclass(frozen=True)
class Store8:
    value: Value
    address: Value


@dataclass(frozen=True)
class Load16:
    result: Value
    address: Value


@dataclass(frozen=True)
class Store16:
    value: Value
    address: Value


@dataclass(frozen=True)
class LoadSlot:
    result: Value
    slot: str


@dataclass(frozen=True)
class StoreSlot:
    value: Value
    slot: str


@dataclass(frozen=True)
class Push:
    value: Value


@dataclass(frozen=True)
class Pop:
    result: Value


Instruction = (
    Const
    | Binary
    | Unary
    | Load8
    | Store8
    | Load16
    | Store16
    | Call
    | LoadSlot
    | StoreSlot
    | Push
    | Pop
)
HasEffects = Store8 | Store16 | Call | StoreSlot | Push | Pop


@dataclass(frozen=True)
class Jump:
    target: str
    arguments: tuple[Value, ...]


@dataclass(frozen=True)
class BranchIfZero:
    value: Value
    if_zero: str
    otherwise: str


@dataclass(frozen=True)
class Return:
    values: tuple[Value, ...]


Terminator = Jump | BranchIfZero | Return


@dataclass(frozen=True)
class Block:
    name: str
    params: tuple[Value, ...]
    instructions: tuple[Instruction, ...]
    terminator: Terminator


@dataclass(frozen=True)
class Function:
    """`passes` estimates how often each block runs for one run of the word.
    It is worked out once, before rewrites hide how often a loop turns, and
    is empty until then. `assumes` lists what the word's code relies on
    about the layout: each label with the bytes that have to lie between it
    and the top of memory. `reentered_through` names the callees through
    which the word can be entered again while it is still running; None
    says nobody has looked, and then every word it calls counts as one."""

    name: str
    params: tuple[Value, ...]
    blocks: tuple[Block, ...]
    result_count: int
    passes: dict[str, int] = field(default_factory=dict, compare=False)
    assumes: tuple[tuple[str, int], ...] = ()
    reentered_through: frozenset[str] | None = None


@dataclass(frozen=True)
class Module:
    """`banks` gives the RAM page of each word placed in one by hand,
    `resident` the words that must not be moved, `floating` the words the
    compiler is to place in whichever pages have room, `data_pages` the
    RAM page of each piece of data placed in one, and `windows` the page
    each resident word that asks for one wants in the window. `never_inlined`
    and `always_inlined` are the words that say NOINLINE and INLINE."""

    functions: dict[str, Function]
    data: dict[str, bytes] = field(default_factory=dict)
    vectors: tuple[str, ...] = ()
    banks: dict[str, int] = field(default_factory=dict)
    resident: frozenset[str] = frozenset()
    floating: tuple[str, ...] = ()
    data_pages: dict[str, int] = field(default_factory=dict)
    windows: dict[str, int] = field(default_factory=dict)
    never_inlined: frozenset[str] = frozenset()
    always_inlined: frozenset[str] = frozenset()

    def page_seen_by(self, name: str) -> int | None:
        """The page in the window whenever the word runs, if that is fixed."""
        return self.banks.get(name, self.windows.get(name))


def operands(item: Instruction | Terminator) -> tuple[Value, ...]:
    match item:
        case Const():
            return ()
        case Binary(_, _, left, right):
            return (left, right)
        case Unary(_, _, operand):
            return (operand,)
        case Load8(_, address) | Load16(_, address):
            return (address,)
        case Store8(value, address) | Store16(value, address):
            return (value, address)
        case LoadSlot() | Pop():
            return ()
        case StoreSlot(value) | Push(value):
            return (value,)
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
            yield from results(instruction)


def fresh_ids(function: Function) -> Iterator[int]:
    return count(max((value.id for value in defined_values(function)), default=-1) + 1)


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


def results(instruction: Instruction) -> tuple[Value, ...]:
    match instruction:
        case (
            Const(result)
            | Binary(_, result)
            | Unary(_, result)
            | Load8(result)
            | Load16(result)
            | LoadSlot(result)
            | Pop(result)
        ):
            return (result,)
        case Store8() | Store16() | StoreSlot() | Push():
            return ()
        case Call(_, results):
            return results


def with_operands(item, rename: Callable[[Value], Value]):
    match item:
        case Const():
            return item
        case Binary(_, _, left, right):
            return replace(item, left=rename(left), right=rename(right))
        case Unary(_, _, operand):
            return replace(item, operand=rename(operand))
        case Load8(_, address) | Load16(_, address):
            return replace(item, address=rename(address))
        case Store8(value, address) | Store16(value, address):
            return replace(item, value=rename(value), address=rename(address))
        case LoadSlot() | Pop():
            return item
        case StoreSlot(value) | Push(value):
            return replace(item, value=rename(value))
        case Call(_, _, arguments) | Jump(_, arguments):
            return replace(item, arguments=tuple(map(rename, arguments)))
        case BranchIfZero(value):
            return replace(item, value=rename(value))
        case Return(values):
            return replace(item, values=tuple(map(rename, values)))


def substituted(function: Function, mapping: dict[Value, Value]) -> Function:
    if not mapping:
        return function

    def resolve(value: Value) -> Value:
        while value in mapping:
            value = mapping[value]
        return value

    blocks = tuple(
        replace(
            block,
            instructions=tuple(with_operands(i, resolve) for i in block.instructions),
            terminator=with_operands(block.terminator, resolve),
        )
        for block in function.blocks
    )
    return replace(function, blocks=blocks)


def with_results(instruction: Instruction, rename: Callable[[Value], Value]) -> Instruction:
    match instruction:
        case (
            Const(result)
            | Binary(_, result)
            | Unary(_, result)
            | Load8(result)
            | Load16(result)
            | LoadSlot(result)
            | Pop(result)
        ):
            return replace(instruction, result=rename(result))
        case Store8() | Store16() | StoreSlot() | Push():
            return instruction
        case Call(_, results):
            return replace(instruction, results=tuple(map(rename, results)))
