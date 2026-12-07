"""Naive code generation: every value lives in its own static 16-bit slot."""

from collections.abc import Iterable, Iterator
from dataclasses import replace

from zf80.banking import packed
from zf80.instructions import (
    OPCODES,
    PAGE_SIZE,
    Bank,
    Bytes,
    Headroom,
    Instruction,
    Item,
    Label,
    Space,
    instruction,
    size_of,
)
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
    defined_values,
)
from zf80.labels import (
    ENTRY_LABEL,
    FRAME_COUNTER,
    INTERRUPT_HANDLER,
    PAGE_IN,
    PAGE_NOW,
    UNSET_VECTOR,
    far_label,
    data_label,
    START_LABEL,
    vector_label,
    block_label,
    result_slot,
    value_slot,
    word_label,
)
from zf80.levels import DEFAULT, Level
from zf80.machines import PAGE_AT_START, SPECTRUM_48K, Machine
from zf80.lower import ENTRY, words_referred_to
from zf80.errors import CompileError
from zf80.jumps import shortened
from zf80.placement import label_weights, placed, word_code
from zf80.regalloc import ABI_REGISTERS
from zf80.slots import slots_in_operands
from zf80.runtime import (
    COMPACT,
    NEED_THE_FRAME_INTERRUPT,
    NEED_THE_PAGING_ROUTINE,
    ROUTINES,
    Routine,
    argument_registers,
)

SLOT_SIZE = 2
JUMP = OPCODES["JP nn"].encoding
CALL = "CALL nn"
GOING_TO_A_WORD = (CALL, "JP nn", "JR e")
FILLING_THE_TABLE = "interrupt table fill"
BYTE_MASK = 0xFF

CARRY_FLAG_AS_A_CELL = (
    "SBC A,A",
    "LD E,A",
    "LD D,A",
    "XOR A",
    "LD H,A",
    "LD L,A",
    "SBC HL,DE",
)
COMPUTE_HL_OP_DE = {
    "add": ("ADD HL,DE",),
    "sub": ("OR A", "SBC HL,DE"),
    "and": ("LD A,L", "AND E", "LD L,A", "LD A,H", "AND D", "LD H,A"),
    "or": ("LD A,L", "OR E", "LD L,A", "LD A,H", "OR D", "LD H,A"),
    "xor": ("LD A,L", "XOR E", "LD L,A", "LD A,H", "XOR D", "LD H,A"),
    "carry": ("ADD HL,DE", *CARRY_FLAG_AS_A_CELL),
    "borrow": ("OR A", "SBC HL,DE", *CARRY_FLAG_AS_A_CELL),
}


def generate(
    module: Module, level: Level = DEFAULT, machine: Machine = SPECTRUM_48K
) -> list[Item]:
    """The whole image: code that is always in memory, then slots and data,
    then the words placed in RAM pages, page by page."""
    codes: dict[str, list[Item]] = {}
    slots: list[Item] = []
    for function in module.functions.values():
        codes[function.name], own_slots = _function_code(function, module, level)
        slots += own_slots
    homes = _homes(module, codes, machine)
    seen = {**module.windows, **homes}
    in_frames = _needs_the_frame_interrupt(module)
    installing = _frame_interrupt_installed(machine) if in_frames else ()
    starting = _switching_pages(_startup(module.functions[ENTRY], installing), None, seen)
    startup = shortened(starting, {}, level)
    resident: list[Item] = []
    paged: dict[int, list[Item]] = {}
    for name, code in codes.items():
        home = homes.get(name)
        destination = resident if home is None else paged.setdefault(home, [])
        destination += _switching_pages(code, seen.get(name), seen)
    for name, page in module.data_pages.items():
        paged.setdefault(page, []).extend(_datum(name, module.data[name]))
    in_pages = [item for page in sorted(paged) for item in (Bank(page), *paged[page])]
    entered = _entered_from_outside(seen, [*startup, *resident, *in_pages])
    return [
        *startup,
        *_assumed(module),
        *resident,
        *_routines_called([*resident, *in_pages], level),
        *_vectors(module),
        *(_frame_interrupt() if in_frames else ()),
        *_far_entries(entered, machine, _calls_one_of(module, NEED_THE_PAGING_ROUTINE)),
        *slots,
        *_data(module),
        *in_pages,
    ]


