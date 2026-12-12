"""The port of Mined Out is checked against the game it is ported from.

The files in tests/mined_out were written down from Ian Andrew's BASIC
itself, loaded from its tape and run on the 48K ROM: every key a player
pressed in two runs, and after each key what the game then showed. The
tests press the same keys in the port and expect to see the same.
examples/mined-out/README.md says how the runs were made."""

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

import pytest
from z80 import Z80Machine

from zf80.cli import main as zf80
from zf80.compiler import compile_source
from zf80.instructions import Assembly

SOURCE = Path(__file__).parent.parent / "examples" / "mined-out" / "mined-out.zf"
RUNS = Path(__file__).parent / "mined_out"
RUN_NAMES = ("all-nine-levels", "deaths-and-restarts")

FRAME = 69_888
EMULATOR_FRAME = 100_000
SCREEN = 0x4000
ATTRIBUTES = 0x5800
FONT = 0x3C00
STACK_TOP = 0

COLUMNS = 32
FIELD_ROWS = range(1, 22)
START = (21, 15)
RIGHT_END_OF_START_ROW = 31

TITLE, PLAY, OVER, SELECT, INITIALS = 1, 2, 3, 4, 5
STAGES = {"title": TITLE, "play": PLAY, "over": OVER, "select": SELECT, "initials": INITIALS}
BUSY = 0
NUMBERS = ("level", "score", "seed")
NUMBERS_OF_A_STEP = ("x", "y", "o", "ti")

KEY_ROWS = {
    0xFE: "^zxcv",
    0xFD: "asdfg",
    0xFB: "qwert",
    0xF7: "12345",
    0xEF: "09876",
    0xDF: "poiuy",
    0xBF: "\nlkjh",
    0x7F: " _mnb",
}
NOTHING_HELD = 0xFF
LEFT, RIGHT, UP, START_KEY = "6", "7", "8", "p"

BUG_EVERY_TICK_LEVEL = 7
BUG_SETS_OUT_AFTER = 70
STEPS_ON_THE_TRAIL = 4
LEVEL_7_BONUS = 3500
LEVEL_7_MINES = 20

FRAMES_ALLOWED = 40_000
FRAMES_TO_DRAW_A_PAGE = 30
PACE_TOLERANCE = 0.1
FRAMES_A_STEP = 16
FRAMES_A_STEP_BY_A_MINE = 20

Z80_HARDWARE_OFFSET = 34
Z80_HARDWARE_48K = 0

Event = dict


def stand_in_font() -> bytes:
    """Characters the ROM would draw: nothing for a space, something for the rest."""
    blank = bytes(8 * 33)
    return blank + bytes(byte % 256 | 1 for byte in range(8 * 95))


@cache
def assembly() -> Assembly:
    return compile_source(SOURCE.read_text(), path=SOURCE)


@cache
def original(run: str) -> list[Event]:
    return json.loads((RUNS / f"{run}.json").read_text())


