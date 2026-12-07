from collections.abc import Iterator
from itertools import count

from dataclasses import replace

from zf80 import bytewise
from zf80.addresses import half_of
from zf80.instructions import Instruction as Emitted
from zf80.instructions import Item, Label, instruction
from zf80.ir import (
    Binary,
    Block,
    BranchIfZero,
    Call,
    Const,
    Instruction,
    Jump,
    Load8,
    Load16,
    LoadSlot,
    Pop,
    Push,
    Return,
    Store8,
    Store16,
    StoreSlot,
    Terminator,
    Unary,
    Value,
    defined_values,
    operands,
    results,
)
from zf80.labels import block_label, result_slot, seldom_label, word_label
from zf80.levels import DEFAULT, Level
from zf80.liveness import backwards, live_out
from zf80.peephole import tidy
from zf80.runtime import argument_registers, pairs_changed_by, routine_called
from zf80.regalloc import ABI_REGISTERS, ACCUMULATOR, OVERLAPS, Allocation

HIGH = {"HL": "H", "DE": "D", "BC": "B"}
SINGLES = ("B", "C", "D", "E", "H", "L")
LOW = {"HL": "L", "DE": "E", "BC": "C"} | {single: single for single in SINGLES}
PAIR_OF = {"H": "HL", "L": "HL", "D": "DE", "E": "DE", "B": "BC", "C": "BC"}
STEP = {"add": "INC", "sub": "DEC"}
OPPOSITE = {"add": "sub", "sub": "add"}
SWAPS_WITH_ACCUMULATOR = "DE"
AFTER_EXCHANGE = {"HL": "DE", "DE": "HL", "BC": "BC"}
BITWISE = {"and": "AND", "or": "OR", "xor": "XOR"}
BYTE_MASK = 0xFF
SIGN_BIT = 0x80
WIDE_OPERATIONS = {
    "add": ((LOW, 0, "ADD A,"), (HIGH, 8, "ADC A,")),
    "sub": ((LOW, 0, "SUB "), (HIGH, 8, "SBC A,")),
}
CARRY_FROM = {"carry": "add", "borrow": "sub"}
BYTE_OPERATIONS = {
    "add": "ADD A,",
    "sub": "SUB ",
    "and": "AND ",
    "or": "OR ",
    "xor": "XOR ",
}

Move = tuple[str, str | int]


def register_code(allocation: Allocation, level: Level = DEFAULT) -> list[Item]:
    code = _RegisterCode(allocation, level.copied_test_limit, level.compact_routines)
    return tidy(list(code.items()), _returned_in(allocation))


def _returned_in(allocation: Allocation) -> frozenset[str]:
    """The registers a caller reads after the word returns; the entry word
    leaves its results in memory."""
    if allocation.is_entry:
        return frozenset()
    pairs = ABI_REGISTERS[: allocation.function.result_count]
    return frozenset("".join(pairs))


def parallel_moves(moves: list[Move]) -> list[Item]:
    """Sequences moves that must appear simultaneous.

    A destination or source is a pair, a single register, or a constant.
    Everything is broken into byte moves; a cycle goes round through A.
    """
    moves = [(to, source) for to, source in moves if to != source]
    if _is_plain_exchange(moves):
        others = [m for m in moves if m not in EXCHANGE]
        return [instruction("EX DE,HL"), *parallel_moves(others)]
    pending: dict[str, str] = {}
    constants: list[Item] = []
    for to, source in moves:
        if to in HIGH and source in HIGH:
            pending[LOW[to]], pending[HIGH[to]] = LOW[source], HIGH[source]
        elif to in HIGH and source in LOW:
            pending[LOW[to]] = source
            constants.append(instruction(f"LD {HIGH[to]},n", 0))
        elif to in HIGH:
            constants.append(instruction(f"LD {to},nn", source))
        elif source in LOW:
            pending[to] = LOW[source]
        else:
            constants.append(instruction(f"LD {to},n", source & BYTE_MASK))
    pending = {to: source for to, source in pending.items() if to != source}
    items: list[Item] = []
    while pending:
        unread = [to for to in pending if to not in pending.values()]
        if unread:
            items.append(instruction(f"LD {unread[0]},{pending.pop(unread[0])}"))
        else:
            items += _rotation(pending)
    return [*items, *constants]


def _pairs_written_by(moves: list[Move]) -> set[str]:
    return {PAIR_OF.get(to, to) for to, source in moves if to != source}


