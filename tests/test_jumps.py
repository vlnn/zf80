"""The short forms of jumps: DJNZ, a return on a condition, and JR."""

import pytest

from zf80.instructions import Instruction, Label, Space, assemble, instruction, size_of
from zf80.jumps import shortened
from zf80.labels import seldom_label, timing_label
from zf80.levels import DEFAULT, FAST, SMALL
from zf80.pauses import delay

EVERY_LEVEL = [SMALL, DEFAULT, FAST]
LEVEL_IDS = {SMALL: "small", DEFAULT: "default", FAST: "fast"}
ONCE = {"word": 1}
REACH_FORWARD, REACH_BACK = 127, 128
ORG = 0x8000


def item(line):
    if isinstance(line, tuple):
        return instruction(*line)
    if isinstance(line, int):
        return Space(line)
    return Label(line[:-1]) if line.endswith(":") else instruction(line)


def line(found):
    if isinstance(found, Label):
        return f"{found.name}:"
    if isinstance(found, Space):
        return found.size
    if found.operand is None:
        return found.opcode.mnemonic
    return (found.opcode.mnemonic, found.operand)


def short(lines, level=DEFAULT, weights=ONCE):
    return [line(found) for found in shortened([item(text) for text in lines], weights, level)]


def levels():
    return pytest.mark.parametrize("level", EVERY_LEVEL, ids=LEVEL_IDS.get)


@levels()
def test_a_count_in_b_that_jumps_back_is_djnz(level):
    lines = ["word:", ("LD B,n", 5), "again:", "INC HL", "DEC B", ("JP NZ,nn", "again"), "RET"]

    assert short(lines, level) == [*lines[:4], ("DJNZ e", "again"), "RET"], (
        "DEC B and JP NZ are DJNZ, two bytes for four and never slower"
    )


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(
            ["word:", ("LD C,n", 5), "again:", "INC HL", "DEC C", ("JP NZ,nn", "again"), "RET"],
            id="count-in-another-register",
        ),
        pytest.param(
            ["word:", "again:", "INC HL", "DEC B", ("JP NZ,nn", "again"), ("JP M,nn", "again"), "RET"],
            id="a-flag-of-the-decrement-is-read-afterwards",
        ),
        pytest.param(
            ["word:", "again:", "INC HL", "DEC B", ("JP Z,nn", "again"), "RET"],
            id="jump-while-the-count-is-zero",
        ),
    ],
)
def test_a_count_djnz_cannot_keep_stays_as_it_is(lines):
    assert short(lines, FAST) == lines, (
        "DJNZ counts in B alone, jumps while B is not zero and sets no flag"
    )


def test_a_count_too_far_from_its_loop_keeps_its_jump():
    lines = ["word:", "again:", REACH_BACK - 1, "DEC B", ("JP NZ,nn", "again"), "RET"]

    assert short(lines, FAST) == lines, (
        "DJNZ reaches 128 bytes back from the instruction after it, and no further"
    )


def test_a_count_as_far_from_its_loop_as_djnz_reaches_is_djnz():
    lines = ["word:", "again:", REACH_BACK - 2, "DEC B", ("JP NZ,nn", "again"), "RET"]

    assert short(lines, FAST) == [*lines[:3], ("DJNZ e", "again"), "RET"], (
        "DJNZ should be used right up to the 128 bytes it reaches back"
    )


@pytest.mark.parametrize("ticks", [75, 100, 4000])
@levels()
def test_a_pause_keeps_every_instruction_it_was_given(ticks, level):
    items = [Label("word"), *delay(ticks), instruction("RET")]

    assert shortened(items, ONCE, level) == items, (
        f"a pause of {ticks} T-states counts in B with DEC and JP because of the "
        "time they take, and no level may make it DJNZ or JR"
    )


@pytest.mark.parametrize(
    "condition", ["Z", "NZ", "C", "NC", "PO", "PE", "P", "M"]
)
@levels()
def test_a_jump_on_a_condition_to_a_return_returns_on_the_condition(condition, level):
    lines = ["word:", "OR A", (f"JP {condition},nn", "out"), "INC HL", "out:", "RET"]

    assert short(lines, level) == ["word:", "OR A", f"RET {condition}", "INC HL", "out:", "RET"], (
        "a jump that only leads to RET is the return itself: a byte for three, "
        "and less time whether it happens or not"
    )


@levels()
def test_a_jump_to_a_return_is_a_return(level):
    lines = ["word:", "OR A", ("JP Z,nn", "other"), "INC HL", ("JP nn", "out"), "other:", "INC DE", "out:", "end:", "RET"]

    assert short(lines, level)[4] == "RET", "JP to a RET should be the RET, ten T-states sooner"