@dataclass
class Port:
    """The port in the emulator core, a frame at a time, with a keyboard."""

    hurried: bool = True
    cpu: Z80Machine = field(default_factory=Z80Machine)
    held: str = ""
    now: int = 0
    frames: int = 0

    def __post_init__(self) -> None:
        built = assembly()
        self.cpu.set_memory_block(FONT, stand_in_font())
        self.cpu.set_memory_block(built.org, built.image)
        if self.hurried:
            self.cpu.set_memory_block(self.address("unhurried"), bytes(2))
        self.cpu.pc, self.cpu.sp = built.org, STACK_TOP
        self.cpu.set_input_callback(self.keys_of)
        self.cpu.set_output_callback(lambda port, value: None)
        self.cpu.set_get_int_vector_callback(lambda: 0xFF)

    def keys_of(self, port: int) -> int:
        rows_asked = ~(port >> 8) & 0xFF
        answer = NOTHING_HELD
        for row, keys in KEY_ROWS.items():
            if rows_asked & ~row & 0xFF:
                answer &= ~sum(1 << bit for bit, key in enumerate(keys) if key in self.held)
        return answer & 0xFF

    def address(self, name: str) -> int:
        return assembly().symbols[f"data:{name}"]

    def word(self, name: str) -> int:
        at = self.address(name)
        return self.cpu.memory[at] | self.cpu.memory[at + 1] << 8

    def frame(self, held: str = "") -> None:
        self.held = held
        self.frames += 1
        end = self.frames * FRAME
        while self.now < end:
            seen = self.cpu.frame_tick
            self.cpu.ticks_to_stop = end - self.now
            self.cpu.run()
            self.now += (self.cpu.frame_tick - seen) % EMULATOR_FRAME
        self.cpu.on_handle_active_int()

    def until(self, reached: Callable[[], bool], held: str = "") -> None:
        for _ in range(FRAMES_ALLOWED):
            if reached():
                return
            self.frame(held)
        raise TimeoutError(
            f"after {FRAMES_ALLOWED} frames holding {held!r} the port is at stage "
            f"{self.word('stage')} of level {self.word('level')}, tick {self.word('ti')}"
        )

    def stage(self) -> int:
        return self.word("stage")

    def answer(self, key: str, at: int) -> None:
        """A key at a prompt, held until the port has taken it."""
        self.until(lambda: self.stage() == at)
        taken = self.word("answers")
        self.until(lambda: self.word("answers") != taken, key)

    def step(self, key: str, tick: int) -> None:
        """A step made in the tick the original made it in."""
        self.until(lambda: self.stage() == PLAY and self.word("ti") >= tick - 1)
        assert self.word("ti") == tick - 1, (
            f"the port should wait for a step at tick {tick - 1}; it is at {self.word('ti')}"
        )
        steps = self.word("trail-length")
        self.until(
            lambda: self.word("trail-length") != steps or self.stage() not in (BUSY, PLAY), key
        )

    def follow(self, event: Event) -> None:
        if event["kind"] == "press":
            self.answer(event["key"], STAGES[event["at"]])
        if event["kind"] == "move":
            self.step(event["key"], event["ti"])
        self.until(lambda: self.stage() == STAGES[event["then"]])

    def cell(self, row: int, column: int) -> bytes:
        top = SCREEN + ((row & 0x18) << 8) + ((row & 7) << 5) + column
        return bytes(self.cpu.memory[top + 256 * line] for line in range(8))

    def cells(self, row: int) -> str:
        """Which cells of a row have anything drawn in them, as the original's are written."""
        drawn = sum(any(self.cell(row, column)) << (COLUMNS - 1 - column) for column in range(COLUMNS))
        return f"{drawn:08x}"

    def attrs(self, row: int) -> str:
        start = ATTRIBUTES + row * COLUMNS
        return bytes(self.cpu.memory[start : start + COLUMNS]).hex()


@dataclass
class Shown:
    """What the original's field showed, kept up from the rows that changed."""

    cells: dict[str, str] = field(default_factory=dict)
    attrs: dict[str, str] = field(default_factory=dict)

    def after(self, event: Event) -> None:
        self.cells.update(event["after"].get("cells", {}))
        self.attrs.update(event["after"].get("attrs", {}))


def differences(port: Port, event: Event, shown: Shown) -> Iterator[str]:
    after, playing = event["after"], event["then"] == "play"
    for name in NUMBERS + (NUMBERS_OF_A_STEP if playing else ()):
        if port.word(name) != after[name]:
            yield f"{name} is {port.word(name)}, the original's {after[name]}"
    if not playing:
        return
    for row in FIELD_ROWS:
        if port.cells(row) != shown.cells[str(row)]:
            yield f"row {row} has cells {port.cells(row)}, the original's {shown.cells[str(row)]}"
        if port.attrs(row) != shown.attrs[str(row)]:
            yield f"row {row} has colours {port.attrs(row)}, the original's {shown.attrs[str(row)]}"


def first_difference(run: str) -> str | None:
    port, shown = Port(), Shown()
    for number, event in enumerate(original(run)):
        port.follow(event)
        shown.after(event)
        if event["kind"] == "start":
            continue
        found = list(differences(port, event, shown))
        if found:
            key = event.get("key", "")
            return f"after key {number} ({key!r}, level {event['after']['level']}): " + "; ".join(found[:6])
    return None


