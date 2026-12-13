"""The examples as they are published: .sna files written by the command
line, started the way a loader starts a snapshot."""

import os
from pathlib import Path

import pytest

from zf80.cli import main as zf80
from zf80.harness import Run, run_for
from zf80.machines import SPECTRUM_128K

EXAMPLES = Path(__file__).parent.parent / "examples"
PLAYED_IN_FULL = pytest.mark.skipif(
    not os.environ.get("ZF80_EXAMPLES"),
    reason="set ZF80_EXAMPLES=1 to build the Tetris and the cube, which take minutes",
)

HEADER = 27
SP_OFFSET = 23
RAM_START = 0x4000
ROM_FONT = 0x3C00
PAGE = 0x4000
SNA_48K = HEADER + 3 * PAGE
SNA_128K = SNA_48K + 4 + 5 * PAGE
PAGES_AFTER_THE_FIRST_48K = (1, 3, 4, 6, 7)
FRAME = 69_888
PIXELS = slice(0x4000, 0x5800)
COLOURS = slice(0x5800, 0x5B00)
PAGING_PORT = 0x7FFD
NORMAL_SCREEN, SHADOW_SCREEN = 0x17, 0x1F
MAGENTA_WALL = 0x43
CYAN_LABEL = 0x45
SCORE_LABEL_ROW, SCORE_LABEL_COL = 8, 24
WHITE_ON_BLACK = 0x07
LEAST_OF_THE_CUBE = 100


def word(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 2], "little")


def cell_top(row: int, col: int) -> int:
    return 0x4000 + ((row & 0x18) << 8) + ((row & 7) << 5) + col


def published(tmp_path: Path, name: str, *options: str) -> bytes:
    snapshot = tmp_path / f"{name}.sna"
    status = zf80([str(EXAMPLES / name / f"{name}.zf"), *options, "-o", str(snapshot)])
    assert status == 0, f"zf80 should build {name} as the workflow does"
    return snapshot.read_bytes()


def stand_in_font() -> bytes:
    """What the ROM has at #3C00, near enough: nothing for a space and the
    characters below it, something for every other character."""
    return bytes(8 * 33) + bytes(byte % 256 | 1 for byte in range(8 * 95))


def loaded_on_a_48k(snapshot: bytes, frames: int) -> Run:
    """RAM in place under a font where the ROM's is, SP from the header, and
    a return to the address on the stack."""
    ram = snapshot[HEADER:]
    stack = word(snapshot, SP_OFFSET)
    start = word(ram, stack - RAM_START)
    return run_for(
        stand_in_font() + ram, ROM_FONT, frames * FRAME, entry=start, stack_top=stack + 2
    )


def loaded_on_a_128k(snapshot: bytes, frames: int) -> Run:
    """Pages 5, 2 and 0 in place, PC and the rest of the pages from after them."""
    extra = snapshot[SNA_48K:]
    rest = extra[4:]
    pages = {
        page: rest[k * PAGE : (k + 1) * PAGE] for k, page in enumerate(PAGES_AFTER_THE_FIRST_48K)
    }
    pages[0] = snapshot[HEADER + 2 * PAGE : SNA_48K]
    return run_for(
        snapshot[HEADER : HEADER + 2 * PAGE],
        RAM_START,
        frames * FRAME,
        entry=word(extra, 0),
        stack_top=word(snapshot, SP_OFFSET),
        machine=SPECTRUM_128K,
        banks=pages,
    )


def test_mined_out_is_published_as_a_48k_sna_that_shows_its_title(tmp_path):
    snapshot = published(tmp_path, "mined-out")
    assert len(snapshot) == SNA_48K, "a 48K .sna is 27 bytes of registers and 49152 of RAM"

    memory = loaded_on_a_48k(snapshot, frames=150).memory
    drawn = sum(1 for byte in memory[PIXELS] if byte)
    assert drawn > 200, (
        "three seconds after loading, the title of Mined Out should be on the screen; "
        f"only {drawn} bytes of pixels are set"
    )


def test_plasma_is_published_as_a_128k_sna_that_flips_its_screens(tmp_path):
    snapshot = published(tmp_path, "plasma-128k", "--machine", "128k")
    assert len(snapshot) == SNA_128K, (
        "a 128K .sna is the 48K form, then PC, the paging port, a zero and five more pages"
    )

    run = loaded_on_a_128k(snapshot, frames=25)
    shown = {write.value for write in run.port_writes if write.port == PAGING_PORT}
    assert shown == {NORMAL_SCREEN, SHADOW_SCREEN}, (
        "half a second after loading, the plasma should have shown both of the 128's screens"
    )
    assert any(run.memory[COLOURS]), "and have coloured the screen at #5800"


@PLAYED_IN_FULL
def test_tetris_is_published_as_a_48k_sna_that_draws_its_field(tmp_path):
    snapshot = published(tmp_path, "tetris")
    assert len(snapshot) == SNA_48K, "a 48K .sna is 27 bytes of registers and 49152 of RAM"

    memory = loaded_on_a_48k(snapshot, frames=50).memory
    walls = sum(1 for byte in memory[COLOURS] if byte == MAGENTA_WALL)
    assert walls >= 40, (
        "a second after loading, the Tetris should have drawn the walls of its field in "
        f"magenta; {walls} cells have that colour"
    )
    label = [cell_top(SCORE_LABEL_ROW, SCORE_LABEL_COL + letter) for letter in range(len("SCORE"))]
    assert all(memory[top] for top in label) and not memory[label[-1] + 1], (
        "the word SCORE should be printed beside the field, five letters and no more"
    )
    assert memory[0x5800 + SCORE_LABEL_ROW * 32 + SCORE_LABEL_COL] == CYAN_LABEL, (
        "and it should be in the cyan of the labels"
    )


@PLAYED_IN_FULL
def test_retrocube_is_published_as_a_48k_sna_that_draws_its_cube(tmp_path):
    snapshot = published(tmp_path, "retrocube")
    assert len(snapshot) == SNA_48K, "a 48K .sna is 27 bytes of registers and 49152 of RAM"

    memory = loaded_on_a_48k(snapshot, frames=100).memory
    assert set(memory[COLOURS]) == {WHITE_ON_BLACK}, (
        "two seconds after loading, every cell should be white on black, as the cube is drawn"
    )
    drawn = sum(1 for row in range(24) for col in range(32) if memory[cell_top(row, col) + 256])
    assert drawn >= LEAST_OF_THE_CUBE, (
        "and the cube should be on the screen: seen face on it covers 144 cells, and "
        f"turned any other way more; {drawn} cells have a character in them"
    )
