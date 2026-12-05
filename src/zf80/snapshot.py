from collections.abc import Mapping

from zf80.instructions import WINDOW
from zf80.machines import (
    ALWAYS_AT_4000,
    ALWAYS_AT_8000,
    EXTENDED_PAGING_PORT,
    PAGE_AT_START,
    PAGING_PORT,
    SPECTRUM_48K,
    SPECTRUM_128K,
    Machine,
)

MEMORY_SIZE = 0x10000
RAM_START = 0x4000
PAGE_SIZE = 0x4000
PAGE_ADDRESSES = {4: 0x8000, 5: 0xC000, 8: 0x4000}
UNCOMPRESSED_PAGE = 0xFFFF

HEADER_SIZE = 86
EXTENSION_SIZE = 54
SP_OFFSET = 8
I_OFFSET = 10
INTERRUPT_MODE_OFFSET = 29
EXTENSION_SIZE_OFFSET = 30
HARDWARE_OFFSET = 34
LAST_7FFD_OFFSET = 35
FIRST_RAM_PAGE_NUMBER = 3
PC_OFFSET = 32
LOW_MEMORY_IS_ROM_OFFSET = 61

ROM_I_REGISTER = 0x3F
INTERRUPT_MODE_1 = 1
IS_ROM = b"\xff\xff"


def z80_snapshot(
    image: bytes,
    *,
    org: int,
    start: int,
    stack_top: int,
    machine: Machine = SPECTRUM_48K,
    banks: Mapping[int, bytes] | None = None,
) -> bytes:
    ram = _ram_with_image(image, org)
    if not machine.is_paged:
        pages = (_page(number, ram) for number in sorted(PAGE_ADDRESSES))
        return _header(start, stack_top) + b"".join(pages)
    contents = _ram_pages(ram, org + len(image), machine, banks or {})
    pages = (
        _page_block(number + FIRST_RAM_PAGE_NUMBER, contents[number])
        for number in sorted(contents)
    )
    return _paged_header(start, stack_top, machine) + b"".join(pages)


def _ram_pages(
    ram: bytes, image_end: int, machine: Machine, banks: Mapping[int, bytes]
) -> dict[int, bytes]:
    """What each RAM page of a paged machine holds: the two that are always
    in memory come from the image, the rest from the words placed in them."""
    if image_end > WINDOW:
        raise ValueError(
            f"the image ends at {image_end:#06x}; on the {machine.name} it has to "
            "stay below the paged window at 0xc000"
        )
    pages = {
        page: banks.get(page, b"").ljust(PAGE_SIZE, b"\0") for page in range(machine.pages)
    }
    pages[ALWAYS_AT_4000] = ram[:PAGE_SIZE]
    pages[ALWAYS_AT_8000] = ram[PAGE_SIZE : 2 * PAGE_SIZE]
    return pages


def _paged_header(start: int, stack_top: int, machine: Machine) -> bytes:
    ports = machine.port_values(PAGE_AT_START)
    extended = EXTENDED_PAGING_PORT in ports
    header = bytearray(_header(start, stack_top))
    header[HARDWARE_OFFSET] = machine.z80_hardware
    header[LAST_7FFD_OFFSET] = ports[PAGING_PORT]
    if extended:
        _put_word(header, EXTENSION_SIZE_OFFSET, EXTENSION_SIZE + 1)
        header.append(ports[EXTENDED_PAGING_PORT])
    return bytes(header)


def _ram_with_image(image: bytes, org: int) -> bytes:
    if org < RAM_START:
        raise ValueError(f"image at {org:#06x} starts below RAM")
    if org + len(image) > MEMORY_SIZE:
        raise ValueError(
            f"image of {len(image)} bytes at {org:#06x} does not fit in memory"
        )
    ram = bytearray(MEMORY_SIZE - RAM_START)
    ram[org - RAM_START : org - RAM_START + len(image)] = image
    return bytes(ram)


