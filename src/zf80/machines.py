"""The machines zf80 builds for, as data.

A machine is how many RAM pages it has and which bits of which ports choose
the page seen in the window at #C000. The code that pages memory in, the
emulation of that paging and the snapshot headers are all derived from this.
"""

from collections.abc import Iterator
from dataclasses import dataclass

from zf80.instructions import Item, instruction

ALWAYS_AT_4000 = 5
ALWAYS_AT_8000 = 2
PAGE_AT_START = 0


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
    name: str
    pages: int
    fields: tuple[PageField, ...]
    z80_hardware: int

    @property
    def is_paged(self) -> bool:
        return bool(self.fields)

    @property
    def bank_pages(self) -> tuple[int, ...]:
        """Pages that code can be put in: every page that is not also part of
        the memory that is always there."""
        fixed = (ALWAYS_AT_4000, ALWAYS_AT_8000)
        return tuple(page for page in range(self.pages) if page not in fixed)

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
