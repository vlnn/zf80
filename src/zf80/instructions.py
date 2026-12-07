from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from enum import Enum

from zf80.addresses import BYTE_MASK, Half, Offset, is_place

MEMORY_SIZE = 0x10000
WORD_MASK = 0xFFFF


class Operand(Enum):
    """RELATIVE is one byte, the distance from the instruction after this
    one to a label."""

    NONE = "none"
    BYTE = "byte"
    WORD = "word"
    RELATIVE = "relative"

    @property
    def size(self) -> int:
        return OPERAND_SIZES[self]


OPERAND_SIZES = {Operand.NONE: 0, Operand.BYTE: 1, Operand.WORD: 2, Operand.RELATIVE: 1}
REACH = range(-128, 128)


@dataclass(frozen=True)
class Opcode:
    """`ticks` is what the instruction takes, and for one that jumps only
    on a condition what it takes when it jumps. `ticks_passing` is what
    such a one takes when it goes on to the next instruction instead, where
    that differs."""

    mnemonic: str
    encoding: bytes
    operand: Operand
    ticks: int
    ticks_passing: int | None = None

    @property
    def size(self) -> int:
        return len(self.encoding) + self.operand.size


REGISTER_CODES = {"B": 0, "C": 1, "D": 2, "E": 3, "H": 4, "L": 5, "A": 7}
PAIR_CODES = {"BC": 0, "DE": 1, "HL": 2}

Row = tuple[str, bytes, Operand, int]


def _fixed_rows() -> list[Row]:
    rows = [
        ("NOP", "00", Operand.NONE, 4),
        ("LD HL,(nn)", "2a", Operand.WORD, 16),
        ("LD (nn),HL", "22", Operand.WORD, 16),
        ("LD BC,(nn)", "ed4b", Operand.WORD, 20),
        ("LD (nn),BC", "ed43", Operand.WORD, 20),
        ("LD DE,(nn)", "ed5b", Operand.WORD, 20),
        ("LD (nn),DE", "ed53", Operand.WORD, 20),
        ("EX DE,HL", "eb", Operand.NONE, 4),
        ("EX (SP),HL", "e3", Operand.NONE, 19),
        ("JP nn", "c3", Operand.WORD, 10),
        ("JP Z,nn", "ca", Operand.WORD, 10),
        ("JP NZ,nn", "c2", Operand.WORD, 10),
        ("JP C,nn", "da", Operand.WORD, 10),
        ("JP NC,nn", "d2", Operand.WORD, 10),
        ("JP PO,nn", "e2", Operand.WORD, 10),
        ("JP PE,nn", "ea", Operand.WORD, 10),
        ("JP P,nn", "f2", Operand.WORD, 10),
        ("JP M,nn", "fa", Operand.WORD, 10),
        ("JR e", "18", Operand.RELATIVE, 12),
        ("SBC A,n", "de", Operand.BYTE, 7),
        ("ADC A,n", "ce", Operand.BYTE, 7),
        ("CALL nn", "cd", Operand.WORD, 17),
        ("RET", "c9", Operand.NONE, 10),
        ("RLCA", "07", Operand.NONE, 4),
        ("RLA", "17", Operand.NONE, 4),
        ("LD A,(BC)", "0a", Operand.NONE, 7),
        ("LD A,(DE)", "1a", Operand.NONE, 7),
        ("LD (BC),A", "02", Operand.NONE, 7),
        ("LD (DE),A", "12", Operand.NONE, 7),
        ("LD A,(nn)", "3a", Operand.WORD, 13),
        ("LD (nn),A", "32", Operand.WORD, 13),
        ("LD (HL),n", "36", Operand.BYTE, 10),
        ("ADD A,n", "c6", Operand.BYTE, 7),
        ("SUB n", "d6", Operand.BYTE, 7),
        ("AND n", "e6", Operand.BYTE, 7),
        ("XOR n", "ee", Operand.BYTE, 7),
        ("OR n", "f6", Operand.BYTE, 7),
        ("CP n", "fe", Operand.BYTE, 7),
        ("CP (HL)", "be", Operand.NONE, 7),
        ("ADD A,(HL)", "86", Operand.NONE, 7),
        ("AND (HL)", "a6", Operand.NONE, 7),
        ("XOR (HL)", "ae", Operand.NONE, 7),
        ("OR (HL)", "b6", Operand.NONE, 7),
        ("DI", "f3", Operand.NONE, 4),
        ("EI", "fb", Operand.NONE, 4),
        ("IM 2", "ed5e", Operand.NONE, 8),
        ("LD I,A", "ed47", Operand.NONE, 9),
        ("OUT (C),A", "ed79", Operand.NONE, 12),
        ("IN A,(C)", "ed78", Operand.NONE, 12),
        ("PUSH AF", "f5", Operand.NONE, 11),
        ("POP AF", "f1", Operand.NONE, 10),
        ("HALT", "76", Operand.NONE, 4),
    ]
    return [(name, bytes.fromhex(code), operand, t) for name, code, operand, t in rows]