def _header(start: int, stack_top: int) -> bytes:
    header = bytearray(HEADER_SIZE)
    _put_word(header, SP_OFFSET, stack_top % MEMORY_SIZE)
    header[I_OFFSET] = ROM_I_REGISTER
    header[INTERRUPT_MODE_OFFSET] = INTERRUPT_MODE_1
    _put_word(header, EXTENSION_SIZE_OFFSET, EXTENSION_SIZE)
    _put_word(header, PC_OFFSET, start)
    header[LOW_MEMORY_IS_ROM_OFFSET : LOW_MEMORY_IS_ROM_OFFSET + 2] = IS_ROM
    return bytes(header)


def _put_word(buffer: bytearray, offset: int, value: int) -> None:
    buffer[offset : offset + 2] = value.to_bytes(2, "little")


def _page(number: int, ram: bytes) -> bytes:
    start = PAGE_ADDRESSES[number] - RAM_START
    return _page_block(number, ram[start : start + PAGE_SIZE])


def _page_block(number: int, content: bytes) -> bytes:
    return UNCOMPRESSED_PAGE.to_bytes(2, "little") + bytes([number]) + content


SNA_HEADER_SIZE = 27
SNA_I_OFFSET = 0
SNA_SP_OFFSET = 23
SNA_INTERRUPT_MODE_OFFSET = 25
RETURN_ADDRESS_SIZE = 2


def sna_snapshot(
    image: bytes,
    *,
    org: int,
    start: int,
    stack_top: int,
    machine: Machine = SPECTRUM_48K,
    banks: Mapping[int, bytes] | None = None,
) -> bytes:
    """A .sna file. The 48K form has no field for PC: the loader returns to
    the address on top of the stack, so `start` is put there. The 128K form
    stores PC after the first 48K, then the paging port and the other pages."""
    if machine.is_paged:
        return _sna_128k(image, org, start, stack_top, machine, banks or {})
    ram = bytearray(_ram_with_image(image, org))
    stack_pointer = (stack_top - RETURN_ADDRESS_SIZE) % MEMORY_SIZE
    if stack_pointer < RAM_START or org - RETURN_ADDRESS_SIZE < stack_pointer < org + len(image):
        raise ValueError(
            f"the return address at {stack_pointer:#06x} would lie outside RAM or inside the image"
        )
    _put_word(ram, stack_pointer - RAM_START, start)
    header = bytearray(SNA_HEADER_SIZE)
    header[SNA_I_OFFSET] = ROM_I_REGISTER
    _put_word(header, SNA_SP_OFFSET, stack_pointer)
    header[SNA_INTERRUPT_MODE_OFFSET] = INTERRUPT_MODE_1
    return bytes(header) + bytes(ram)


NOT_TR_DOS = 0


def _sna_128k(
    image: bytes,
    org: int,
    start: int,
    stack_top: int,
    machine: Machine,
    banks: Mapping[int, bytes],
) -> bytes:
    if machine is not SPECTRUM_128K:
        raise ValueError(f"a .sna file cannot describe the {machine.name}")
    pages = _ram_pages(_ram_with_image(image, org), org + len(image), machine, banks)
    first = (ALWAYS_AT_4000, ALWAYS_AT_8000, PAGE_AT_START)
    header = bytearray(SNA_HEADER_SIZE)
    header[SNA_I_OFFSET] = ROM_I_REGISTER
    _put_word(header, SNA_SP_OFFSET, stack_top % MEMORY_SIZE)
    header[SNA_INTERRUPT_MODE_OFFSET] = INTERRUPT_MODE_1
    paging = bytes([machine.port_values(PAGE_AT_START)[PAGING_PORT], NOT_TR_DOS])
    return b"".join(
        [
            bytes(header),
            *(pages[page] for page in first),
            start.to_bytes(2, "little"),
            paging,
            *(pages[page] for page in sorted(pages) if page not in first),
        ]
    )
