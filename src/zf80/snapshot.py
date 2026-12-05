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
PC_OFFSET = 32
LOW_MEMORY_IS_ROM_OFFSET = 61

ROM_I_REGISTER = 0x3F
INTERRUPT_MODE_1 = 1
IS_ROM = b"\xff\xff"


def z80_snapshot(image: bytes, *, org: int, start: int, stack_top: int) -> bytes:
    ram = _ram_with_image(image, org)
    pages = (_page(number, ram) for number in sorted(PAGE_ADDRESSES))
    return _header(start, stack_top) + b"".join(pages)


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
    header = UNCOMPRESSED_PAGE.to_bytes(2, "little") + bytes([number])
    return header + ram[start : start + PAGE_SIZE]
