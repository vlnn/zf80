from collections.abc import Iterator

from zf80.instructions import Item, Label, instruction
from zf80.ir import (
    Binary,
    Block,
    BranchIfZero,
    Const,
    Instruction,
    Jump,
    Return,
    Terminator,
    Value,
)
from zf80.labels import block_label, result_slot, word_label
from zf80.regalloc import ACCUMULATOR, Allocation

HIGH = {"HL": "H", "DE": "D", "BC": "B"}
LOW = {"HL": "L", "DE": "E", "BC": "C"}
STEP = {"add": "INC", "sub": "DEC"}

Move = tuple[str, str | int]


def register_code(allocation: Allocation) -> list[Item]:
    return list(_RegisterCode(allocation).items())


def parallel_moves(moves: list[Move]) -> list[Item]:
    pending = {
        to: source
        for to, source in moves
        if isinstance(source, str) and to != source
    }
    items: list[Item] = []
    while pending:
        unread = [to for to in pending if to not in pending.values()]
        if unread:
            items += _copy(unread[0], pending.pop(unread[0]))
        else:
            items += _rotation(pending)
    for to, source in moves:
        if isinstance(source, int):
            items.append(instruction(f"LD {to},nn", source))
    return items


def _copy(to: str, source: str) -> list[Item]:
    return [
        instruction(f"LD {HIGH[to]},{HIGH[source]}"),
        instruction(f"LD {LOW[to]},{LOW[source]}"),
    ]


def _rotation(pending: dict[str, str]) -> list[Item]:
    start = next(iter(pending))
    if {start, pending[start]} == {"HL", "DE"} and pending[pending[start]] == start:
        del pending["HL"], pending["DE"]
        return [instruction("EX DE,HL")]
    items = [instruction(f"PUSH {start}")]
    current = start
    while (source := pending.pop(current)) != start:
        items += _copy(current, source)
        current = source
    items.append(instruction(f"POP {current}"))
    return items


def _only_tests(block: Block) -> bool:
    return not block.instructions and isinstance(block.terminator, BranchIfZero)


class _RegisterCode:
    def __init__(self, allocation: Allocation) -> None:
        self._allocation = allocation
        self._name = allocation.function.name
        self._blocks = {block.name: block for block in allocation.function.blocks}
        self._layout = [b for b in allocation.function.blocks if self._is_entered(b)]

    def items(self) -> Iterator[Item]:
        yield Label(word_label(self._name))
        for block, following in zip(self._layout, [*self._layout[1:], None]):
            yield Label(self._label(block.name))
            for item in block.instructions:
                yield from self._instruction(item)
            yield from self._terminator(
                block.terminator, following.name if following else None
            )

    def _is_entered(self, block: Block) -> bool:
        """A block that only tests is copied into its jumps, so it may be unreachable."""
        function = self._allocation.function
        branch_targets = {
            target
            for other in function.blocks
            if isinstance(other.terminator, BranchIfZero)
            for target in (other.terminator.if_zero, other.terminator.otherwise)
        }
        return (
            block is function.blocks[0]
            or not _only_tests(block)
            or block.name in branch_targets
        )

    def _instruction(self, item: Instruction) -> Iterator[Item]:
        match item:
            case Const(result, value):
                yield instruction(f"LD {self._register(result)},nn", value)
            case Binary() if self._allocation.steps_in_place(item):
                yield from self._step(item)
            case Binary(op="add"):
                yield from self._add(item)
            case Binary(op="sub"):
                yield from self._subtract(item)

    def _step(self, binary: Binary) -> Iterator[Item]:
        to, source = self._register(binary.result), self._register(binary.left)
        if to != source:
            yield from _copy(to, source)
        for _ in range(self._allocation.immediates[binary.right]):
            yield instruction(f"{STEP[binary.op]} {to}")

    def _add(self, binary: Binary) -> Iterator[Item]:
        left, right = self._register(binary.left), self._register(binary.right)
        if left == ACCUMULATOR:
            addend = right
        elif right == ACCUMULATOR:
            addend = left
        else:
            yield from _copy(ACCUMULATOR, left)
            addend = right
        yield instruction(f"ADD HL,{addend}")
        yield from self._from_accumulator(binary.result)

    def _subtract(self, binary: Binary) -> Iterator[Item]:
        left = self._register(binary.left)
        if left != ACCUMULATOR:
            yield from _copy(ACCUMULATOR, left)
        yield instruction("OR A")
        yield instruction(f"SBC HL,{self._register(binary.right)}")
        yield from self._from_accumulator(binary.result)

    def _from_accumulator(self, result: Value) -> Iterator[Item]:
        register = self._register(result)
        if register != ACCUMULATOR:
            yield from _copy(register, ACCUMULATOR)

    def _terminator(self, terminator: Terminator, following: str | None) -> Iterator[Item]:
        match terminator:
            case Return(values):
                yield from self._return(values)
            case Jump(target, arguments):
                yield from self._jump(target, arguments, following)
            case BranchIfZero():
                yield from self._branch(terminator, following)

    def _return(self, values: tuple[Value, ...]) -> Iterator[Item]:
        immediates = self._allocation.immediates
        slots = [result_slot(self._name, index) for index in range(len(values))]
        for value, slot in zip(values, slots):
            if value not in immediates:
                yield instruction(f"LD (nn),{self._register(value)}", slot)
        for value, slot in zip(values, slots):
            if value in immediates:
                yield instruction("LD HL,nn", immediates[value])
                yield instruction("LD (nn),HL", slot)
        yield instruction("RET")

    def _jump(
        self, target: str, arguments: tuple[Value, ...], following: str | None
    ) -> Iterator[Item]:
        block = self._blocks[target]
        yield from parallel_moves(
            [
                (self._register(param), self._source(argument))
                for param, argument in zip(block.params, arguments, strict=True)
            ]
        )
        if _only_tests(block):
            yield from self._branch(block.terminator, following)
        elif target != following:
            yield instruction("JP nn", self._label(target))

    def _branch(self, branch: BranchIfZero, following: str | None) -> Iterator[Item]:
        register = self._register(branch.value)
        if_zero, otherwise = self._label(branch.if_zero), self._label(branch.otherwise)
        yield instruction(f"LD A,{HIGH[register]}")
        yield instruction(f"OR {LOW[register]}")
        if following == branch.otherwise:
            yield instruction("JP Z,nn", if_zero)
        else:
            yield instruction("JP NZ,nn", otherwise)
            if following != branch.if_zero:
                yield instruction("JP nn", if_zero)

    def _source(self, value: Value) -> str | int:
        immediates = self._allocation.immediates
        return immediates[value] if value in immediates else self._register(value)

    def _register(self, value: Value) -> str:
        return self._allocation.registers[value]

    def _label(self, block: str) -> str:
        return block_label(self._name, block)