def _assumed(module: Module) -> Iterator[Item]:
    """What the words' code assumes of the layout, for the assembler to check."""
    assumed = {found for function in module.functions.values() for found in function.assumes}
    for label, room in sorted(assumed):
        yield Headroom(label, room)


def _homes(module: Module, codes: dict[str, list[Item]], machine: Machine) -> dict[str, int]:
    """The RAM page of every word that goes in one: those placed by hand
    where they were put, the floating ones wherever there is room."""
    if not module.banks and not module.floating and not module.data_pages:
        return {}
    banked = [*module.banks, *module.floating]
    data = {data_label(name): page for name, page in module.data_pages.items()}
    sizes = {name: size_of(codes[name]) for name in banked}
    sizes |= {data_label(name): len(module.data[name]) for name in module.data_pages}
    floating = packed(
        module.floating,
        sizes,
        {name: _words_reached(module.functions[name]) for name in banked},
        {**module.banks, **data},
        pages=machine.pages_to_fill,
        capacity=PAGE_SIZE,
    )
    return {**module.banks, **floating}


def _words_reached(function: Function) -> set[str]:
    called = {
        item.callee
        for block in function.blocks
        for item in block.instructions
        if isinstance(item, Call)
    }
    return called | set(words_referred_to(function))


def _entered_from_outside(seen: dict[str, int], items: list[Item]) -> dict[str, int]:
    """The words that some instruction reaches through their entry, with
    the page each has to find in the window."""
    used = {item.operand for item in items if isinstance(item, Instruction)}
    return {name: page for name, page in seen.items() if far_label(name) in used}


def _function_code(
    function: Function, module: Module, level: Level
) -> tuple[list[Item], list[Item]]:
    """A word's code and the memory slots it needs."""
    allocation = placed(function, function.name == ENTRY, level)
    if allocation is None and function.name != ENTRY:
        raise CompileError(
            f"'{function.name}' stays a call and needs more than three "
            "register pairs at once, which is not supported yet"
        )
    if allocation is None:
        return list(_code(function, module)), list(_slots(function))
    slots = list(_result_slots(function))
    code = word_code(allocation, level)
    for slot in allocation.spill_slots:
        if slot not in slots_in_operands(code):
            slots += [Label(slot), Space(SLOT_SIZE)]
    return shortened(code, label_weights(function), level), slots


def _switching_pages(
    code: Iterable[Item], page: int | None, seen: dict[str, int]
) -> list[Item]:
    """The code of a word that runs with `page` in the window, or with
    whatever its caller had if `page` is None, made to change pages where
    it has to. `seen` gives the page each word must find in the window.

    Every reference to such a word goes through the word's entry, which
    brings its page in and puts the caller's back. Only a call from code
    that runs with the same page goes straight to the word, and so does
    the jump that such a call becomes when the caller returns right after.
    """
    entry = {word_label(name): far_label(name) for name in seen}
    alike = {word_label(name) for name, wanted in seen.items() if wanted == page}

    def switching(item: Item) -> Item:
        if not isinstance(item, Instruction) or item.operand not in entry:
            return item
        if item.opcode.mnemonic in GOING_TO_A_WORD and item.operand in alike:
            return item
        return replace(item, operand=entry[item.operand])

    return [switching(item) for item in code]


def _far_entries(
    entered: dict[str, int], machine: Machine, paging_by_hand: bool = False
) -> Iterator[Item]:
    """For each word that has to find a page in the window, an entry that
    brings the page in, calls the word and puts the caller's page back;
    then the paging routine they share and the byte that remembers which
    page is in. A program that says PAGED has the routine and the byte
    whether or not any word has an entry."""
    if not entered and not paging_by_hand:
        return
    for name, page in sorted(entered.items()):
        yield Label(far_label(name))
        yield instruction("LD A,(nn)", PAGE_NOW)
        yield instruction("PUSH AF")
        yield instruction("LD A,n", page)
        yield instruction(CALL, PAGE_IN)
        yield instruction(CALL, word_label(name))
        yield instruction("POP AF")
        yield instruction("JP nn", PAGE_IN)
    yield Label(PAGE_IN)
    yield instruction("LD (nn),A", PAGE_NOW)
    yield from machine.page_in()
    yield instruction("RET")
    yield Label(PAGE_NOW)
    yield Bytes(bytes([PAGE_AT_START]))


