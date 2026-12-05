from dataclasses import dataclass


@dataclass(frozen=True)
class Value:
    id: int


@dataclass(frozen=True)
class Const:
    result: Value
    value: int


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


Instruction = Const | Binary | Call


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
    name: str
    params: tuple[Value, ...]
    blocks: tuple[Block, ...]
    result_count: int


@dataclass(frozen=True)
class Module:
    functions: dict[str, Function]