def beeps_heard(run: str) -> list[list[int]]:
    """How many beeps the port has asked for after each of the original's
    keys, and its sum over their lengths and pitches in order."""
    port, heard = Port(), []
    for event in original(run):
        port.follow(event)
        heard.append([port.word("beeps"), port.word("beep-sum")])
    return heard


@cache
def frames_of(run: str) -> tuple[int, ...]:
    """The frame the port is at after each of the original's keys, at its own pace."""
    port, frames = Port(hurried=False), []
    for event in original(run):
        port.follow(event)
        frames.append(port.frames)
    return tuple(frames)


def plain_steps(run: str, by_a_mine: bool) -> list[int]:
    """How long the port took over each step of level 1 that follows another."""
    events, frames = original(run), frames_of(run)
    return [
        frames[n] - frames[n - 1]
        for n in range(1, len(events))
        if events[n]["kind"] == events[n - 1]["kind"] == "move"
        and events[n]["after"]["level"] == events[n - 1]["after"]["level"] == 1
        and events[n]["then"] == "play"
        and events[n]["ti"] == events[n - 1]["ti"] + 1
        and bool(events[n]["after"]["o"]) == by_a_mine
    ]


def started(hurried: bool = True) -> Port:
    port = Port(hurried)
    port.answer(START_KEY, TITLE)
    port.until(lambda: port.stage() == PLAY)
    return port


def walk_onto_the_mine_at_the_right(port: Port) -> None:
    """Along the row the player starts in, which is clear but for its last cell."""
    for _ in range(RIGHT_END_OF_START_ROW - START[1]):
        port.until(lambda: port.stage() == PLAY)
        port.step(RIGHT, port.word("ti") + 1)


def started_at(level: int) -> Port:
    """A game begun at a level, as a player may who has got one further."""
    port = Port()
    port.until(lambda: port.stage() == TITLE)
    port.cpu.set_memory_block(port.address("level"), (level + 1).to_bytes(2, "little"))
    port.answer(START_KEY, TITLE)
    port.answer(str(level), SELECT)
    port.until(lambda: port.stage() == PLAY)
    return port


def steps(port: Port, keys: str) -> None:
    for key in keys:
        port.until(lambda: port.stage() == PLAY)
        port.step(key, port.word("ti") + 1)


def frames_to_game_over(held: str) -> int:
    port = started(hurried=False)
    walk_onto_the_mine_at_the_right(port)
    before = port.frames
    port.until(lambda: port.stage() == OVER, held)
    return port.frames - before


@pytest.mark.parametrize("run", RUN_NAMES)
def test_port_shows_what_the_original_showed_after_every_key(run):
    assert first_difference(run) is None, (
        "given the original's keys in the original's ticks, the port should have "
        "the same level, score, random seed, place, count of mines and tick, and "
        "the same cells drawn in the same colours in rows 1 to 21"
    )


@pytest.mark.parametrize("run", RUN_NAMES)
def test_port_takes_about_as_long_as_the_original(run):
    theirs = original(run)[-1]["frame"] - original(run)[0]["frame"]
    ours = frames_of(run)[-1] - frames_of(run)[0]

    assert abs(ours - theirs) <= PACE_TOLERANCE * theirs, (
        f"the original took {theirs} frames from its title to its last key; the "
        f"port should take that give or take a tenth, and takes {ours}"
    )


@pytest.mark.parametrize(
    "by_a_mine, frames",
    [(False, FRAMES_A_STEP), (True, FRAMES_A_STEP_BY_A_MINE)],
)
def test_step_takes_the_frames_it_took_in_basic(by_a_mine, frames):
    taken = set(plain_steps(RUN_NAMES[0], by_a_mine))

    assert taken == {frames}, (
        f"a step {'next to' if by_a_mine else 'away from'} a mine took the "
        f"original {frames} frames, to the nearest frame, and should take the port as many"
    )


def test_player_starts_below_the_gap_with_no_mine_near():
    port = started()

    assert (port.word("x"), port.word("y")) == START, f"the player should start at {START}"
    assert port.word("o") == 0, "no mine should be next to the start"
    assert port.word("level") == 1 and port.word("score") == 0, "a game should start at level 1 with no score"