def _vectors(module: Module) -> Iterator[Item]:
    """Each vector is a jump whose target IS overwrites. Until then it leads
    to a plain return."""
    for name in module.vectors:
        yield Label(word_label(name))
        yield Label(vector_label(name), ahead=len(JUMP))
        yield instruction("JP nn", UNSET_VECTOR)
    if module.vectors:
        yield Label(UNSET_VECTOR)
        yield instruction("RET")


def _routines_called(code: Iterable[Item], level: Level) -> Iterator[Item]:
    """The routines some instruction of `code` refers to. One that is
    written in place everywhere is referred to by none. Their jumps are
    made short only where size is all that counts: which way a routine's
    jumps go depends on the numbers it is given."""
    routines = COMPACT if level.compact_routines else ROUTINES
    used = {item.operand for item in code if isinstance(item, Instruction)}
    for name in sorted(routines):
        if word_label(name) in used:
            items = list(routines[name].items)
            yield from shortened(items, {}, level) if level.short_jump_loss is None else items


def _data(module: Module) -> Iterator[Item]:
    """The data that is always in memory."""
    for name, content in module.data.items():
        if name not in module.data_pages:
            yield from _datum(name, content)


def _datum(name: str, content: bytes) -> Iterator[Item]:
    yield Label(data_label(name))
    yield Bytes(content)


def _needs_the_frame_interrupt(module: Module) -> bool:
    return _calls_one_of(module, NEED_THE_FRAME_INTERRUPT)


def _calls_one_of(module: Module, routines: tuple[str, ...]) -> bool:
    return any(
        isinstance(item, Call) and item.callee in routines
        for function in module.functions.values()
        for block in function.blocks
        for item in block.instructions
    )


def _frame_interrupt_installed(machine: Machine) -> Iterator[Item]:
    """Sets up interrupt mode 2 with the handler below. The hardware puts
    any byte on the bus at an interrupt, so all 257 entries of the vector
    table hold the same byte, and the jump to the handler stands at the
    address made of that byte twice. Table and jump lie outside the image,
    below the stack, and are written here."""
    table, jump = machine.interrupt_table, machine.interrupt_jump
    byte = jump & BYTE_MASK
    yield instruction("DI")
    yield instruction("LD HL,nn", table)
    yield instruction("LD B,n", 0)
    yield Label(FILLING_THE_TABLE)
    yield instruction("LD (HL),n", byte)
    yield instruction("INC HL")
    yield instruction("DEC B")
    yield instruction("JP NZ,nn", FILLING_THE_TABLE)
    yield instruction("LD (HL),n", byte)
    yield instruction("LD A,n", JUMP[0])
    yield instruction("LD (nn),A", jump)
    yield instruction("LD HL,nn", INTERRUPT_HANDLER)
    yield instruction("LD (nn),HL", jump + len(JUMP))
    yield instruction("LD A,n", table >> 8)
    yield instruction("LD I,A")
    yield instruction("IM 2")
    yield instruction("EI")


def _frame_interrupt() -> Iterator[Item]:
    """The handler counts the frame and touches nothing else: INC HL leaves
    the flags alone."""
    yield Label(INTERRUPT_HANDLER)
    yield instruction("PUSH HL")
    yield instruction("LD HL,(nn)", FRAME_COUNTER)
    yield instruction("INC HL")
    yield instruction("LD (nn),HL", FRAME_COUNTER)
    yield instruction("POP HL")
    yield instruction("EI")
    yield instruction("RET")
    yield Label(FRAME_COUNTER)
    yield Bytes(bytes(SLOT_SIZE))


