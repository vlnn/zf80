import re

import pytest

from zf80.compiler import compile_source
from zf80.harness import run_image
from zf80.machines import SCORPION, SPECTRUM_128K
from zf80.snapshot import sna_snapshot, z80_snapshot

PAGE_SIZE = 0x4000
PAGE_HEADER_SIZE = 3
SOURCE = ": far ( a b -- c ) + ; bank 1 : deep ( n -- n ) 1+ ; bank 6 : main 3 4 far deep ;"
STACK_TOP = 0xC000
SNA_HEADER_SIZE = 27
SNA_48K_SIZE = SNA_HEADER_SIZE + 3 * PAGE_SIZE


def word(data, offset):
    return int.from_bytes(data[offset : offset + 2], "little")


def built(machine):
    assembly = compile_source(SOURCE, machine=machine)
    snapshot = z80_snapshot(
        assembly.image,
        org=assembly.org,
        start=assembly.symbols["start"],
        stack_top=STACK_TOP,
        machine=machine,
        banks=assembly.banks,
    )
    return assembly, snapshot


def z80_pages(snapshot):
    pages = {}
    offset = 32 + word(snapshot, 30)
    while offset < len(snapshot):
        number = snapshot[offset + 2]
        start = offset + PAGE_HEADER_SIZE
        pages[number - 3] = snapshot[start : start + PAGE_SIZE]
        offset = start + PAGE_SIZE
    return pages


def padded(content):
    return content + bytes(PAGE_SIZE - len(content))


@pytest.mark.parametrize(
    ("machine", "hardware", "extension", "pages"),
    [
        pytest.param(SPECTRUM_128K, 4, 54, 8, id="128k"),
        pytest.param(SCORPION, 10, 55, 16, id="scorpion"),
    ],
)
def test_z80_snapshot_names_the_machine_and_holds_all_its_pages(machine, hardware, extension, pages):
    _, snapshot = built(machine)

    assert (snapshot[34], word(snapshot, 30), sorted(z80_pages(snapshot))) == (
        hardware,
        extension,
        list(range(pages)),
    ), "a .z80 file for a paged machine should say which machine and store every RAM page"


@pytest.mark.parametrize("machine", [SPECTRUM_128K, SCORPION], ids=lambda m: m.name)
def test_z80_snapshot_starts_with_page_0_in_the_window_and_the_48k_rom(machine):
    _, snapshot = built(machine)

    assert snapshot[35] == 0x10, (
        "the last value sent to #7FFD should select page 0 and the 48K ROM"
    )


def test_z80_snapshot_for_the_scorpion_records_its_second_paging_port():
    _, snapshot = built(SCORPION)

    assert (len(snapshot) - 16 * (PAGE_SIZE + PAGE_HEADER_SIZE), snapshot[86]) == (87, 0), (
        "the Scorpion's header should be one byte longer and hold the last "
        "value sent to #1FFD"
    )


@pytest.mark.parametrize("machine", [SPECTRUM_128K, SCORPION], ids=lambda m: m.name)
def test_z80_snapshot_puts_the_image_in_page_2_and_banked_words_in_their_pages(machine):
    assembly, snapshot = built(machine)
    pages = z80_pages(snapshot)
    at = assembly.org - 0x8000

    assert (
        pages[2][at : at + len(assembly.image)],
        pages[1],
        pages[6],
        pages[0],
    ) == (assembly.image, padded(assembly.banks[1]), padded(assembly.banks[6]), bytes(PAGE_SIZE)), (
        "memory at #8000 is page 2; each banked word's code should be in the "
        "page it was placed in, and page 0 should be empty"
    )


def sna_built():
    assembly = compile_source(SOURCE, machine=SPECTRUM_128K)
    snapshot = sna_snapshot(
        assembly.image,
        org=assembly.org,
        start=assembly.symbols["start"],
        stack_top=STACK_TOP,
        machine=SPECTRUM_128K,
        banks=assembly.banks,
    )
    return assembly, snapshot


def test_sna_for_the_128k_holds_48k_then_pc_paging_and_the_other_pages():
    assembly, snapshot = sna_built()
    extra = snapshot[SNA_48K_SIZE:]

    assert (len(snapshot), word(extra, 0), extra[2], extra[3]) == (
        SNA_48K_SIZE + 4 + 5 * PAGE_SIZE,
        assembly.symbols["start"],
        0x10,
        0,
    ), (
        "a 128K .sna file should follow its 48K part with PC, the value at "
        "#7FFD, a zero for TR-DOS, and the five pages not yet stored"
    )


def test_sna_for_the_128k_stores_pages_5_2_and_0_then_the_rest_in_order():
    assembly, snapshot = sna_built()
    first = [
        snapshot[SNA_HEADER_SIZE + k * PAGE_SIZE : SNA_HEADER_SIZE + (k + 1) * PAGE_SIZE]
        for k in range(3)
    ]
    rest = [
        snapshot[SNA_48K_SIZE + 4 + k * PAGE_SIZE : SNA_48K_SIZE + 4 + (k + 1) * PAGE_SIZE]
        for k in range(5)
    ]
    at = assembly.org - 0x8000

    assert (
        first[1][at : at + len(assembly.image)],
        first[2],
        rest[0],
        rest[3],
        [sum(page) for page in (rest[1], rest[2], rest[4])],
    ) == (
        assembly.image,
        bytes(PAGE_SIZE),
        padded(assembly.banks[1]),
        padded(assembly.banks[6]),
        [0, 0, 0],
    ), "the 48K part is pages 5, 2 and 0; pages 1, 3, 4, 6 and 7 follow"


def test_sna_for_the_128k_keeps_sp_as_given_since_pc_has_its_own_field():
    _, snapshot = sna_built()

    assert word(snapshot, 23) == STACK_TOP, (
        "the 128K .sna format stores PC itself, so nothing is pushed on the stack"
    )


def test_sna_cannot_describe_the_scorpion():
    assembly = compile_source(SOURCE, machine=SCORPION)

    with pytest.raises(ValueError, match=re.escape("a .sna file cannot describe the scorpion")):
        sna_snapshot(
            assembly.image,
            org=assembly.org,
            start=assembly.symbols["start"],
            stack_top=STACK_TOP,
            machine=SCORPION,
            banks=assembly.banks,
        )


@pytest.mark.parametrize("writer", [z80_snapshot, sna_snapshot], ids=["z80", "sna"])
def test_snapshot_for_a_paged_machine_needs_the_image_below_the_window(writer):
    with pytest.raises(ValueError, match="below the paged window"):
        writer(bytes(16), org=0xBFF8, start=0xBFF8, stack_top=STACK_TOP, machine=SPECTRUM_128K)


@pytest.mark.parametrize("machine", [SPECTRUM_128K, SCORPION], ids=lambda m: m.name)
def test_program_loaded_back_from_its_z80_snapshot_runs_to_the_same_result(machine):
    assembly, snapshot = built(machine)
    pages = z80_pages(snapshot)
    at = assembly.org - 0x8000
    image = pages[2][at : at + len(assembly.image)]
    banks = {page: content for page, content in pages.items() if page not in (5, 2)}

    outcome = run_image(image, assembly.org, machine=machine, banks=banks)

    assert (outcome.word(assembly.symbols["slot:main.r0"]), outcome.page) == (8, 0), (
        "the pages stored in the snapshot should be enough to run the program: "
        "3 4 far deep is 8, and page 0 is back in the window at the end"
    )