EXCHANGE = (("HL", "DE"), ("DE", "HL"))
EXCHANGED = ("HL", "DE", "H", "L", "D", "E")


def _is_plain_exchange(moves: list[Move]) -> bool:
    """True when HL and DE swap and no other move reads either of them."""
    others = [m for m in moves if m not in EXCHANGE]
    return len(others) == len(moves) - 2 and not any(
        source in EXCHANGED for _, source in others
    )


def _copy(to: str, source: str) -> list[Item]:
    return [
        instruction(f"LD {HIGH[to]},{HIGH[source]}"),
        instruction(f"LD {LOW[to]},{LOW[source]}"),
    ]


def _rotation(pending: dict[str, str]) -> list[Item]:
    start = next(iter(pending))
    items = [instruction(f"LD A,{start}")]
    current = start
    while (source := pending.pop(current)) != start:
        items.append(instruction(f"LD {current},{source}"))
        current = source
    items.append(instruction(f"LD {current},A"))
    return items


def _last_flag_setter(block: Block) -> Instruction | None:
    """The block's last instruction, ignoring trailing ones that leave flags alone."""
    for item in reversed(block.instructions):
        if not isinstance(item, LoadSlot | StoreSlot | Const | Push | Pop):
            return item
    return None


def _only_tests(block: Block) -> bool:
    return not block.instructions and isinstance(block.terminator, BranchIfZero)


