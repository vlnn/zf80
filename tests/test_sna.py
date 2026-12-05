import re

import pytest
import z80 as emulator

from zf80.compiler import compile_source
from zf80.snapshot import sna_snapshot

HEADER_SIZE = 27
RAM_START = 0x4000
RAM_SIZE = 0xC000
SP_OFFSET = 23


def word(data, offset):
    return int.from_bytes(data[offset : offset + 2], "little")


def ram_at(snapshot, address, size=1):
    offset = HEADER_SIZE + address - RAM_START
    return snapshot[offset : offset + size]


def run_until_halt(snapshot, tick_budget=10_000_000):
    """Restores the machine as a .sna loader does: RAM, SP, then RETN."""
    machine = emulator.Z80Machine()
    machine.set_memory_block(RAM_START, snapshot[HEADER_SIZE:])
    sp = word(snapshot, SP_OFFSET)
    machine.pc = word(ram_at(snapshot, sp, 2), 0)
    machine.sp = (sp + 2) & 0xFFFF
    machine.ticks_to_stop = tick_budget
    while not machine.halted and machine.ticks_to_stop:
        machine.run()
    return machine


@pytest.fixture
def snapshot():
    return sna_snapshot(b"\x76", org=0x8000, start=0x8000, stack_top=0xFF00)


def test_sna_is_a_header_and_48k_of_ram(snapshot):
    assert len(snapshot) == HEADER_SIZE + RAM_SIZE, (
        "a 48K .sna file should be 27 bytes of registers and 49152 of RAM"
    )


@pytest.mark.parametrize(
    ("offset", "size", "expected", "meaning"),
    [
        pytest.param(0, 1, 0x3F, "I as the ROM leaves it", id="i"),
        pytest.param(19, 1, 0, "interrupts disabled", id="iff2"),
        pytest.param(SP_OFFSET, 2, 0xFEFE, "SP two below the stack top", id="sp"),
        pytest.param(25, 1, 1, "interrupt mode 1", id="interrupt-mode"),
    ],
)
def test_sna_header_fields(snapshot, offset, size, expected, meaning):
    assert int.from_bytes(snapshot[offset : offset + size], "little") == expected, (
        f"header offset {offset} should hold {meaning}"
    )


def test_sna_keeps_the_start_address_on_the_stack(snapshot):
    assert word(ram_at(snapshot, 0xFEFE, 2), 0) == 0x8000, (
        "a .sna file has no PC field; the loader returns to the address on the stack"
    )


@pytest.mark.parametrize("org", [0x4000, 0x8000, 0xFE00])
def test_sna_places_the_image_at_org_in_blank_ram(org):
    snapshot = sna_snapshot(b"\x01\x02\x03", org=org, start=org, stack_top=0x6000)
    ram = bytearray(snapshot[HEADER_SIZE:])
    ram[0x5FFE - RAM_START : 0x6000 - RAM_START] = bytes(2)

    assert (ram_at(snapshot, org, 3), sum(ram)) == (b"\x01\x02\x03", 6), (
        "the image should sit at org and the rest of RAM, the return address "
        "aside, should be zero"
    )


@pytest.mark.parametrize(
    ("image", "org", "stack_top", "message"),
    [
        pytest.param(b"\x00", 0x3FFF, 0, "starts below RAM", id="below-ram"),
        pytest.param(bytes(2), 0xFFFF, 0x9000, "does not fit in memory", id="past-the-top"),
        pytest.param(bytes(16), 0x8000, 0x8008, "return address", id="stack-inside-the-image"),
    ],
)
def test_sna_rejects_what_cannot_be_restored(image, org, stack_top, message):
    with pytest.raises(ValueError, match=re.escape(message)):
        sna_snapshot(image, org=org, start=org, stack_top=stack_top)


@pytest.mark.parametrize(
    ("source", "expected_hl"),
    [
        pytest.param(": main 42 ;", 42, id="literal"),
        pytest.param(": main 0 200 times i 1+ + next ;", 0x4E84, id="running-total"),
    ],
)
def test_sna_of_a_compiled_program_runs_to_halt(source, expected_hl):
    assembly = compile_source(source)
    snapshot = sna_snapshot(
        assembly.image, org=assembly.org, start=assembly.symbols["start"], stack_top=0
    )

    machine = run_until_halt(snapshot)

    assert (machine.halted, machine.hl) == (True, expected_hl), (
        "a machine restored from the .sna file should run main and halt with "
        "its result in HL"
    )