def _startup(main: Function, installing: Iterable[Item] = ()) -> Iterator[Item]:
    yield Label(ENTRY_LABEL)
    yield from installing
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
    for value in defined_values(function):
        yield Label(value_slot(function.name, value))
        yield Space(SLOT_SIZE)
    yield from _result_slots(function)


def _result_slots(function: Function) -> Iterator[Item]:
    for index in range(function.result_count):
        yield Label(result_slot(function.name, index))
        yield Space(SLOT_SIZE)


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
                case Binary("lt", result, left, right):
                    yield from self._less(result, left, right)
                case Binary("ult", result, left, right):
                    yield from self._below(result, left, right)
                case Binary("eq", result, left, right):
                    same = f"{self._slot(result)}.same"
                    yield self._load(left)
                    yield instruction("LD DE,(nn)", self._slot(right))
                    yield instruction("OR A")
                    yield instruction("SBC HL,DE")
                    yield instruction("LD HL,nn", 0)
                    yield instruction("JP NZ,nn", same)
                    yield instruction("DEC HL")
                    yield Label(same)
                    yield self._store(result)
                case Unary("shr1", result, operand):
                    yield self._load(operand)
                    yield instruction("SRL H")
                    yield instruction("RR L")
                    yield self._store(result)
                case Load16(result, address):
                    yield self._load(address)
                    for mnemonic in ("LD A,(HL)", "INC HL", "LD H,(HL)", "LD L,A"):
                        yield instruction(mnemonic)
                    yield self._store(result)
                case Store16(value, address):
                    yield instruction("LD DE,(nn)", self._slot(value))
                    yield self._load(address)
                    for mnemonic in ("LD (HL),E", "INC HL", "LD (HL),D"):
                        yield instruction(mnemonic)
                case Binary(op, result, left, right):
                    yield from self._binary(op, result, left, right)
                case Unary("rol8", result, operand):
                    yield self._load(operand)
                    yield instruction("LD A,L")
                    yield instruction("RLCA")
                    yield from self._store_byte_in_a(result)
                case Load8(result, address):
                    yield self._load(address)
                    yield instruction("LD A,(HL)")
                    yield from self._store_byte_in_a(result)
                case Store8(value, address):
                    yield self._load(value)
                    yield instruction("LD A,L")
                    yield self._load(address)
                    yield instruction("LD (HL),A")
                case Call():
                    yield from self._call(item)
        yield from self._terminator(block)

    def _store_byte_in_a(self, result: Value) -> Iterator[Item]:
        yield instruction("LD L,A")
        yield instruction("LD H,n", 0)
        yield self._store(result)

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

    def _less(self, result: Value, left: Value, right: Value) -> Iterator[Item]:
        plain = f"{self._slot(result)}.signed"
        yield self._load(left)
        yield instruction("LD DE,(nn)", self._slot(right))
        yield instruction("OR A")
        yield instruction("SBC HL,DE")
        yield instruction("JP PO,nn", plain)
        yield instruction("LD A,H")
        yield instruction("XOR n", 0x80)
        yield instruction("LD H,A")
        yield Label(plain)
        yield instruction("ADD HL,HL")
        yield instruction("SBC HL,HL")
        yield self._store(result)

    def _below(self, result: Value, left: Value, right: Value) -> Iterator[Item]:
        yield self._load(left)
        yield instruction("LD DE,(nn)", self._slot(right))
        yield instruction("OR A")
        yield instruction("SBC HL,DE")
        yield instruction("SBC HL,HL")
        yield self._store(result)

    def _call(self, call: Call) -> Iterator[Item]:
        for argument, register in zip(
            call.arguments, argument_registers(call.callee, ABI_REGISTERS)
        ):
            yield instruction(f"LD {register},(nn)", self._slot(argument))
        yield instruction("CALL nn", word_label(call.callee))
        for result, register in zip(call.results, ABI_REGISTERS):
            yield instruction(f"LD (nn),{register}", self._slot(result))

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
        return value_slot(self._function.name, value)

    def _label(self, block_name: str) -> str:
        return block_label(self._function.name, block_name)