def _register_rows() -> list[Row]:
    codes = REGISTER_CODES
    loads = [
        (f"LD {to},{source}", bytes([0x40 | codes[to] << 3 | codes[source]]))
        for to in codes
        for source in codes
        if to != source
    ]
    ors = [
        (f"{name}{source}", bytes([base | codes[source]]))
        for name, base in (
            ("ADD A,", 0x80),
            ("ADC A,", 0x88),
            ("SBC A,", 0x98),
            ("SUB ", 0x90),
            ("AND ", 0xA0),
            ("XOR ", 0xA8),
            ("OR ", 0xB0),
            ("CP ", 0xB8),
        )
        for source in codes
    ]
    steps = [
        (f"{name} {register}", bytes([base | codes[register] << 3]))
        for name, base in (("INC", 0x04), ("DEC", 0x05))
        for register in codes
    ]
    return [(name, code, Operand.NONE, 4) for name, code in loads + ors + steps]


def _shift_rows() -> list[Row]:
    return [
        (f"{name} {register}", bytes([0xCB, base | code]), Operand.NONE, 8)
        for name, base in (("RL", 0x10), ("RR", 0x18), ("SLA", 0x20), ("SRL", 0x38))
        for register, code in REGISTER_CODES.items()
    ]


def _memory_rows() -> list[Row]:
    codes = REGISTER_CODES
    rows: list[Row] = []
    for register, code in codes.items():
        rows += [
            (f"LD {register},n", bytes([0x06 | code << 3]), Operand.BYTE, 7),
            (f"LD {register},(HL)", bytes([0x46 | code << 3]), Operand.NONE, 7),
            (f"LD (HL),{register}", bytes([0x70 | code]), Operand.NONE, 7),
        ]
    return rows


CONDITION_CODES = {"NZ": 0, "Z": 1, "NC": 2, "C": 3, "PO": 4, "PE": 5, "P": 6, "M": 7}
RELATIVE_CONDITIONS = ("NZ", "Z", "NC", "C")


def _two_timed() -> list[Opcode]:
    """The jumps and returns that take less time when they do not happen."""
    relative = [
        Opcode(f"JR {condition},e", bytes([0x20 | CONDITION_CODES[condition] << 3]), Operand.RELATIVE, 12, 7)
        for condition in RELATIVE_CONDITIONS
    ]
    returns = [
        Opcode(f"RET {condition}", bytes([0xC0 | code << 3]), Operand.NONE, 11, 5)
        for condition, code in CONDITION_CODES.items()
    ]
    return [*relative, *returns, Opcode("DJNZ e", b"\x10", Operand.RELATIVE, 13, 8)]


def _pair_rows() -> list[Row]:
    rows: list[Row] = []
    for pair, code in PAIR_CODES.items():
        shifted = code << 4
        rows += [
            (f"LD {pair},nn", bytes([0x01 | shifted]), Operand.WORD, 10),
            (f"INC {pair}", bytes([0x03 | shifted]), Operand.NONE, 6),
            (f"DEC {pair}", bytes([0x0B | shifted]), Operand.NONE, 6),
            (f"ADD HL,{pair}", bytes([0x09 | shifted]), Operand.NONE, 11),
            (f"SBC HL,{pair}", bytes([0xED, 0x42 | shifted]), Operand.NONE, 15),
            (f"ADC HL,{pair}", bytes([0xED, 0x4A | shifted]), Operand.NONE, 15),
            (f"PUSH {pair}", bytes([0xC5 | shifted]), Operand.NONE, 11),
            (f"POP {pair}", bytes([0xC1 | shifted]), Operand.NONE, 10),
        ]
    return rows