class _RegisterCode:
    def __init__(
        self,
        allocation: Allocation,
        copied_test_limit: int,
        compact_routines: bool = False,
    ) -> None:
        self._allocation = allocation
        self._copied_test_limit = copied_test_limit
        self._compact_routines = compact_routines
        self._facts = allocation.facts
        self._zero_high: set[str] = set()
        self._flags_from: Instruction | None = None
        self._last: Instruction | None = None
        self._local_labels = count()
        self._sign_is_exact = False
        self._name = allocation.function.name
        self._blocks = {block.name: block for block in allocation.function.blocks}
        self._live_after = self._live_after_each_instruction()
        self._position = ("", 0)
        self._halved_counters = self._counters_in_halves()
        self._layout = [b for b in allocation.function.blocks if self._is_entered(b)]

    def items(self) -> Iterator[Item]:
        yield Label(word_label(self._name))
        yield from parallel_moves(
            [
                (self._register(param), register)
                for param, register in zip(self._allocation.function.params, ABI_REGISTERS)
            ]
        )
        for block, following in zip(self._layout, [*self._layout[1:], None]):
            yield Label(self._label(block.name))
            yield from self._body(block, following.name if following else None)

    def _body(self, block: Block, following: str | None) -> Iterator[Item]:
        self._flags_from = _last_flag_setter(block)
        self._last = block.instructions[-1] if block.instructions else None
        self._zero_high = set()
        for index, item in enumerate(block.instructions):
            self._position = (block.name, index)
            yield from self._instruction(item)
        yield from self._terminator(block.terminator, following)

    def _is_entered(self, block: Block) -> bool:
        """A short block ending in a test is copied into its jumps, so it may be
        unreachable."""
        function = self._allocation.function
        branch_targets = {
            target
            for other in function.blocks
            if isinstance(other.terminator, BranchIfZero)
            for target in (other.terminator.if_zero, other.terminator.otherwise)
        }
        return (
            block is function.blocks[0]
            or not self._tests_shortly(block)
            or block.name in branch_targets
        )

    def _tests_shortly(self, block: Block) -> bool:
        """True for a block cheap enough to repeat wherever something jumps to
        it, which turns a loop tested at the top into one tested at the bottom."""
        return (
            isinstance(block.terminator, BranchIfZero)
            and len(block.instructions) <= self._copied_test_limit
        )

    def _instruction(self, item: Instruction) -> Iterator[Item]:
        if not self._facts.in_a.intersection(operands(item)):
            self._zero_high: set[str] = set()
        match item:
            case Const(result, value):
                register = self._register(result)
                if register in HIGH:
                    yield instruction(f"LD {register},nn", value)
                else:
                    yield instruction(f"LD {register},n", value & BYTE_MASK)
            case Binary():
                yield from self._binary(item)
            case Unary("rol8", result, operand):
                yield from self._low_byte_to_a(operand)
                yield instruction("RLCA")
                yield from self._byte_from_a(result, (operand,))
            case Unary("widen" | "copy", result, operand):
                to, source = self._register(result), self._register(operand)
                if source in HIGH:
                    if to != source:
                        yield from _copy(to, source)
                else:
                    if LOW[to] != source:
                        yield instruction(f"LD {LOW[to]},{source}")
                    yield instruction(f"LD {HIGH[to]},n", 0)
            case Unary("shr1", result, operand):
                to, source = self._register(result), self._register(operand)
                if to != source:
                    yield from _copy(to, source)
                yield instruction(f"SRL {HIGH[to]}")
                yield instruction(f"RR {LOW[to]}")
            case Load8(result, address):
                yield self._at(address, "LD A,({})")
                if result in self._allocation.fused:
                    yield instruction("OR A")
                else:
                    yield from self._byte_from_a(result, ())
            case Load16(result, address):
                yield from self._fetch_cell(self._register(result), address)
            case Store16(value, address):
                yield from self._store_cell(self._register(value), address)
            case Store8():
                yield from self._store(item)
            case Call():
                yield from self._call(item)
            case Push(value):
                yield instruction(f"PUSH {self._register(value)}")
            case Pop(result):
                yield instruction(f"POP {self._register(result)}")
            case LoadSlot(result, slot):
                yield instruction(f"LD {self._register(result)},(nn)", slot)
            case StoreSlot(value, slot):
                yield instruction(f"LD (nn),{self._register(value)}", slot)

    def _call(self, call: Call) -> Iterator[Item]:
        """Calls a word; pairs holding values needed afterwards ride the stack.

        When the call can lead back into this word, its static slots ride
        the stack too. EX (SP),HL moves a slot there and back without
        disturbing HL.
        """
        slots = self._allocation.spill_slots if self._may_come_back(call.callee) else ()
        for slot in slots:
            yield instruction("PUSH HL")
            yield instruction("LD HL,(nn)", slot)
            yield instruction("EX (SP),HL")
        yield from self._call_keeping_registers(call)
        for slot in reversed(slots):
            yield instruction("EX (SP),HL")
            yield instruction("LD (nn),HL", slot)
            yield instruction("POP HL")

    def _may_come_back(self, callee: str) -> bool:
        """A runtime routine calls no word, and nothing calls the entry."""
        if self._allocation.is_entry or routine_called(callee) is not None:
            return False
        through = self._allocation.function.reentered_through
        return through is None or callee in through

    def _call_keeping_registers(self, call: Call) -> Iterator[Item]:
        """The pairs holding what is wanted after the call are saved round
        it, those of them that passing the arguments or the callee changes."""
        passing: list[Move] = [
            (register, self._source(argument))
            for argument, register in zip(
                call.arguments, argument_registers(call.callee, ABI_REGISTERS)
            )
        ]
        changed = _pairs_written_by(passing) | pairs_changed_by(call.callee, self._compact_routines)
        saved = [pair for pair in self._pairs_held_through(call) if pair in changed]
        for register in saved:
            yield instruction(f"PUSH {register}")
        yield from parallel_moves(passing)
        yield from self._entered(call.callee)
        yield from parallel_moves(
            [
                (self._register(result), register)
                for result, register in zip(call.results, ABI_REGISTERS)
            ]
        )
        for register in reversed(saved):
            yield instruction(f"POP {register}")

    def _pairs_held_through(self, call: Call) -> list[str]:
        held = [self._register(value) for value in self._allocation.saved[call]]
        return list(dict.fromkeys(PAIR_OF.get(register, register) for register in held))

    def _entered(self, callee: str) -> Iterator[Item]:
        """A call, or the routine itself where it is short and speed counts."""
        routine = routine_called(callee)
        in_place = routine is not None and routine.short
        if in_place and (routine.never_called or not self._compact_routines):
            yield from self._written_here(routine.body)
        else:
            yield instruction("CALL nn", word_label(callee))

    def _written_here(self, body: tuple[Item, ...]) -> Iterator[Item]:
        """A routine's body with labels of its own, since it may stand in
        more than one place."""
        site = next(self._local_labels)
        own = {
            item.name: self._label(f"{item.name}.{site}")
            for item in body
            if isinstance(item, Label)
        }
        for item in body:
            if isinstance(item, Label):
                yield Label(own[item.name])
            elif isinstance(item, Emitted) and item.operand in own:
                yield replace(item, operand=own[item.operand])
            else:
                yield item

    def _compare(self, binary: Binary) -> Iterator[Item]:
        """Subtracts right from left through A, leaving sign and overflow flags."""
        if binary.op == "eq":
            yield from self._equality(binary)
            return
        immediates = self._allocation.immediates
        if binary.result in self._allocation.unsigned:
            yield from self._compare_unsigned(binary)
            return
        self._sign_is_exact = (
            immediates.get(binary.right) == 0 and binary.left not in immediates
        )
        if self._sign_is_exact:
            yield self._half_to_a(binary.left, HIGH, 8)
            yield instruction("OR A")
        else:
            for half, shift, operation in ((LOW, 0, "SUB "), (HIGH, 8, "SBC A,")):
                yield self._half_to_a(binary.left, half, shift)
                yield self._half_applied(operation, binary.right, half, shift)
        if binary.result in self._allocation.fused:
            return
        yield from self._sign_fixed_for_overflow()
        register = self._register(binary.result)
        yield instruction("RLCA")
        yield instruction("SBC A,A")
        yield instruction(f"LD {LOW[register]},A")
        yield instruction(f"LD {HIGH[register]},A")

    def _compare_unsigned(self, binary: Binary) -> Iterator[Item]:
        """Leaves carry set when left is below right; against a whole number of
        pages only the high bytes matter."""
        limit = self._allocation.immediates.get(binary.right)
        whole_pages = isinstance(limit, int) and limit & BYTE_MASK == 0
        for half, shift, operation in ((LOW, 0, "SUB "), (HIGH, 8, "SBC A,")):
            if whole_pages and shift == 0:
                continue
            yield self._half_to_a(binary.left, half, shift)
            yield self._half_applied(
                "SUB " if whole_pages else operation, binary.right, half, shift
            )
        if binary.result in self._allocation.fused:
            return
        register = self._register(binary.result)
        yield instruction("SBC A,A")
        yield instruction(f"LD {LOW[register]},A")
        yield instruction(f"LD {HIGH[register]},A")

    def _equality(self, binary: Binary) -> Iterator[Item]:
        """Leaves all-ones in the result when both cells match; a fused one waits
        for its branch."""
        if binary.result in self._allocation.fused:
            return
        register = self._register(binary.result)
        yield self._half_to_a(binary.left, LOW, 0)
        yield self._half_applied("XOR ", binary.right, LOW, 0)
        if not self._both_bytes(binary):
            yield instruction(f"LD {LOW[register]},A")
            yield self._half_to_a(binary.left, HIGH, 8)
            yield self._half_applied("XOR ", binary.right, HIGH, 8)
            yield instruction(f"OR {LOW[register]}")
        yield instruction("SUB n", 1)
        yield instruction("SBC A,A")
        yield instruction(f"LD {LOW[register]},A")
        yield instruction(f"LD {HIGH[register]},A")

    def _both_bytes(self, binary: Binary) -> bool:
        """True when neither side can have a high byte, so the low bytes decide."""

        def is_byte(value: Value) -> bool:
            constant = self._allocation.immediates.get(value)
            if constant is not None:
                return isinstance(constant, int) and constant <= BYTE_MASK
            return value in self._facts.byte

        return is_byte(binary.left) and is_byte(binary.right)

    def _branch_on_equal(
        self, branch: BranchIfZero, binary: Binary, following: str | None
    ) -> Iterator[Item]:
        differ = self._label(branch.if_zero)
        yield self._half_to_a(binary.left, LOW, 0)
        yield self._half_applied("CP ", binary.right, LOW, 0)
        if not self._both_bytes(binary):
            yield instruction("JP NZ,nn", differ)
            yield self._seldom(branch.if_zero)
            yield self._half_to_a(binary.left, HIGH, 8)
            yield self._half_applied("CP ", binary.right, HIGH, 8)
        if following == branch.otherwise:
            yield instruction("JP NZ,nn", differ)
        else:
            yield instruction("JP Z,nn", self._label(branch.otherwise))
            yield from self._goto(branch.if_zero, following)

    def _seldom(self, block: str) -> Label:
        return Label(seldom_label(self._name, block, next(self._local_labels)))

    def _wide_with_constant(self, binary: Binary) -> Iterator[Item]:
        """Adds or subtracts a constant a byte at a time, tying up no other pair."""
        to = self._register(binary.result)
        amount = self._allocation.immediates[binary.right]
        if amount & BYTE_MASK == 0 and self._register(binary.left) in HIGH:
            yield from self._whole_pages(binary, amount >> 8)
            return
        for half, shift, operation in WIDE_OPERATIONS[binary.op]:
            yield self._half_to_a(binary.left, half, shift)
            yield self._half_applied(operation, binary.right, half, shift)
            yield instruction(f"LD {half[to]},A")

    def _whole_pages(self, binary: Binary, pages: int) -> Iterator[Item]:
        """A multiple of 256 changes the high byte alone."""
        to, source = self._register(binary.result), self._register(binary.left)
        if to != source:
            yield instruction(f"LD {LOW[to]},{LOW[source]}")
        single_steps = {1: STEP[binary.op], BYTE_MASK: STEP[OPPOSITE[binary.op]]}
        if to == source and pages in single_steps:
            yield instruction(f"{single_steps[pages]} {HIGH[to]}")
        else:
            _, _, operation = WIDE_OPERATIONS[binary.op][0]
            yield instruction(f"LD A,{HIGH[source]}")
            yield instruction(f"{operation}n", pages)
            yield instruction(f"LD {HIGH[to]},A")

    def _half_to_a(self, value: Value, half: dict[str, str], shift: int) -> Item:
        """Loads one byte of a value; a value in a single register has no high byte."""
        constant = self._allocation.immediates.get(value)
        if constant is not None:
            return instruction("LD A,n", half_of(constant, shift))
        register = self._register(value)
        if register not in half:
            return instruction("LD A,n", 0)
        return instruction(f"LD A,{half[register]}")

    def _half_applied(
        self, operation: str, value: Value, half: dict[str, str], shift: int
    ) -> Item:
        constant = self._allocation.immediates.get(value)
        if constant is not None:
            return instruction(f"{operation}n", half_of(constant, shift))
        register = self._register(value)
        if register not in half:
            return instruction(f"{operation}n", 0)
        return instruction(f"{operation}{half[register]}")

    def _sign_fixed_for_overflow(self) -> Iterator[Item]:
        if self._sign_is_exact:
            return
        plain = self._label(f"signed{next(self._local_labels)}")
        yield instruction("JP PO,nn", plain)
        yield instruction("XOR n", SIGN_BIT)
        yield Label(plain)

    def _binary(self, binary: Binary) -> Iterator[Item]:
        match self._allocation.path(binary):
            case bytewise.STEP:
                yield from self._step(binary)
            case bytewise.BYTE:
                yield from self._byte_binary(binary)
            case bytewise.WIDE_WITH_BYTE:
                yield from self._wide_with_byte(binary)
            case bytewise.CELL_LOGIC:
                yield from self._bitwise(binary)
            case bytewise.COMPARE:
                yield from self._compare(binary)
            case bytewise.CARRY:
                yield from self._carry(binary)
            case bytewise.WIDE_WITH_CONSTANT:
                yield from self._wide_with_constant(binary)
            case _ if binary.op == "add":
                yield from self._add(binary)
            case _:
                yield from self._subtract(binary)

    def _carry(self, binary: Binary) -> Iterator[Item]:
        """Adds or subtracts both cells for the carry alone, which ends up in A
        as 0 or 1."""
        for half, shift, operation in WIDE_OPERATIONS[CARRY_FROM[binary.op]]:
            yield self._half_to_a(binary.left, half, shift)
            yield self._half_applied(operation, binary.right, half, shift)
        yield instruction("LD A,n", 0)
        yield instruction("RLA")
        yield from self._byte_from_a(binary.result, ())

    def _at(self, address: Value, template: str) -> Item:
        """An instruction addressing memory through a pair or at a known address."""
        known = self._allocation.immediates.get(address)
        if known is None:
            return instruction(template.format(self._register(address)))
        return instruction(template.format("nn"), known)

    def _fetch_cell(self, to: str, address: Value) -> Iterator[Item]:
        if to == ACCUMULATOR:
            mnemonics = ("LD A,(HL)", "INC HL", "LD H,(HL)", "LD L,A")
        else:
            mnemonics = (
                f"LD {LOW[to]},(HL)",
                "INC HL",
                f"LD {HIGH[to]},(HL)",
                *self._back_to(address),
            )
        yield from map(instruction, mnemonics)

    def _store_cell(self, source: str, address: Value) -> Iterator[Item]:
        if source not in HIGH:
            yield instruction(f"LD (HL),{source}")
            yield instruction("INC HL")
            yield instruction("LD (HL),n", 0)
            yield from map(instruction, self._back_to(address))
            return
        if source == ACCUMULATOR:
            mnemonics = ("LD A,L", "LD (HL),A", "LD A,H", "INC HL", "LD (HL),A", "DEC HL")
        else:
            mnemonics = (
                f"LD (HL),{LOW[source]}",
                "INC HL",
                f"LD (HL),{HIGH[source]}",
                *self._back_to(address),
            )
        yield from map(instruction, mnemonics)

    def _back_to(self, address: Value) -> tuple[str, ...]:
        """Steps HL back to the cell's address if HL holds anything still wanted:
        the address itself, or the value it was copied from."""
        registers = self._allocation.registers
        kept = any(
            registers.get(value) == ACCUMULATOR
            for value in self._live_after[self._position]
        )
        return ("DEC HL",) if kept else ()

    def _store(self, store: Store8) -> Iterator[Item]:
        immediates = self._allocation.immediates
        constant = immediates.get(store.value)
        through_hl = (
            store.address not in immediates
            and self._register(store.address) == ACCUMULATOR
        )
        if store.value in self._facts.in_a or not through_hl:
            yield from self._low_byte_to_a(store.value)
            yield self._at(store.address, "LD ({}),A")
        elif constant is None:
            yield instruction(f"LD (HL),{LOW[self._register(store.value)]}")
        else:
            yield instruction("LD (HL),n", constant & BYTE_MASK)

    def _byte_binary(self, binary: Binary) -> Iterator[Item]:
        first, second = binary.left, binary.right
        if second in self._facts.in_a and first not in self._facts.in_a:
            first, second = second, first
        yield from self._low_byte_to_a(first)
        constant = self._allocation.immediates.get(second)
        keeps_every_bit = binary.op == "and" and (constant or 0) & BYTE_MASK == BYTE_MASK
        fused = binary.result in self._allocation.fused
        if keeps_every_bit and not fused and self._already_in_place(binary, first):
            return
        if not keeps_every_bit:
            yield self._apply_to_a(BYTE_OPERATIONS[binary.op], second)
        elif fused:
            yield instruction("OR A")
        if not fused:
            yield from self._byte_from_a(binary.result, (binary.left, binary.right))

    def _already_in_place(self, binary: Binary, source: Value) -> bool:
        """True when masking with 255 would copy a single register onto itself."""
        registers = self._allocation.registers
        return (
            binary.result in registers
            and source in registers
            and registers[binary.result] == registers[source]
            and registers[source] not in HIGH
        )

    def _apply_to_a(self, operation: str, value: Value) -> Item:
        constant = self._allocation.immediates.get(value)
        if constant is not None:
            return instruction(f"{operation}n", constant & BYTE_MASK)
        if value in self._facts.in_a:
            return instruction(f"{operation}A")
        return instruction(f"{operation}{LOW[self._register(value)]}")

    def _wide_with_byte(self, binary: Binary) -> Iterator[Item]:
        """Combines the zero-extended byte in A with a cell held in a pair."""
        cell = binary.right if binary.left in self._facts.in_a else binary.left
        source, to = self._register(cell), self._register(binary.result)
        if binary.op == "add":
            if to != source:
                yield from _copy(to, source)
            for mnemonic in (
                f"ADD A,{LOW[to]}",
                f"LD {LOW[to]},A",
                f"ADC A,{HIGH[to]}",
                f"SUB {LOW[to]}",
                f"LD {HIGH[to]},A",
            ):
                yield instruction(mnemonic)
        else:
            yield instruction(f"{BYTE_OPERATIONS[binary.op]}{LOW[source]}")
            yield instruction(f"LD {LOW[to]},A")
            if to != source:
                yield instruction(f"LD {HIGH[to]},{HIGH[source]}")

    def _byte_from_a(self, result: Value, read: tuple[Value, ...]) -> Iterator[Item]:
        """Stores A as `result`, zeroing the high byte only if someone reads it.

        A pair that held a byte with a zero high byte, read earlier in this
        chain, still has that zero: nothing in a chain writes a pair.
        """
        facts = self._facts
        self._zero_high |= {
            self._register(value)
            for value in read
            if value in self._allocation.registers
            and value in facts.byte
            and value not in facts.low_only
        }
        if result in facts.in_a:
            return
        register = self._register(result)
        yield instruction(f"LD {LOW[register]},A")
        if (
            register in HIGH
            and result not in facts.low_only
            and register not in self._zero_high
        ):
            yield instruction(f"LD {HIGH[register]},n", 0)

    def _low_byte_to_a(self, value: Value) -> Iterator[Item]:
        immediates = self._allocation.immediates
        if value in self._facts.in_a:
            return
        if value in immediates:
            yield instruction("LD A,n", immediates[value] & BYTE_MASK)
        else:
            yield instruction(f"LD A,{LOW[self._register(value)]}")

    def _bitwise(self, binary: Binary) -> Iterator[Item]:
        to = self._register(binary.result)
        operation = f"{BITWISE[binary.op]} "
        for half, shift in ((LOW, 0), (HIGH, 8)):
            yield self._half_to_a(binary.left, half, shift)
            yield self._half_applied(operation, binary.right, half, shift)
            yield instruction(f"LD {half[to]},A")

    def _step(self, binary: Binary) -> Iterator[Item]:
        if binary.result in self._halved_counters.values():
            return
        to, source = self._register(binary.result), self._register(binary.left)
        amount = self._allocation.immediates[binary.right]
        step = STEP[binary.op]
        if self._steps_as_a_byte(binary):
            yield instruction(f"DEC {LOW[to]}")
        elif to not in HIGH or binary.result in self._facts.low_only:
            if LOW[to] != LOW[source]:
                yield instruction(f"LD {LOW[to]},{LOW[source]}")
            yield from [instruction(f"{step} {LOW[to]}")] * amount
        elif source not in HIGH:
            if LOW[to] != source:
                yield instruction(f"LD {LOW[to]},{source}")
            yield instruction(f"LD {HIGH[to]},n", 0)
            yield from [instruction(f"{step} {to}")] * amount
        else:
            if to != source:
                yield from _copy(to, source)
            yield from [instruction(f"{step} {to}")] * amount

    def _steps_as_a_byte(self, binary: Binary) -> bool:
        return binary.result in self._allocation.byte_steps and self._register(
            binary.result
        ) == self._register(binary.left)

    def _add(self, binary: Binary) -> Iterator[Item]:
        to = self._register(binary.result)
        left, right = self._register(binary.left), self._register(binary.right)
        through_accumulator = to == ACCUMULATOR or (
            ACCUMULATOR in (left, right)
            and not self._accumulator_is_kept(binary.result)
        )
        if through_accumulator and ACCUMULATOR in (left, right):
            yield instruction(f"ADD HL,{right if left == ACCUMULATOR else left}")
            yield from self._from_accumulator(binary.result)
        elif through_accumulator:
            yield from _copy(ACCUMULATOR, left)
            yield instruction(f"ADD HL,{right}")
        elif to == SWAPS_WITH_ACCUMULATOR and to in (left, right):
            other = right if left == to else left
            yield instruction("EX DE,HL")
            yield instruction(f"ADD HL,{AFTER_EXCHANGE[other]}")
            yield instruction("EX DE,HL")
        else:
            yield from self._byte_by_byte(binary)

    def _subtract(self, binary: Binary) -> Iterator[Item]:
        to, left = self._register(binary.result), self._register(binary.left)
        if to == left == ACCUMULATOR:
            yield instruction("OR A")
            yield instruction(f"SBC HL,{self._register(binary.right)}")
        else:
            yield from self._byte_by_byte(binary)

    def _byte_by_byte(self, binary: Binary) -> Iterator[Item]:
        """Works between any three pairs and leaves every other register alone."""
        to = self._register(binary.result)
        left, right = self._register(binary.left), self._register(binary.right)
        for half, _, operation in WIDE_OPERATIONS[binary.op]:
            yield instruction(f"LD A,{half[left]}")
            yield instruction(f"{operation}{half[right]}")
            yield instruction(f"LD {half[to]},A")

    def _live_after_each_instruction(self) -> dict[tuple[str, int], frozenset[Value]]:
        function = self._allocation.function
        registers = self._allocation.registers
        unregistered = {v for v in defined_values(function) if v not in registers}
        after_block = live_out(function, unregistered)
        live: dict[tuple[str, int], frozenset[Value]] = {}
        for block in function.blocks:
            steps = list(backwards(block, after_block[block.name], unregistered))
            for index, (_, live_after) in enumerate(reversed(steps[1:])):
                live[block.name, index] = live_after
        return live

    def _accumulator_is_kept(self, result: Value) -> bool:
        """True when HL still holds another value after the current instruction."""
        registers = self._allocation.registers
        return any(
            registers.get(other) in OVERLAPS[ACCUMULATOR]
            for other in self._live_after[self._position] - {result}
        )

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
            case BranchIfZero(value) if value in self._allocation.fused:
                op = getattr(self._last, "op", None)
                if op == "eq":
                    yield from self._branch_on_equal(terminator, self._last, following)
                elif op in bytewise.ORDERINGS:
                    yield from self._branch_on_less(terminator, following)
                else:
                    yield from self._branch(terminator, following, flags_set=True)
            case BranchIfZero():
                yield from self._branch(terminator, following)

    def _branch_on_less(
        self, branch: BranchIfZero, following: str | None
    ) -> Iterator[Item]:
        if branch.value in self._allocation.unsigned:
            less, not_less = "JP C,nn", "JP NC,nn"
        else:
            yield from self._sign_fixed_for_overflow()
            less, not_less = "JP M,nn", "JP P,nn"
        if following == branch.otherwise:
            yield instruction(not_less, self._label(branch.if_zero))
        else:
            yield instruction(less, self._label(branch.otherwise))
            yield from self._goto(branch.if_zero, following)

    def _return(self, values: tuple[Value, ...]) -> Iterator[Item]:
        if not self._allocation.is_entry:
            yield from parallel_moves(
                [
                    (register, self._source(value))
                    for value, register in zip(values, ABI_REGISTERS)
                ]
            )
            yield instruction("RET")
            return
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
                (self._register(param), self._start_of(param, argument))
                for param, argument in zip(block.params, arguments, strict=True)
            ]
        )
        if not self._tests_shortly(block):
            yield from self._goto(target, following)
            return
        if not _only_tests(block):
            yield from self._body(block, following)
            return
        branch = block.terminator
        tested = dict(zip(block.params, arguments)).get(branch.value)
        if tested in self._allocation.immediates:
            known = self._allocation.immediates[tested]
            yield from self._goto(
                branch.otherwise if known else branch.if_zero, following
            )
        elif self._left_flags(tested):
            yield from self._branch(branch, following, flags_set=True)
        elif tested in self._halved_counters.values():
            pair = self._register(branch.value)
            yield instruction(f"DEC {LOW[pair]}")
            yield instruction("JP NZ,nn", self._label(branch.otherwise))
            yield self._seldom(target)
            yield instruction(f"DEC {HIGH[pair]}")
            yield from self._branch(branch, following, flags_set=True)
        elif tested in self._allocation.byte_steps:
            low = LOW[self._register(branch.value)]
            yield instruction(f"INC {low}")
            yield instruction(f"DEC {low}")
            yield from self._branch(branch, following, flags_set=True)
        else:
            yield from self._branch(branch, following)

    def _start_of(self, param: Value, argument: Value) -> str | int:
        """What a jump moves into a parameter. A count run as two nested 8-bit
        counts starts with its high half one up, unless the low half is zero."""
        source = self._source(argument)
        if param in self._halved_counters and isinstance(source, int):
            return (source + BYTE_MASK >> 8 & BYTE_MASK) << 8 | source & BYTE_MASK
        return source

    def _counters_in_halves(self) -> dict[Value, Value]:
        """Counters, with their decrements, that stay in one pair all along."""
        registers = self._allocation.registers
        return {
            counter: step
            for step, counter in self._allocation.halved_steps.items()
            if registers.get(step) == registers.get(counter) and registers.get(step) in HIGH
        }

    def _left_flags(self, tested: Value | None) -> bool:
        """True when the last flag-changing instruction was the 8-bit step of `tested`.

        Moves on the edge are loads, exchanges, pushes and pops, none of which
        change flags.
        """
        step = self._flags_from
        return (
            isinstance(step, Binary)
            and step.result == tested
            and self._steps_as_a_byte(step)
        )

    def _goto(self, target: str, following: str | None) -> Iterator[Item]:
        if target != following:
            yield instruction("JP nn", self._label(target))

    def _branch(
        self, branch: BranchIfZero, following: str | None, flags_set: bool = False
    ) -> Iterator[Item]:
        if_zero, otherwise = self._label(branch.if_zero), self._label(branch.otherwise)
        register = None if flags_set else self._register(branch.value)
        just_loaded = isinstance(self._last, Load8) and self._last.result == branch.value
        if just_loaded and not flags_set:
            yield instruction("OR A")
        elif register in HIGH:
            yield instruction(f"LD A,{HIGH[register]}")
            yield instruction(f"OR {LOW[register]}")
        elif register is not None:
            yield instruction(f"LD A,{register}")
            yield instruction("OR A")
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
