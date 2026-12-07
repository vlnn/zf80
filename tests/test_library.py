import re

import pytest

from zf80.compiler import compile_source
from zf80.harness import floating_bus, run_image
from zf80.levels import DEFAULT, FAST, LEVELS, SMALL
from zf80.lower import lower
from zf80.parser import LIBRARY, parse

ALL_LEVELS = [pytest.param(level, id=f"O{level.name}") for level in LEVELS.values()]
FILES = sorted(LIBRARY.glob("*.zf"))
AY_REGISTER, AY_DATA = 0xFFFD, 0xBFFD
CELLS = [(0, 0), (0, 31), (7, 5), (8, 0), (15, 31), (16, 0), (23, 31), (12, 16)]
ULA = 0xFE
SPEAKER = 0x10
TICKS_PER_SECOND = 3_500_000
MIDDLE_C = 261.63
# The beeper is timed for the code of -O2 and -O3; -Os makes a slower half wave.
FLAT_AT_MOST = {SMALL: 0.09, DEFAULT: 0.03, FAST: 0.03}
ENTER, SPACE, SHIFT = chr(13), " ", None
KEYBOARD = {
    "row-caps-zxcv": (0xFEFE, (SHIFT, "Z", "X", "C", "V")),
    "row-asdfg": (0xFDFE, tuple("ASDFG")),
    "row-qwert": (0xFBFE, tuple("QWERT")),
    "row-12345": (0xF7FE, tuple("12345")),
    "row-09876": (0xEFFE, tuple("09876")),
    "row-poiuy": (0xDFFE, tuple("POIUY")),
    "row-enter-lkjh": (0xBFFE, (ENTER, "L", "K", "J", "H")),
    "row-space-sym-mnb": (0x7FFE, (SPACE, SHIFT, "M", "N", "B")),
}
KEYS = [
    pytest.param(row, port, bit, char, id=f"{row}-bit{bit}")
    for row, (port, chars) in KEYBOARD.items()
    for bit, char in enumerate(chars)
]


def ran(source, level=DEFAULT, port_input=floating_bus):
    assembly = compile_source(source, level=level)
    return assembly, run_image(assembly.image, assembly.org, port_input=port_input)


def holding(*keys):
    """What the keyboard ports read with these (row port, bit) keys held;
    the three bits no key has are left floating high."""
    def read(port):
        if port & 0xFF != ULA:
            return 0xFF
        held = sum(1 << bit for row, bit in keys if not port >> 8 & ~(row >> 8) & 0xFF)
        return 0xFF & ~held

    return read


def left_by_main(source, level=DEFAULT, port_input=floating_bus):
    assembly, run = ran(source, level, port_input)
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


def made_public(file):
    """The names a library file lists after PUBLIC:."""
    lists = re.findall(r"^public:\s+(.*?)\s+;", file.read_text(), re.MULTILINE)
    return {name for names in lists for name in names.split()}


