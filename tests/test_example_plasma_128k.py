import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import pytest

from zf80.cli import main as zf80
from zf80.compiler import compile_source
from zf80.harness import PortWrite, Run, run_for
from zf80.instructions import Assembly
from zf80.machines import SPECTRUM_128K

SOURCE = Path(__file__).parent.parent / "examples" / "plasma-128k" / "plasma-128k.zf"
MUSIC = SOURCE.with_name("music.zf")

FRAME = SPECTRUM_128K.frame_ticks

PAGING_PORT = 0x7FFD
NORMAL_VISIBLE = 0x17
SHADOW_VISIBLE = 0x1F
SCREEN_BIT = 0x08
PAGE_BITS = 0x07
SHADOW_PAGE = 7

COLUMNS = 32
ROWS = 24
BITMAP_SIZE = 0x1800
ATTRIBUTES_SIZE = COLUMNS * ROWS
NORMAL_SCREEN = 0x4000

WAVE = [0, 1, 2, 3, 4, 5, 6, 7, 7, 6, 5, 4, 3, 2, 1, 0] * 2
BRIGHT = 0x40

KEYS = {
    "q": (0xFBFE, 0x01),
    "w": (0xFBFE, 0x02),
    "a": (0xFDFE, 0x01),
    "o": (0xDFFE, 0x02),
    "p": (0xDFFE, 0x01),
}
NOTHING_HELD = 0xFF

AY_REGISTER_PORT = 0xFFFD
AY_DATA_PORT = 0xBFFD
MIXER = 7
VOLUME = 8
VOLUME_A, VOLUME_B, VOLUME_C = 8, 9, 10
TONES_ONLY = 0x38
FULL_VOLUME = 0x0F
MUTE = 0
REST = None
VOICE_A, VOICE_B = 0, 1

SONG_LENGTH = 312
FRAMES_PER_STEP = 8
STEP = FRAMES_PER_STEP * FRAME
STEPS_HEARD = SONG_LENGTH + 3
LATEST_A_STEP_MAY_SOUND = FRAME // 4

Z80_HARDWARE_OFFSET = 34
Z80_HARDWARE_128K = 4
Z80_LAST_7FFD_OFFSET = 35

FLIPS_WATCHED = 40
TICKS_WATCHED = 16_000_000
ZT_TICKS_PER_FLIP = 5_490_500

Script = tuple[str, ...]


def plasma_attr(col: int, row: int, phase_x: int, phase_y: int) -> int:
    paper = WAVE[(row + phase_y) % 32] ^ WAVE[(col + phase_x) % 32]
    return paper << 3 | BRIGHT


def plasma_frame(phase_x: int, phase_y: int) -> bytes:
    return bytes(
        plasma_attr(col, row, phase_x, phase_y) for row in range(ROWS) for col in range(COLUMNS)
    )


def row_answer(port: int, held: str) -> int:
    bits = sum(bit for row, bit in map(KEYS.get, held) if row == port)
    return NOTHING_HELD ^ bits


def keyboard(script: Sequence[str]) -> Callable[[int], int]:
    """Holds the keys of each entry for one scan of the rows, then none.
    A scan is over when a row it has read is read again."""
    coming = iter(script)
    read: set[int] = set()
    held = [next(coming, "")]

    def answer(port: int) -> int:
        if port in read:
            read.clear()
            held[0] = next(coming, "")
        read.add(port)
        return row_answer(port, held[0])

    return answer


@cache
def assembly() -> Assembly:
    return compile_source(SOURCE.read_text(), machine=SPECTRUM_128K, path=SOURCE)


def run(ticks: int, script: Script = ()) -> Run:
    built = assembly()
    return run_for(
        built.image,
        built.org,
        ticks,
        port_input=keyboard(script),
        machine=SPECTRUM_128K,
        banks=built.banks,
    )


@cache
def paging_writes(script: Script = ()) -> tuple[PortWrite, ...]:
    writes = run(TICKS_WATCHED, script).port_writes
    return tuple(write for write in writes if write.port == PAGING_PORT)


def flips(script: Script = ()) -> tuple[PortWrite, ...]:
    return paging_writes(script)[1:]


def just_after_flip(number: int, script: Script = ()) -> Run:
    return run(flips(script)[number - 1].tick + 1, script)


def shadow_page(state: Run) -> bytes:
    return state.pages[SHADOW_PAGE]


def normal_page(state: Run) -> bytes:
    return state.memory[NORMAL_SCREEN : NORMAL_SCREEN + BITMAP_SIZE + ATTRIBUTES_SIZE]


def displayed_page(state: Run) -> bytes:
    shows_shadow = paging_value(state) & SCREEN_BIT
    return shadow_page(state) if shows_shadow else normal_page(state)


def paging_value(state: Run) -> int:
    return [write.value for write in state.port_writes if write.port == PAGING_PORT][-1]


def attributes(page: bytes) -> bytes:
    return page[BITMAP_SIZE : BITMAP_SIZE + ATTRIBUTES_SIZE]


