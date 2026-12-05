import re

import pytest
import z80 as emulator

from zf80.compiler import compile_source
from zf80.snapshot import z80_snapshot

HEADER_SIZE = 86
PAGE_SIZE = 0x4000
PAGE_HEADER_SIZE = 3
UNCOMPRESSED = 0xFFFF
PAGE_ADDRESSES = {8: 0x4000, 4: 0x8000, 5: 0xC000}
RAM_START = 0x4000


def word(data, offset):
    return int.from_bytes(data[offset : offset + 2], "little")


def pages_of(snapshot):
    pages = {}
    offset = HEADER_SIZE
    while offset < len(snapshot):
        length, number = word(snapshot, offset), snapshot[offset + 2]
        assert length == UNCOMPRESSED, "pages should be stored uncompressed"
        start = offset + PAGE_HEADER_SIZE
        pages[number] = snapshot[start : start + PAGE_SIZE]
        offset = start + PAGE_SIZE
    return pages


def ram_of(snapshot):
    ram = bytearray(0x10000 - RAM_START)
    for number, data in pages_of(snapshot).items():
        start = PAGE_ADDRESSES[number] - RAM_START
        ram[start : start + PAGE_SIZE] = data
    return bytes(ram)


def run_until_halt(snapshot, tick_budget=10_000_000):
    machine = emulator.Z80Machine()
    machine.set_memory_block(RAM_START, ram_of(snapshot))
    machine.pc = word(snapshot, 32)
    machine.sp = word(snapshot, 8)
    machine.iff1 = snapshot[27]
    machine.ticks_to_stop = tick_budget
    while not machine.halted and machine.ticks_to_stop:
        machine.run()
    return machine


@pytest.fixture
def snapshot():
    return z80_snapshot(b"\x76", org=0x8000, start=0x8000, stack_top=0xFF00)


def test_snapshot_has_a_version_3_header_and_three_48k_pages(snapshot):
    expected_size = HEADER_SIZE + 3 * (PAGE_HEADER_SIZE + PAGE_SIZE)

    assert (len(snapshot), word(snapshot, 6), word(snapshot, 30)) == (
        expected_size,
        0,
        54,
    ), "a version 3 snapshot has PC zeroed at offset 6 and a 54-byte extension"


@pytest.mark.parametrize(
    ("offset", "size", "expected", "meaning"),
    [
        pytest.param(8, 2, 0xFF00, "stack pointer", id="sp"),
        pytest.param(32, 2, 0x8000, "program counter", id="pc"),
        pytest.param(34, 1, 0, "48K hardware mode", id="hardware-mode"),
        pytest.param(27, 1, 0, "interrupts disabled (IFF1)", id="iff1"),
        pytest.param(28, 1, 0, "interrupts disabled (IFF2)", id="iff2"),
        pytest.param(29, 1, 1, "interrupt mode 1", id="interrupt-mode"),
        pytest.param(12, 1, 0, "no version 1 compression flag", id="flags"),
    ],
)
def test_snapshot_header_fields(snapshot, offset, size, expected, meaning):
    value = int.from_bytes(snapshot[offset : offset + size], "little")

    assert value == expected, f"header offset {offset} should hold the {meaning}"


def test_snapshot_stores_exactly_the_48k_ram_pages(snapshot):
    assert set(pages_of(snapshot)) == set(PAGE_ADDRESSES), (
        "a 48K snapshot should hold pages 8, 4 and 5 and nothing else"
    )


@pytest.mark.parametrize(
    "org",
    [
        pytest.param(0x4000, id="start-of-ram"),
        pytest.param(0x8000, id="default-org"),
        pytest.param(0xBFFE, id="across-a-page-boundary"),
        pytest.param(0xFFFC, id="end-of-memory"),
    ],
)
def test_snapshot_places_the_image_at_org_in_blank_ram(org):
    image = b"\x11\x22\x33\x44"

    ram = ram_of(z80_snapshot(image, org=org, start=org, stack_top=0))
    offset = org - RAM_START

    assert (
        ram[offset : offset + 4],
        sum(ram[:offset]) + sum(ram[offset + 4 :]),
    ) == (image, 0), "the image should sit at org with every other RAM byte zero"


@pytest.mark.parametrize(
    ("image", "org", "message"),
    [
        pytest.param(b"\x00", 0x3FFF, "below RAM", id="in-rom"),
        pytest.param(b"\x00\x00", 0xFFFF, "does not fit", id="past-end-of-memory"),
    ],
)
def test_snapshot_rejects_images_outside_ram(image, org, message):
    with pytest.raises(ValueError, match=re.escape(message)):
        z80_snapshot(image, org=org, start=org, stack_top=0)


@pytest.mark.parametrize(
    ("source", "expected_hl"),
    [
        pytest.param(": main 42 ;", 42, id="literal"),
        pytest.param(": main 0 200 times i 1+ + next ;", 0x4E84, id="running-total"),
    ],
)
def test_snapshot_of_a_compiled_program_runs_to_halt(source, expected_hl):
    assembly = compile_source(source)
    snapshot = z80_snapshot(
        assembly.image,
        org=assembly.org,
        start=assembly.symbols["start"],
        stack_top=0,
    )

    machine = run_until_halt(snapshot)

    assert (machine.halted, machine.hl) == (True, expected_hl), (
        "a machine restored from the snapshot should run main and halt "
        "with its result in HL"
    )