def test_library_has_the_files_the_examples_include():
    assert {file.name for file in FILES} >= {"screen.zf", "ay.zf", "io.zf", "sound.zf", "text.zf"}, (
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
    modules = {shipped.stem for shipped in FILES}
    offered = {name for shipped in FILES for name in made_public(shipped)}
    stray = [name for name in names if name.partition(".")[0] not in modules and name not in offered]
    assert not stray, (
        f"every name {file.name} brings should be in a module of the library or in a PUBLIC: list, "
        f"so it takes no other name from a program; {stray} are neither"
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


def ula_writes(source, level=DEFAULT):
    return [write for write in ran(source, level)[1].port_writes if write.port & 0xFF == ULA]


@pytest.mark.parametrize(("row", "port", "bit", "char"), KEYS)
def test_io_reads_one_bit_for_the_key_held_in_a_row(row, port, bit, char):
    source = f"include io.zf : main ( -- bits ) io.{row} io.keys ;"
    assert left_by_main(source, port_input=holding((port, bit))) == (1 << bit,), (
        f"io.{row} should read port #{port:04X}, a 1 in bit {bit} for its key held and 0 in the bits no key has"
    )


@pytest.mark.parametrize(("row", "port", "bit", "char"), KEYS)
def test_io_reads_nothing_in_a_row_while_a_key_of_another_is_held(row, port, bit, char):
    others = " ".join(f"io.{other} io.keys or" for other in KEYBOARD if other != row)
    source = f"include io.zf : main ( -- bits ) 0 {others} ;"
    assert left_by_main(source, port_input=holding((port, bit))) == (0,), (
        f"a key of {row} should show in no other row"
    )


@pytest.mark.parametrize(("row", "port", "bit", "char"), KEYS)
@pytest.mark.parametrize("level", ALL_LEVELS)
def test_io_names_the_key_that_is_pressed(row, port, bit, char, level):
    source = "include io.zf : main ( -- char ) io.pressed ;"
    expected = ord(char) if char else 0
    assert left_by_main(source, level, holding((port, bit))) == (expected,), (
        f"bit {bit} of {row} should be {char!r}, and a shift alone no key at all"
    )


def test_io_names_no_key_when_none_is_pressed():
    source = "include io.zf : main ( -- char ) io.pressed ;"
    assert left_by_main(source, port_input=holding()) == (0,), "no key held should read as 0"


@pytest.mark.parametrize(
    ("keys", "chars"),
    [
        (((0xFDFE, 0), (0xFBFE, 0)), "AQ"),
        (((0xFEFE, 0), (0xDFFE, 0)), "P"),
        (((0x7FFE, 1), (0x7FFE, 2)), "M"),
    ],
)
def test_io_names_one_of_the_keys_when_several_are_pressed(keys, chars):
    source = "include io.zf : main ( -- char ) io.pressed ;"
    (char,) = left_by_main(source, port_input=holding(*keys))
    assert chr(char) in chars, f"with several keys held one of {chars!r} should be named, shifts never"


@pytest.mark.parametrize("colour", range(8))
def test_io_sets_the_border(colour):
    source = f"include io.zf : main ( -- ) {colour} io.border ;"
    assert [write.value for write in ula_writes(source)] == [colour], (
        "the border colour should go to port #FE with the speaker bit as it was"
    )


@pytest.mark.parametrize("level", ALL_LEVELS)
def test_sound_flips_the_speaker_and_leaves_the_border(level):
    source = "include sound.zf : main ( -- ) 5 io.border sound.flip sound.flip 2 io.border sound.flip 1 io.border ;"
    assert [write.value for write in ula_writes(source, level)] == [5, 0x15, 5, 2, 0x12, 0x11], (
        "a flip should change bit 4 alone, and a new border colour should keep that bit"
    )


@pytest.mark.parametrize(("half_waves", "delay"), [(1, 0), (10, 0), (7, 30), (300, 2)])
def test_sound_tone_flips_the_speaker_once_for_each_half_wave(half_waves, delay):
    source = f"include sound.zf : main ( -- ) {half_waves} {delay} sound.tone ;"
    values = [write.value for write in ula_writes(source)]
    assert values == [SPEAKER * (k % 2 == 0) for k in range(half_waves)], (
        f"{half_waves} half waves should be that many flips, starting with the speaker out"
    )


@pytest.mark.parametrize("pitch", [-24, -12, -5, 0, 7, 12, 19, 24, 31, 36])
@pytest.mark.parametrize("level", ALL_LEVELS)
def test_sound_beep_plays_the_note_of_its_pitch_for_its_duration(pitch, level):
    tenths_of_ms = 1000
    source = f"include sound.zf : main ( -- ) {tenths_of_ms} {pitch} sound.beep ;"
    ticks = [write.tick for write in ula_writes(source, level)]
    half_wave = (ticks[-1] - ticks[0]) / (len(ticks) - 1) / TICKS_PER_SECOND
    heard, lasted = 1 / (2 * half_wave), half_wave * len(ticks)
    wanted = MIDDLE_C * 2 ** (pitch / 12)
    assert heard == pytest.approx(wanted, rel=FLAT_AT_MOST[level]), (
        f"pitch {pitch} should sound at {wanted:.0f} Hz within half a semitone, "
        f"or a semitone and a half at -Os, not {heard:.0f} Hz"
    )
    assert lasted == pytest.approx(tenths_of_ms / 10_000, rel=0.08), (
        f"a beep of {tenths_of_ms} tenths of a millisecond should last that long, not {lasted * 1000:.0f} ms"
    )