@levels()
def test_a_jump_forward_on_a_condition_is_relative(level):
    lines = ["word:", "OR A", ("JP Z,nn", "out"), "INC HL", "out:", "INC DE", "RET"]

    assert short(lines, level)[2] == ("JR Z,e", "out"), (
        "a forward jump on a condition goes either way about as often, and JR "
        "is then no slower and a byte shorter"
    )


@pytest.mark.parametrize(
    ("level", "weight", "expected"),
    [
        pytest.param(SMALL, 1000, "JR e", id="small-always"),
        pytest.param(DEFAULT, 1, "JR e", id="default-where-it-runs-once"),
        pytest.param(DEFAULT, 16, "JR e", id="default-up-to-32-t-states-a-byte"),
        pytest.param(DEFAULT, 17, "JP nn", id="default-not-beyond"),
        pytest.param(FAST, 1, "JP nn", id="fast-never"),
    ],
)
def test_a_jump_that_is_always_taken_is_relative_where_the_level_pays_for_it(
    level, weight, expected
):
    lines = ["word:", "OR A", ("JP Z,nn", "other"), "INC HL", ("JP nn", "out"), "other:", "INC DE", "out:", "INC BC", "RET"]

    assert short(lines, level, {"word": weight})[4] == (expected, "out"), (
        "JR loses 2 T-states each time it jumps, and a level takes it only "
        "while that costs no more than it allows for the byte saved"
    )


@pytest.mark.parametrize(
    ("level", "expected"),
    [
        pytest.param(SMALL, "JR NZ,e", id="small-always"),
        pytest.param(DEFAULT, "JP NZ,nn", id="default-never"),
        pytest.param(FAST, "JP NZ,nn", id="fast-never"),
    ],
)
@pytest.mark.parametrize("mnemonic", ["JP NZ,nn", "JP nn"])
def test_a_jump_back_is_relative_only_where_size_is_all_that_counts(level, expected, mnemonic):
    lines = ["word:", "again:", "INC HL", "DEC C", (mnemonic, "again"), "RET"]
    wanted = expected if mnemonic == "JP NZ,nn" else expected.replace(" NZ,", " ")

    assert short(lines, level)[4] == (wanted, "again"), (
        "a jump back closes a loop, which runs more often than can be told "
        "here, and JR would lose 2 T-states on nearly every pass"
    )


def test_a_jump_past_code_that_is_seldom_reached_counts_as_taken():
    seldom = seldom_label("word", "entry", 0)
    lines = ["word:", ("CP n", 7), ("JP NZ,nn", "out"), f"{seldom}:", "INC HL", "out:", "INC DE", "RET"]

    assert short(lines, DEFAULT, {"word": 64})[2] == ("JP NZ,nn", "out"), (
        "a jump that skips code marked as seldom reached is nearly always taken"
    )


@pytest.mark.parametrize(
    ("gap", "expected"),
    [
        pytest.param(REACH_FORWARD, "JR Z,e", id="as-far-as-it-reaches"),
        pytest.param(REACH_FORWARD + 1, "JP Z,nn", id="one-byte-further"),
    ],
)
def test_a_relative_jump_is_used_only_within_its_reach(gap, expected):
    lines = ["word:", ("JP Z,nn", "out"), gap, "out:", "INC DE", "RET"]

    assert short(lines, SMALL)[1] == (expected, "out"), (
        "JR reaches 127 bytes on from the instruction after it"
    )


def test_jumps_made_short_bring_others_within_reach():
    inner = [("JP Z,nn", "near"), "near:"]
    lines = ["word:", ("JP Z,nn", "out"), *inner, REACH_FORWARD - 2, "out:", "INC DE", "RET"]

    assert [text[0] for text in short(lines, SMALL) if isinstance(text, tuple)] == ["JR Z,e", "JR Z,e"], (
        "the outer jump is 127 bytes from its label only once the inner one is "
        "two bytes long, and both should come out short"
    )


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(["word:", ("JP nn", "elsewhere")], id="a-label-of-another-word"),
        pytest.param(["word:", "OR A", ("JP PE,nn", "out"), "INC HL", "out:", "INC DE", "RET"], id="a-condition-jr-does-not-have"),
        pytest.param(["word:", ("CALL nn", "out"), "out:", "INC DE", "RET"], id="a-call"),
    ],
)
def test_what_has_no_short_form_stays(lines):
    assert short(lines, SMALL) == lines, "only jumps inside the word, on conditions JR has, can be relative"


@levels()
def test_shortened_code_assembles_and_is_no_longer(level):
    lines = [
        "word:", ("LD B,n", 3), "again:", "OR A", ("JP Z,nn", "skip"), "INC HL", "skip:",
        "DEC B", ("JP NZ,nn", "again"), ("JP nn", "out"), "INC DE", "out:", "RET",
    ]
    before = [item(text) for text in lines]
    after = shortened(before, ONCE, level)

    assert len(assemble(after, ORG).image) == size_of(after) <= size_of(before), (
        "what comes out should assemble, every relative jump within its reach"
    )
