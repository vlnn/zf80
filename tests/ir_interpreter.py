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

CELL_MASK = 0xFFFF

OPERATIONS = {
    "add": lambda left, right: left + right,
    "sub": lambda left, right: left - right,
}

Environment = dict[Value, int]


def run_function(module: Module, name: str, *arguments: int) -> tuple[int, ...]:
    function = module.functions[name]
    environment = dict(zip(function.params, arguments, strict=True))
    block = function.blocks[0]
    while True:
        _execute(module, block, environment)
        match block.terminator:
            case Return(values):
                return tuple(environment[value] for value in values)
            case Jump(target, arguments_):
                block = _enter(function, target, arguments_, environment)
            case BranchIfZero(value, if_zero, otherwise):
                target = otherwise if environment[value] else if_zero
                block = _enter(function, target, (), environment)


def _execute(module: Module, block: Block, environment: Environment) -> None:
    for instruction in block.instructions:
        match instruction:
            case Const(result, value):
                environment[result] = value
            case Binary(op, result, left, right):
                raw = OPERATIONS[op](environment[left], environment[right])
                environment[result] = raw & CELL_MASK
            case Call(callee, results, arguments):
                values = run_function(
                    module, callee, *(environment[a] for a in arguments)
                )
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