OPCODES = {
    mnemonic: Opcode(mnemonic, encoding, operand, ticks)
    for mnemonic, encoding, operand, ticks in (
        *_fixed_rows(),
        *_register_rows(),
        *_memory_rows(),
        *_shift_rows(),
        *_pair_rows(),
    )
} | {opcode.mnemonic: opcode for opcode in _two_timed()}


OperandValue = int | str | Offset | Half | None


@dataclass(frozen=True)
class Instruction:
    opcode: Opcode
    operand: OperandValue = None


@dataclass(frozen=True)
class Label:
    """Names the address it stands at, or one `ahead` bytes further on,
    which may be inside the instruction that follows."""

    name: str
    ahead: int = 0


@dataclass(frozen=True)
class Space:
    size: int


@dataclass(frozen=True)
class Headroom:
    """Something the code relies on and only the layout can settle: that
    the label lies at least `room` bytes below the top of memory, so an
    address that far past it does not wrap round to zero."""

    label: str
    room: int


class LayoutAssumptionBroken(ValueError):
    """The image came out somewhere the code was written not to expect."""


@dataclass(frozen=True)
class Bytes:
    content: bytes


@dataclass(frozen=True)
class Bank:
    """What follows goes into a RAM page, starting where the paged window
    starts, or back into memory that is always there when `page` is None."""

    page: int | None


@dataclass(frozen=True)
class Address:
    """Two bytes holding where a label is."""

    label: str


ADDRESS_SIZE = 2
WINDOW = 0xC000
PAGE_SIZE = MEMORY_SIZE - WINDOW
ADDRESS_BITS = 16
Item = Instruction | Label | Space | Bytes | Address | Bank | Headroom


@dataclass(frozen=True)
class Assembly:
    """`timing` gives the T-states of the instruction at each location,
    `banks` what goes into each RAM page from the window's start, `pages`
    the page of each label that is in one, and `moved` the words the
    compiler itself placed in pages. `stack_need` is the most bytes its
    stack holds at once, or None when that has no bound or was not asked."""

    org: int
    image: bytes
    symbols: dict[str, int]
    timing: dict[int, int] = field(default_factory=dict)
    banks: dict[int, bytes] = field(default_factory=dict)
    pages: dict[str, int] = field(default_factory=dict)
    moved: tuple[str, ...] = ()
    stack_need: int | None = None

    def location(self, label: str) -> int:
        return location(self.pages.get(label), self.symbols[label])


def location(page: int | None, address: int) -> int:
    """One number for where an instruction is: its address, with the RAM
    page above the address bits when it is in one. Pages share addresses."""
    return address if page is None else (page + 1) << ADDRESS_BITS | address


def instruction(mnemonic: str, operand: int | str | None = None) -> Instruction:
    opcode = OPCODES.get(mnemonic)
    if opcode is None:
        raise ValueError(f"unknown instruction '{mnemonic}'")
    _check_operand(opcode, operand)
    return Instruction(opcode, operand)


def assemble(items: Iterable[Item], org: int) -> Assembly:
    items = tuple(items)
    placed = tuple(_placed(items, org))
    symbols = _symbols(placed)
    sections: dict[int | None, bytearray] = {None: bytearray()}
    for page, address, item in placed:
        sections.setdefault(page, bytearray()).extend(_encoded(item, symbols, address))
    image = bytes(sections.pop(None))
    _check_fits(image, org, MEMORY_SIZE, "memory")
    for page, content in sections.items():
        _check_fits(content, WINDOW, MEMORY_SIZE, f"RAM page {page}")
    _check_layout(placed, symbols)
    banks = {page: bytes(content) for page, content in sections.items() if content}
    return Assembly(org, image, symbols, _timing(placed), banks, _label_pages(placed))


class ImageTooLarge(ValueError):
    """What was assembled does not fit where it has to go."""


def _check_fits(content: bytes, start: int, end: int, where: str) -> None:
    if start + len(content) > end:
        raise ImageTooLarge(
            f"image of {len(content)} bytes at {start:#06x} does not fit in {where}"
        )


Placed = tuple[int | None, int, Item]


def _placed(items: tuple[Item, ...], org: int) -> Iterator[Placed]:
    """Each item with the page it goes to and its address there."""
    counters: dict[int | None, int] = {None: org}
    page: int | None = None
    for item in items:
        if isinstance(item, Bank):
            page = item.page
            counters.setdefault(page, WINDOW)
            continue
        yield page, counters[page], item
        counters[page] += _size(item)


