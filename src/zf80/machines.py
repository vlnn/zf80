"""The machines zf80 builds for, as data.

A machine is how many RAM pages it has and which bits of which ports choose
the page seen in the window at #C000. The code that pages memory in, the
emulation of that paging and the snapshot headers are all derived from this.
"""

from collections.abc import Iterator
from dataclasses import dataclass

from zf80.instructions import MEMORY_SIZE, WINDOW, Item, instruction

ALWAYS_AT_4000 = 5
ALWAYS_AT_8000 = 2
PAGE_AT_START = 0
WINDOW_START = WINDOW
PAGE_OF_MEMORY = 0x100
FRAME_OF_A_48K = 69_888
LINE_OF_A_48K = 224


@dataclass(frozen=True)
class PageField:
    """Some bits of the page number as one port wants them: `width` bits of
    the page from `from_bit` up, written from `to_bit` up, with the bits in
    `always` set beside them."""

    port: int
    from_bit: int
    width: int
    to_bit: int
    always: int = 0

    @property
    def mask(self) -> int:
        return (1 << self.width) - 1

    def value_for(self, page: int) -> int:
        return (page >> self.from_bit & self.mask) << self.to_bit | self.always

    def page_bits(self, value: int) -> int:
        return (value >> self.to_bit & self.mask) << self.from_bit

    @property
    def page_mask(self) -> int:
        return self.mask << self.from_bit


@dataclass(frozen=True)
class Machine:
    """`frame_ticks` is the T-states from one frame interrupt to the next
    and `line_ticks` those of one scan line. `contended` are the RAM pages
    the ULA shares with the screen, where code runs slower."""

    name: str
    pages: int
    fields: tuple[PageField, ...]
    z80_hardware: int
    frame_ticks: int = FRAME_OF_A_48K
    line_ticks: int = LINE_OF_A_48K
    contended: tuple[int, ...] = ()

    @property
    def is_paged(self) -> bool:
        return bool(self.fields)

    @property
    def stack_top(self) -> int:
        """Where the stack starts: the top of the memory that is always there."""
        return WINDOW_START if self.is_paged else MEMORY_SIZE

    @property
    def interrupt_table(self) -> int:
        """Where the 257 bytes of the mode 2 vector table go: the last whole
        page but one below the stack's top, which leaves the stack 255 bytes."""
        return self.stack_top - 2 * PAGE_OF_MEMORY

    @property
    def interrupt_jump(self) -> int:
        """Where the jump to the handler goes. Every entry of the table
        holds the same byte twice over, so the address is that byte twice;
        it lies just below the table."""
        byte = (self.interrupt_table >> 8) - 1
        return byte << 8 | byte

    @property
    def bank_pages(self) -> tuple[int, ...]:
        """Pages that code can be put in: every page that is not also part of
        the memory that is always there."""
        fixed = (ALWAYS_AT_4000, ALWAYS_AT_8000)
        return tuple(page for page in range(self.pages) if page not in fixed)

    @property
    def pages_to_fill(self) -> tuple[int, ...]:
        """The pages code can be put in, in the order to fill them: those
        that run at full speed first."""
        return tuple(sorted(self.bank_pages, key=lambda page: (page in self.contended, page)))

    def port_values(self, page: int) -> dict[int, int]:
        return {field.port: field.value_for(page) for field in self.fields}

    def page_after(self, page: int, port: int, value: int) -> int:
        """The page in the window once `value` has been written to `port`."""
        for field in self.fields:
            if field.port == port:
                page = page & ~field.page_mask | field.page_bits(value)
        return page

    def page_in(self) -> Iterator[Item]:
        """Code that brings the page whose number is in A into the window. It
        changes A and the flags and nothing else."""
        yield instruction("PUSH BC")
        for field in self.fields:
            last = field is self.fields[-1]
            if not last:
                yield instruction("PUSH AF")
            yield from _port_write(field)
            if not last:
                yield instruction("POP AF")
        yield instruction("POP BC")


def _port_write(field: PageField) -> Iterator[Item]:
    yield from [instruction("SRL A")] * field.from_bit
    yield instruction("AND n", field.mask)
    yield from [instruction("ADD A,A")] * field.to_bit
    if field.always:
        yield instruction("OR n", field.always)
    yield instruction("LD BC,nn", field.port)
    yield instruction("OUT (C),A")


PAGING_PORT = 0x7FFD
EXTENDED_PAGING_PORT = 0x1FFD
ROM_48K = 0x10

SPECTRUM_48K = Machine("48k", pages=0, fields=(), z80_hardware=0)
SPECTRUM_128K = Machine(
    "128k",
    pages=8,
    fields=(PageField(PAGING_PORT, from_bit=0, width=3, to_bit=0, always=ROM_48K),),
    z80_hardware=4,
    frame_ticks=70_908,
    line_ticks=228,
    contended=(1, 3, 5, 7),
)
SCORPION = Machine(
    "scorpion",
    pages=16,
    fields=(
        PageField(EXTENDED_PAGING_PORT, from_bit=3, width=1, to_bit=4),
        PageField(PAGING_PORT, from_bit=0, width=3, to_bit=0, always=ROM_48K),
    ),
    z80_hardware=10,
)
MACHINES = {machine.name: machine for machine in (SPECTRUM_48K, SPECTRUM_128K, SCORPION)}
