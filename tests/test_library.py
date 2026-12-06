import pytest

from zf80.compiler import compile_source
from zf80.harness import run_image
from zf80.levels import DEFAULT, LEVELS
from zf80.lower import lower
from zf80.parser import LIBRARY, parse

ALL_LEVELS = [pytest.param(level, id=f"O{level.name}") for level in LEVELS.values()]
FILES = sorted(LIBRARY.glob("*.zf"))
AY_REGISTER, AY_DATA = 0xFFFD, 0xBFFD
CELLS = [(0, 0), (0, 31), (7, 5), (8, 0), (15, 31), (16, 0), (23, 31), (12, 16)]


def ran(source, level=DEFAULT):
    assembly = compile_source(source, level=level)
    return assembly, run_image(assembly.image, assembly.org)


def left_by_main(source, level=DEFAULT):
    assembly, run = ran(source, level)
    count = lower(parse(source)).functions["main"].result_count
    return tuple(run.word(assembly.symbols[f"slot:main.r{k}"]) for k in range(count))


def ay_registers_written(source, level=DEFAULT):
    """The (register, value) pairs a program sends to the AY, in order."""
    selected, pairs = None, []
    for write in ran(source, level)[1].port_writes:
        if write.port == AY_REGISTER:
            selected = write.value
        elif write.port == AY_DATA:
            pairs.append((selected, write.value))
    return pairs


def test_library_has_the_files_the_examples_include():
    assert {file.name for file in FILES} >= {"screen.zf", "ay.zf"}, (
        "the library should ship beside the compiler"
    )


@pytest.mark.parametrize("file", FILES, ids=lambda file: file.name)
@pytest.mark.parametrize("level", ALL_LEVELS)
def test_library_file_compiles_when_a_program_includes_it(file, level):
    assembly = compile_source(f"include {file.name} : main ( -- ) ;", level=level)
    assert assembly.image, f"{file.name} should be in the language the compiler accepts"


@pytest.mark.parametrize("file", FILES, ids=lambda file: file.name)
def test_library_file_takes_no_room_in_a_program_that_uses_none_of_it(file):
    alone = compile_source(": main ( -- ) ;")
    including = compile_source(f"include {file.name} : main ( -- ) ;")
    assert len(including.image) == len(alone.image), (
        f"including {file.name} should cost nothing until a word of it is used"
    )


@pytest.mark.parametrize("file", FILES, ids=lambda file: file.name)
def test_library_file_keeps_its_names_in_a_module_named_after_it(file):
    program = parse(file.read_text(), file)
    names = [named.name for named in (*program.definitions, *program.data, *program.vectors)]
    assert all(name.startswith(f"{file.stem}.") for name in names), (
        f"every name {file.name} defines should be {file.stem}.something, so it takes none from a program"
    )


@pytest.mark.parametrize(("row", "col"), CELLS)
def test_screen_finds_the_pixels_and_the_colour_of_a_cell(row, col):
    source = f"include screen.zf : main ( -- p c ) {row} {col} screen.pixels {row} {col} screen.colour ;"
    pixels = 0x4000 + ((row & 0x18) << 8) + ((row & 7) << 5) + col
    assert left_by_main(source) == (pixels, 0x5800 + row * 32 + col), (
        f"cell {row},{col} should have its top pixel row at #{pixels:04X} and its colour after #5800"
    )


def test_screen_finds_a_character_in_the_rom_font():
    source = "include screen.zf : main ( -- shape ) 'A' screen.letter ;"
    assert left_by_main(source) == (0x3D00 + (ord("A") - 32) * 8,), (
        "the shape of A should be where the 48K ROM keeps it"
    )


@pytest.mark.parametrize(("row", "col"), CELLS)
@pytest.mark.parametrize("level", ALL_LEVELS)
def test_screen_draws_the_eight_bytes_of_a_shape_into_a_cell(row, col, level):
    shape = (0x81, 0x42, 0x24, 0x18, 0x18, 0x24, 0x42, 0x81)
    numbers = " ".join(str(byte) for byte in shape)
    source = f"include screen.zf bytes: cross {numbers} ; : main ( -- ) cross {row} {col} screen.draw ;"
    memory = ran(source, level)[1].memory
    top = 0x4000 + ((row & 0x18) << 8) + ((row & 7) << 5) + col
    assert tuple(memory[top + 256 * line] for line in range(8)) == shape, (
        f"the shape should fill the eight pixel rows of cell {row},{col}, top to bottom"
    )


@pytest.mark.parametrize(
    ("body", "written", "why"),
    [
        ("$123 ay.voice-a ay.tone!", [(0, 0x23), (1, 0x01)], "a tone is its low byte, then its high byte"),
        ("$456 ay.voice-b ay.tone!", [(2, 0x56), (3, 0x04)], "voice B has registers 2 and 3"),
        ("$789 ay.voice-c ay.tone!", [(4, 0x89), (5, 0x07)], "voice C has registers 4 and 5"),
        ("ay.loudest ay.voice-b ay.volume!", [(9, 15)], "a volume goes to register 8 and up"),
        ("ay.silent ay.voice-c ay.volume!", [(10, 0)], "silence is volume 0"),
        ("ay.tones-only ay.mixer!", [(7, 0x38)], "the mixer is register 7"),
        ("5 13 ay.set", [(13, 5)], "SET names the register, then gives the value"),
    ],
)
@pytest.mark.parametrize("level", ALL_LEVELS)
def test_ay_sends_register_and_value_to_the_chip(body, written, why, level):
    source = f"include ay.zf : main ( -- ) {body} ;"
    assert ay_registers_written(source, level) == written, why