def bitmap(page: bytes) -> bytes:
    return page[:BITMAP_SIZE]


def shown_after(script: Script) -> bytes:
    """What is on screen once every entry of the script has steered a step."""
    return attributes(displayed_page(just_after_flip(len(script) + 1, script)))


@dataclass(frozen=True)
class AyWrite:
    tick: int
    register: int
    value: int


@cache
def ay_writes() -> tuple[AyWrite, ...]:
    selected, writes = 0, []
    for write in run(STEPS_HEARD * STEP + FRAME).port_writes:
        if write.port == AY_REGISTER_PORT:
            selected = write.value
        elif write.port == AY_DATA_PORT:
            writes.append(AyWrite(write.tick, selected, write.value))
    return tuple(writes)


def ay_registers_at(tick: int) -> list[int]:
    registers = [0] * 16
    for write in ay_writes():
        if write.tick <= tick:
            registers[write.register] = write.value
    return registers


def interrupt_of(step: int) -> int:
    return (step * FRAMES_PER_STEP + 1) * FRAME


def voice(registers: list[int], number: int) -> int | None:
    period = registers[2 * number] | registers[2 * number + 1] << 8
    return period if registers[VOLUME + number] else REST


def sounding(step: int) -> tuple[int | None, int | None]:
    registers = ay_registers_at(interrupt_of(step) + STEP // 2)
    return voice(registers, VOICE_A), voice(registers, VOICE_B)


def song_table() -> list[tuple[int | None, int | None]]:
    block = re.search(r"^cells: song\n((?:[ \t]+\S.*\n)+)", MUSIC.read_text(), re.MULTILINE)
    periods = [int(cell) or REST for cell in re.findall(r"\d+", block.group(1))]
    return list(zip(periods[::2], periods[1::2]))


def test_program_starts_with_page_7_in_the_window_and_the_normal_screen_shown():
    assert paging_writes()[0].value == NORMAL_VISIBLE, (
        "the first write to #7FFD should bring page 7 to #C000 and leave "
        "the normal screen visible"
    )


def test_program_keeps_flipping():
    assert len(flips()) >= FLIPS_WATCHED, (
        f"the plasma should flip at least {FLIPS_WATCHED} times in "
        f"{TICKS_WATCHED} T-states"
    )


def test_flips_alternate_between_shadow_and_normal_screen():
    values = [write.value for write in flips()[:FLIPS_WATCHED]]
    expected = [SHADOW_VISIBLE, NORMAL_VISIBLE] * (FLIPS_WATCHED // 2)

    assert values == expected, (
        "every flip should toggle bit 3 of #7FFD and nothing else, starting "
        "with the shadow screen"
    )


def test_page_7_stays_in_the_window_through_every_write():
    pages = {write.value & PAGE_BITS for write in paging_writes()}

    assert pages == {SHADOW_PAGE}, (
        "every write to #7FFD should keep page 7 at #C000 so both attribute "
        "areas stay writable"
    )


@pytest.mark.parametrize("flip", [1, 2, 3, 4, 5, 16, 17, 32, 33, FLIPS_WATCHED])
def test_untouched_plasma_drifts_as_the_original_does(flip):
    shown = attributes(displayed_page(just_after_flip(flip)))

    assert shown == plasma_frame(flip - 1, flip - 1), (
        f"with no key held, flip {flip} should show wave[row+phase] xor "
        f"wave[col+phase] as bright paper for phase {flip - 1}"
    )


@pytest.mark.parametrize(
    "flip, hidden_page",
    [(1, normal_page), (2, shadow_page), (3, normal_page)],
)
def test_flip_leaves_the_frame_before_it_in_the_hidden_buffer(flip, hidden_page):
    hidden = attributes(hidden_page(just_after_flip(flip)))
    before = plasma_frame(flip - 2, flip - 2) if flip > 1 else bytes(ATTRIBUTES_SIZE)

    assert hidden == before, (
        f"flip {flip} should hide the buffer drawn one phase earlier, which "
        "is redrawn only after the flip"
    )


@pytest.mark.parametrize("page", [normal_page, shadow_page])
def test_pixels_stay_clear_so_cells_are_solid_paper(page):
    pixels = bitmap(page(just_after_flip(FLIPS_WATCHED)))

    assert not any(pixels), f"{page.__name__} should keep every pixel at 0"


def test_frame_is_drawn_faster_than_the_threaded_original():
    first, second = flips()[:2]

    assert second.tick - first.tick < ZT_TICKS_PER_FLIP, (
        "a frame should take fewer T-states than the "
        f"{ZT_TICKS_PER_FLIP} zt's build takes from flip to flip"
    )


@pytest.mark.parametrize(
    "held, step_x, step_y, moves",
    [
        ("q", 0, 1, "up"),
        ("a", 0, -1, "down"),
        ("o", 1, 0, "left"),
        ("p", -1, 0, "right"),
        ("qo", 1, 1, "up and left"),
        ("qp", -1, 1, "up and right"),
        ("ao", 1, -1, "down and left"),
        ("ap", -1, -1, "down and right"),
        ("qop", 0, 1, "up, O and P cancelling"),
        ("qap", -1, 0, "right, Q and A cancelling"),
    ],
)
def test_held_keys_steer_the_plasma(held, step_x, step_y, moves):
    steps = 3

    assert shown_after((held,) * steps) == plasma_frame(steps * step_x, steps * step_y), (
        f"holding {held.upper()} should move the plasma {moves}: every step "
        f"should add {step_x} to the column phase and {step_y} to the row phase"
    )


@pytest.mark.parametrize("held", ["", "w", "qa", "op", "qaop"])
def test_keys_that_give_no_direction_leave_the_heading_alone(held):
    steps = 3

    assert shown_after((held,) * steps) == plasma_frame(steps, steps), (
        f"holding {held.upper() or 'nothing'} should leave the plasma moving up and left"
    )


@pytest.mark.parametrize(
    "script, phase_x, phase_y, reason",
    [
        (("p", "p", "", ""), -4, 0, "a released key should leave its heading in force"),
        (("", "", "q", ""), 2, 4, "a key pressed later should steer from that step on"),
        (("a", "o", "qp", "qa", ""), -2, 2, "each new direction should replace the one before"),
    ],
)
def test_heading_lasts_until_the_next_direction(script, phase_x, phase_y, reason):
    assert shown_after(script) == plasma_frame(phase_x, phase_y), reason


@pytest.mark.parametrize(
    "register, value, meaning",
    [
        (MIXER, TONES_ONLY, "switch all three tones on and the noise off"),
        (VOLUME_C, MUTE, "silence the voice the song does not use"),
    ],
)
def test_music_sets_the_ay_up_before_the_first_frame(register, value, meaning):
    before_first_frame = [write for write in ay_writes() if write.tick < FRAME]

    assert [(write.register, write.value) for write in before_first_frame] == [
        (MIXER, TONES_ONLY),
        (VOLUME_C, MUTE),
    ], f"the program should {meaning} and write nothing else until a frame has passed"
    assert ay_registers_at(FRAME)[register] == value, f"the program should {meaning}"


@pytest.mark.parametrize(
    "step, voice_a, voice_b",
    [
        (0, 377, REST),
        (6, 400, REST),
        (12, 317, 755),
        (311, 377, 1510),
        (SONG_LENGTH, 377, REST),
    ],
)
def test_steps_sound_the_notes_of_the_invention(step, voice_a, voice_b):
    assert sounding(step) == (voice_a, voice_b), (
        f"step {step} should sound period {voice_a} on voice A and {voice_b} "
        "on voice B, as BWV 775 has them in zt's im2-bach"
    )


def test_song_has_every_step_of_the_original():
    assert len(song_table()) == SONG_LENGTH, (
        f"the song should have the {SONG_LENGTH} sixteenths of zt's song-data.fs"
    )


def test_player_plays_the_whole_song_in_order_and_starts_again():
    table = song_table()
    heard = [sounding(step) for step in range(STEPS_HEARD)]

    assert heard == [table[step % SONG_LENGTH] for step in range(STEPS_HEARD)], (
        "every step should sound its two periods for eight frames, a zero "
        "period muting its voice, and step 0 should follow the last one"
    )


def test_voices_sound_at_full_volume_or_not_at_all():
    levels = {write.value for write in ay_writes() if write.register in (VOLUME_A, VOLUME_B)}

    assert levels == {FULL_VOLUME, MUTE}, (
        "a voice should be written full volume for a note and 0 for a rest"
    )


def test_every_step_sounds_soon_after_the_interrupt_that_is_due_for_it():
    loads = [write.tick for write in ay_writes() if write.register == VOLUME_A]
    lateness = [tick - interrupt_of(step) for step, tick in enumerate(loads)]

    assert len(loads) >= STEPS_HEARD, "every step should write voice A's volume once"
    assert 0 <= min(lateness) and max(lateness) < LATEST_A_STEP_MAY_SOUND, (
        "a step should sound after the frame interrupt that is due for it "
        f"and less than {LATEST_A_STEP_MAY_SOUND} T-states later, a quarter "
        f"of a frame; they sound from {min(lateness)} to {max(lateness)} later"
    )


@pytest.mark.parametrize(
    "offset, expected, meaning",
    [
        (Z80_HARDWARE_OFFSET, Z80_HARDWARE_128K, "name the Spectrum 128K as its machine"),
        (Z80_LAST_7FFD_OFFSET, 0x10, "start with page 0 and the normal screen"),
    ],
)
def test_snapshot_is_for_the_128k(tmp_path, offset, expected, meaning):
    snapshot = tmp_path / "plasma-128k.z80"

    status = zf80([str(SOURCE), "--machine", "128k", "-o", str(snapshot)])

    assert status == 0, "zf80 should build the plasma for the 128k"
    assert snapshot.read_bytes()[offset] == expected, f"the snapshot should {meaning}"