def test_cell_at_the_right_end_of_the_start_row_kills():
    port = started()
    walk_onto_the_mine_at_the_right(port)
    port.until(lambda: port.stage() == OVER)

    assert port.word("y") == RIGHT_END_OF_START_ROW, (
        "the player should have reached the last column, where the original "
        "hides a mine with legs"
    )
    assert port.word("score") == 0, "a death on the first level should score nothing"


def test_bug_takes_the_players_steps_and_catches_one_who_stands_still():
    port = started_at(BUG_EVERY_TICK_LEVEL)
    steps(port, UP + UP + LEFT)
    port.until(lambda: port.stage() == OVER)

    assert (port.word("x"), port.word("y")) == (19, 14), "the player should have died where he stood"
    assert port.word("ti") == BUG_SETS_OUT_AFTER + STEPS_ON_THE_TRAIL, (
        f"on level {BUG_EVERY_TICK_LEVEL} the bug should set out from the start "
        f"after tick {BUG_SETS_OUT_AFTER} and take one of the player's "
        f"{STEPS_ON_THE_TRAIL} places every tick"
    )


def test_starting_at_a_level_pays_its_bonus_when_the_level_is_left():
    port = started_at(BUG_EVERY_TICK_LEVEL)

    assert port.word("bonus") == LEVEL_7_BONUS and port.word("score") == 0, (
        f"a game begun at level {BUG_EVERY_TICK_LEVEL} should hold {LEVEL_7_BONUS} "
        "back until the level is left"
    )
    assert port.word("mines") == LEVEL_7_MINES, f"level 7 should hide {LEVEL_7_MINES} mines"


def test_game_starts_again_at_level_1_after_the_rescue():
    port = Port()
    for event in original(RUN_NAMES[0]):
        port.follow(event)
    for _ in "abc":
        port.answer("a", INITIALS)
    port.answer(START_KEY, OVER)
    port.until(lambda: port.stage() == PLAY)

    assert port.word("level") == 1 and port.word("score") == 0, (
        "after the rescue and the initials a key should start a new game at level 1"
    )
    assert port.word("hi-score") == original(RUN_NAMES[0])[-1]["after"]["score"], (
        "the score of the rescue should be the highest score"
    )


def test_e_cuts_the_replay_short():
    assert frames_to_game_over("e") < frames_to_game_over(""), (
        "holding E should end the replay of the walk before its last step"
    )


def test_s_speeds_the_replay_up():
    assert frames_to_game_over("s") < frames_to_game_over(""), (
        "holding S should take the wait out of every step of the replay"
    )


def test_i_at_the_title_shows_the_instructions_and_comes_back():
    port = Port()
    port.answer("i", TITLE)
    for _ in range(FRAMES_TO_DRAW_A_PAGE):
        port.frame()
    port.until(lambda: port.stage() == TITLE, held=START_KEY)

    assert port.word("answers") == 1, (
        "a key on the instructions should bring the title back, with no key "
        "taken at it but the I"
    )


def test_snapshot_is_for_the_48k(tmp_path):
    snapshot = tmp_path / "mined-out.z80"

    status = zf80([str(SOURCE), "-o", str(snapshot)])

    assert status == 0, "zf80 should build the game for the 48k"
    assert snapshot.read_bytes()[Z80_HARDWARE_OFFSET] == Z80_HARDWARE_48K, (
        "the snapshot should name the 48K as its machine"
    )


@pytest.mark.parametrize("run", RUN_NAMES)
def test_port_asks_for_the_beeps_it_was_heard_to_ask_for(run):
    """tests/mined_out/beeps.json was written from the port when its
    flourishes were still the listing's lines, with beeps_heard."""
    wanted = json.loads((RUNS / "beeps.json").read_text())[run]
    heard = beeps_heard(run)
    events = original(run)
    wrong = next((n for n, pair in enumerate(wanted) if heard[n] != pair), None)

    assert wrong is None, (
        f"after key {wrong} ({events[wrong].get('key', '')!r}, level {events[wrong]['after']['level']}) "
        f"the port has asked for {heard[wrong][0]} beeps summing to {heard[wrong][1]}; "
        f"it should be {wanted[wrong][0]} summing to {wanted[wrong][1]}"
    )