def _timing(placed: tuple[Placed, ...]) -> dict[int, int]:
    return {
        location(page, address): item.opcode.ticks
        for page, address, item in placed
        if isinstance(item, Instruction)
    }


def _label_pages(placed: tuple[Placed, ...]) -> dict[str, int]:
    return {
        item.name: page
        for page, _, item in placed
        if page is not None and isinstance(item, Label)
    }


def _check_operand(opcode: Opcode, operand: OperandValue) -> None:
    if opcode.operand is Operand.NONE and operand is not None:
        raise ValueError(f"{opcode.mnemonic} takes no operand")
    if opcode.operand is not Operand.NONE and operand is None:
        raise ValueError(f"{opcode.mnemonic} needs an operand")
    if opcode.operand is Operand.RELATIVE and not isinstance(operand, str):
        raise ValueError(f"{opcode.mnemonic} needs a label to measure the distance to")
    bits = 8 * opcode.operand.size
    if isinstance(operand, int) and not 0 <= operand < 1 << bits:
        raise ValueError(f"operand {operand} does not fit in {bits} bits")
    if is_place(operand) and opcode.operand is Operand.BYTE:
        raise ValueError(f"{opcode.mnemonic} cannot take a label")
    if isinstance(operand, Half) and opcode.operand is not Operand.BYTE:
        raise ValueError(f"{opcode.mnemonic} cannot take half an address")


def _symbols(placed: tuple[Placed, ...]) -> dict[str, int]:
    symbols: dict[str, int] = {}
    for _, address, item in placed:
        if isinstance(item, Label):
            if item.name in symbols:
                raise ValueError(f"label '{item.name}' is defined twice")
            symbols[item.name] = address + item.ahead
    return symbols


def size_of(items: Iterable[Item]) -> int:
    return sum(map(_size, items))


def _size(item: Item) -> int:
    match item:
        case Instruction(opcode):
            return opcode.size
        case Space(size):
            return size
        case Bytes(content):
            return len(content)
        case Address():
            return ADDRESS_SIZE
        case Label() | Headroom():
            return 0


def _encoded(item: Item, symbols: dict[str, int], address: int = 0) -> bytes:
    """`address` is where the item goes, which a relative jump measures from."""
    match item:
        case Instruction(opcode, operand) if opcode.operand is Operand.RELATIVE:
            return opcode.encoding + _distance(item, address, symbols)
        case Instruction(opcode, operand):
            return opcode.encoding + _operand_bytes(opcode, operand, symbols)
        case Space(size):
            return bytes(size)
        case Bytes(content):
            return content
        case Address(label):
            return _resolved(label, symbols).to_bytes(ADDRESS_SIZE, "little")
        case Label() | Headroom():
            return b""


def _operand_bytes(opcode: Opcode, operand: OperandValue, symbols: dict[str, int]) -> bytes:
    if operand is None:
        return b""
    return _number(operand, symbols).to_bytes(opcode.operand.size, "little")


def _distance(item: Instruction, address: int, symbols: dict[str, int]) -> bytes:
    """From the instruction after a relative jump to its label, in one signed byte."""
    distance = _resolved(item.operand, symbols) - (address + item.opcode.size)
    if distance not in REACH:
        raise ValueError(
            f"'{item.operand}' is {distance} bytes from {item.opcode.mnemonic}, "
            f"which reaches from {REACH.start} to {REACH.stop - 1}"
        )
    return distance.to_bytes(1, "little", signed=True)


def _number(operand: int | str | Offset | Half, symbols: dict[str, int]) -> int:
    match operand:
        case int():
            return operand
        case str():
            return _resolved(operand, symbols)
        case Offset(label, by):
            return (_resolved(label, symbols) + by) % MEMORY_SIZE
        case Half(of, shift):
            return _number(of, symbols) >> shift & BYTE_MASK


def _check_layout(placed: tuple[Placed, ...], symbols: dict[str, int]) -> None:
    for _, _, item in placed:
        if isinstance(item, Headroom) and _resolved(item.label, symbols) + item.room >= MEMORY_SIZE:
            raise LayoutAssumptionBroken(
                f"'{item.label}' is at {symbols[item.label]:#06x}, less than "
                f"{item.room} bytes below the top of memory"
            )


def _resolved(label: str, symbols: dict[str, int]) -> int:
    if label not in symbols:
        raise ValueError(f"undefined label '{label}'")
    return symbols[label]
