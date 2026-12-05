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
)
from runtime_models import EXPECTED as ROUTINES

from zf80.addresses import Offset
from zf80.runtime import FRAMES, PAUSE, PORT_IN, PORT_OUT, SYNC
from zf80.labels import data_label, vector_label, word_named_by

CELL_MASK = 0xFFFF
DATA_START = 0xA000

BINARY = {
    "add": lambda left, right: left + right,
    "sub": lambda left, right: left - right,
    "and": lambda left, right: left & right,
    "or": lambda left, right: left | right,
    "xor": lambda left, right: left ^ right,
    "lt": lambda left, right: -((left ^ 0x8000) < (right ^ 0x8000)),
    "ult": lambda left, right: -(left < right),
    "eq": lambda left, right: -(left == right),
    "mul": lambda left, right: left * right,
    "lines": lambda left, right: left * right,
    "mulhi": lambda left, right: left * right >> 16,
    "udiv": lambda left, right: left // right,
    "umod": lambda left, right: left % right,
    "carry": lambda left, right: left + right >> 16,
    "borrow": lambda left, right: int(left < right),
}
UNARY = {
    "rol8": lambda value: ((value << 1) | ((value & 0xFF) >> 7)) & 0xFF,
    "shr1": lambda value: value >> 1,
}

Environment = dict[Value, int]


def _vector_operands(machine):
    return {vector_label(name) for name in machine.module.vectors}


def _nothing_connected(port: int) -> int:
    return 0xFF


class _Machine:
    def __init__(self, module: Module, port_input=_nothing_connected) -> None:
        self.module = module
        self.port_input = port_input
        self.port_writes: list[tuple[int, int]] = []
        self.frames = 0
        self.memory: dict[int, int] = {}
        self.addresses: dict[str, int] = {}
        self.targets: dict[str, str] = {}
        address = DATA_START
        for name, content in module.data.items():
            self.addresses[data_label(name)] = address
            self.memory.update(enumerate(content, start=address))
            address += len(content)


def run_function(module: Module, name: str, *arguments: int) -> tuple[int, ...]:
    return _run(_Machine(module), name, arguments)


def run_with_ports(module: Module, port_input) -> tuple[list[tuple[int, int]], tuple[int, ...]]:
    """The port writes `main` makes, as (port, value), and what it leaves."""
    machine = _Machine(module, port_input)
    results = _run(machine, "main", ())
    return machine.port_writes, results


def data_addresses(module: Module) -> dict[str, int]:
    """Where the interpreter puts each piece of data, by its label."""
    return dict(_Machine(module).addresses)


def _run(machine: _Machine, name: str, arguments: tuple[int, ...]) -> tuple[int, ...]:
    function = machine.module.functions[name]
    environment = dict(zip(function.params, arguments, strict=True))
    block = function.blocks[0]
    while True:
        _execute(machine, block, environment)
        match block.terminator:
            case Return(values):
                return tuple(environment[value] for value in values)
            case Jump(target, passed):
                block = _enter(function, target, passed, environment)
            case BranchIfZero(value, if_zero, otherwise):
                target = otherwise if environment[value] else if_zero
                block = _enter(function, target, (), environment)


def _execute(machine: _Machine, block: Block, environment: Environment) -> None:
    for instruction in block.instructions:
        match instruction:
            case Const(result, Offset(label, by)):
                environment[result] = (machine.addresses[label] + by) & CELL_MASK
            case Const(result, value):
                environment[result] = machine.addresses.get(value, value)
            case Binary(op, result, left, right):
                raw = BINARY[op](environment[left], environment[right])
                environment[result] = raw & CELL_MASK
            case Unary(op, result, operand):
                environment[result] = UNARY[op](environment[operand])
            case Load8(result, address):
                environment[result] = machine.memory.get(environment[address], 0)
            case Store8(value, address):
                machine.memory[environment[address]] = environment[value] & 0xFF
            case Load16(result, address):
                at = environment[address]
                low, high = (machine.memory.get(at + k & CELL_MASK, 0) for k in (0, 1))
                environment[result] = low | high << 8
            case Store16(value, address) if environment[address] in _vector_operands(machine):
                machine.targets[environment[address]] = environment[value]
            case Store16(value, address):
                at = environment[address]
                machine.memory[at] = environment[value] & 0xFF
                machine.memory[at + 1 & CELL_MASK] = environment[value] >> 8
            case Call(callee, results, passed) if callee in machine.module.vectors:
                target = word_named_by(machine.targets.get(vector_label(callee)))
                values = (
                    (0,) * len(results)
                    if target is None
                    else _run(machine, target, tuple(environment[a] for a in passed))
                )
                environment.update(zip(results, values, strict=True))
            case Call(callee, (), (value, port)) if callee == PORT_OUT:
                machine.port_writes.append((environment[port], environment[value] & 0xFF))
            case Call(callee, (result,), (port,)) if callee == PORT_IN:
                environment[result] = machine.port_input(environment[port]) & 0xFF
            case Call(callee, (), _) if callee.startswith(PAUSE):
                pass
            case Call(callee, (), ()) if callee == SYNC:
                machine.frames = (machine.frames + 1) & CELL_MASK
            case Call(callee, (result,), ()) if callee == FRAMES:
                environment[result] = machine.frames
            case Call(callee, results, passed) if callee in ROUTINES:
                values = ROUTINES[callee](*(environment[a] for a in passed))
                environment.update(zip(results, values))
            case Call(callee, results, passed):
                values = _run(machine, callee, tuple(environment[a] for a in passed))
                environment.update(zip(results, values, strict=True))


def _enter(
    function: Function,
    target: str,
    arguments: tuple[Value, ...],
    environment: Environment,
) -> Block:
    block = next(b for b in function.blocks if b.name == target)
    values = [environment[argument] for argument in arguments]
    environment.update(zip(block.params, values, strict=True))
    return block
