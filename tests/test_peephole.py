import pytest

from zf80.effects import ALL
from zf80.instructions import Label, instruction
from zf80.labels import FRAME_COUNTER, timing_label
from zf80.pauses import delay
from zf80.peephole import tidy


def item(line):
    if isinstance(line, tuple):
        return instruction(*line)
    return Label(line[:-1]) if line.endswith(":") else instruction(line)


def line(item):
    if isinstance(item, Label):
        return f"{item.name}:"
    if item.operand is None:
        return item.opcode.mnemonic
    return (item.opcode.mnemonic, item.operand)


def tidied(lines, returned=ALL):
    return [line(i) for i in tidy([item(text) for text in lines], frozenset(returned))]


def without(lines, *dropped):
    return [text for index, text in enumerate(lines) if index not in dropped]


JUMPS_TO_WHAT_FOLLOWS = [
    pytest.param(["word:", ("JP nn", "next"), "next:", "RET"], id="plain-jump"),
    pytest.param(["word:", "OR A", ("JP Z,nn", "next"), "next:", "RET"], id="conditional-jump"),
    pytest.param(
        ["word:", ("JP nn", "next"), "other:", "next:", "RET"],
        id="only-labels-in-between",
    ),
]


@pytest.mark.parametrize("lines", JUMPS_TO_WHAT_FOLLOWS)
def test_tidy_drops_a_jump_to_the_instruction_that_follows_it(lines):
    jump = next(index for index, text in enumerate(lines) if isinstance(text, tuple))

    assert tidied(lines) == without(lines, jump), (
        "tidy should drop a jump whose target is the next instruction anyway"
    )


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(
            ["word:", ("JP nn", "next"), "INC HL", "next:", "RET"],
            id="an-instruction-is-skipped",
        ),
        pytest.param(
            ["word:", "next:", "INC HL", ("JP nn", "next")],
            id="backward-jump",
        ),
        pytest.param(["word:", ("JP nn", "elsewhere"), "next:", "RET"], id="other-target"),
    ],
)
def test_tidy_keeps_a_jump_that_goes_somewhere_else(lines):
    assert tidied(lines) == lines, "tidy should keep a jump that skips or repeats code"


REPEATED_LOADS = [
    pytest.param(
        ["word:", "LD A,C", ("CP n", 1), "LD A,C", ("CP n", 2), "RET"],
        3,
        id="compare-keeps-a",
    ),
    pytest.param(
        ["word:", "LD C,A", "OR A", "LD A,C", "RET"],
        3,
        id="copy-out-of-a-then-back",
    ),
    pytest.param(
        ["word:", "LD A,C", "LD B,A", "INC HL", "LD A,B", "RET"],
        4,
        id="equal-through-a-third-register",
    ),
    pytest.param(
        ["word:", "LD A,C", "start:", ("CP n", 1), ("JP Z,nn", "out"), "LD A,C", ("CP n", 2), ("JP NZ,nn", "start"), "out:", "RET"],
        5,
        id="every-way-into-a-loop-agrees",
    ),
    pytest.param(
        ["word:", "LD A,C", ("CP n", 1), ("JP Z,nn", "join"), "INC HL", "join:", "LD A,C", "RET"],
        6,
        id="both-arms-of-a-branch-agree",
    ),
]


@pytest.mark.parametrize(("lines", "repeated"), REPEATED_LOADS)
def test_tidy_drops_a_load_of_what_a_register_already_holds(lines, repeated):
    assert tidied(lines) == without(lines, repeated), (
        "tidy should drop a register copy when both registers are known to be equal"
    )


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(
            ["word:", "LD A,C", ("SUB n", 1), "LD A,C", "RET"],
            id="a-was-changed",
        ),
        pytest.param(
            ["word:", "LD A,C", "OR A", "INC C", "LD A,C", "RET"],
            id="source-was-changed",
        ),
        pytest.param(
            ["word:", "LD A,C", "OR A", "INC BC", "LD A,C", "RET"],
            id="source-changed-as-half-of-a-pair",
        ),
        pytest.param(
            ["word:", "LD A,C", ("CALL nn", "word"), "LD A,C", "RET"],
            id="a-call-in-between",
        ),
        pytest.param(
            ["word:", "LD A,C", ("CP n", 1), ("JP Z,nn", "join"), ("SUB n", 1), "join:", "LD A,C", "RET"],
            id="one-arm-disagrees",
        ),
        pytest.param(
            ["word:", "LD A,C", "OR A", "start:", "LD A,C", "RLCA", ("JP NZ,nn", "start"), "RET"],
            id="the-way-back-into-a-loop-disagrees",
        ),
    ],
)
def test_tidy_keeps_a_load_whose_registers_may_differ(lines):
    assert tidied(lines) == lines, (
        "tidy should keep a register copy unless every path makes it redundant"
    )


DEAD_LOADS = [
    pytest.param(
        ["word:", "LD C,A", ("LD C,n", 1), "RET"],
        1,
        id="copy-overwritten-unread",
    ),
    pytest.param(
        ["word:", ("LD BC,nn", 0xFFFF), ("LD BC,nn", 7), "RET"],
        1,
        id="pair-constant-overwritten-unread",
    ),
    pytest.param(
        ["word:", ("LD E,n", 3), "OR A", ("JP Z,nn", "other"), ("LD E,n", 1), "RET", "other:", ("LD E,n", 2), "RET"],
        1,
        id="overwritten-on-every-path",
    ),
    pytest.param(
        ["word:", "start:", "LD A,(HL)", "LD C,A", "INC HL", "OR A", ("JP NZ,nn", "start"), ("LD C,n", 0), "RET"],
        3,
        id="unread-all-round-a-loop",
    ),
]


@pytest.mark.parametrize(("lines", "dead"), DEAD_LOADS)
def test_tidy_drops_a_load_nothing_reads(lines, dead):
    assert tidied(lines) == without(lines, dead), (
        "tidy should drop a load into a register that is overwritten before any read"
    )


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(["word:", "LD C,A", "RET"], id="a-return-may-read-it"),
        pytest.param(
            ["word:", "LD C,A", ("CALL nn", "word"), ("LD C,n", 1), "RET"],
            id="a-call-may-read-it",
        ),
        pytest.param(
            ["word:", "LD C,A", ("JP nn", "elsewhere")],
            id="a-jump-out-of-the-word-may-lead-to-a-read",
        ),
        pytest.param(
            ["word:", ("LD BC,nn", 7), ("LD B,n", 1), "LD A,C", ("LD C,n", 2), "RET"],
            id="half-of-the-pair-is-read",
        ),
        pytest.param(
            ["word:", ("LD E,n", 3), "OR A", ("JP Z,nn", "other"), ("LD E,n", 1), "RET", "other:", "LD (HL),E", ("LD E,n", 2), "RET"],
            id="read-on-one-path",
        ),
        pytest.param(
            ["word:", "LD A,(HL)", ("LD A,n", 1), "RET"],
            id="reads-of-memory-are-left-alone",
        ),
    ],
)
def test_tidy_keeps_a_load_that_may_be_read(lines):
    assert tidied(lines) == lines, (
        "tidy should keep a load unless its register is dead on every path"
    )


@pytest.mark.parametrize(
    ("returned", "dropped"),
    [
        pytest.param("", (1, 2), id="nothing-returned-in-registers"),
        pytest.param("HL", (1,), id="only-hl-returned"),
        pytest.param("HLBC", (), id="hl-and-bc-returned"),
    ],
)
def test_tidy_keeps_at_a_return_only_the_registers_that_carry_results(returned, dropped):
    lines = ["word:", "LD C,A", ("LD HL,nn", 7), "RET"]

    assert tidied(lines, returned) == without(lines, *dropped), (
        "tidy should treat a register as read by RET only when a result returns in it"
    )


def test_tidy_leaves_a_byte_in_a_through_a_chain_of_comparisons():
    lines = [
        "word:",
        "LD A,(HL)",
        "LD C,A",
        "OR A",
        ("JP Z,nn", "done"),
        "first:",
        "LD A,C",
        ("CP n", 97),
        ("JP Z,nn", "count"),
        "LD A,C",
        ("CP n", 101),
        ("JP NZ,nn", "next"),
        "count:",
        "INC DE",
        ("JP nn", "next"),
        "skip:",
        "next:",
        "INC HL",
        "LD A,(HL)",
        "LD C,A",
        "OR A",
        ("JP NZ,nn", "first"),
        "done:",
        ("LD BC,nn", 0),
        "RET",
    ]

    assert tidied(lines) == without(lines, 2, 6, 9, 14, 19), (
        "tidy should keep the tested byte in A alone: no copy kept in C, no "
        "reload before each comparison, no jump to the next instruction"
    )


def test_a_jump_that_is_there_to_take_time_stays():
    onward = timing_label(0)
    items = [instruction("JP nn", onward), Label(onward), instruction("RET")]

    assert tidy(items, ()) == items, (
        "a jump to the next instruction inside a pause is ten T-states "
        "someone asked for"
    )


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        pytest.param(
            ["word:", "INC HL", ("CALL nn", "other"), "RET"],
            ["word:", "INC HL", ("JP nn", "other")],
            id="call-then-return",
        ),
        pytest.param(
            ["word:", "OR A", ("JP Z,nn", "out"), ("CALL nn", "other"), "out:", "RET"],
            ["word:", "OR A", ("JP Z,nn", "out"), ("JP nn", "other"), "out:", "RET"],
            id="return-that-something-else-jumps-to-stays",
        ),
    ],
)
def test_tidy_turns_a_call_followed_by_a_return_into_a_jump(lines, expected):
    assert tidied(lines) == expected, (
        "a word that returns right after a call should jump to the callee, "
        "whose own return then serves for both"
    )


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(["word:", ("CALL nn", "other"), "POP BC", "RET"], id="something-in-between"),
        pytest.param(["word:", ("CALL nn", "other"), "HALT"], id="no-return-after-it"),
    ],
)
def test_tidy_keeps_a_call_the_word_goes_on_after(lines):
    assert tidied(lines) == lines, "a call should stay a call unless the very next thing is RET"


def test_registers_dead_at_the_return_are_still_dead_before_the_jump_to_the_callee():
    lines = ["word:", ("LD BC,nn", 7), ("CALL nn", "other"), "LD C,A", "LD A,C", "RET"]

    assert tidied(lines, "HL") == ["word:", ("LD BC,nn", 7), ("JP nn", "other")], (
        "loads nothing reads should be dropped before the call and the return "
        "that they leave next to each other become a jump"
    )


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        pytest.param(
            ["word:", "LD A,C", ("CP n", 0), ("JP NZ,nn", "out"), "INC HL", "out:", "RET"],
            ["word:", "LD A,C", "OR A", ("JP NZ,nn", "out"), "INC HL", "out:", "RET"],
            id="before-a-jump-on-zero",
        ),
    ],
)
def test_tidy_compares_with_zero_by_or(lines, expected):
    assert tidied(lines) == expected, (
        "OR A sets zero, sign and carry as CP 0 does, in one byte and 4 T-states"
    )


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(
            ["word:", "LD A,C", ("CP n", 1), ("JP NZ,nn", "out"), "INC HL", "out:", "RET"],
            id="another-number",
        ),
        pytest.param(
            ["word:", "LD A,C", ("CP n", 0), ("JP PE,nn", "out"), "INC HL", "out:", "RET"],
            id="overflow-is-read",
        ),
    ],
)
def test_tidy_keeps_a_compare_that_or_cannot_stand_for(lines):
    assert tidied(lines) == lines, (
        "CP should stay for any number but 0, and where the overflow flag is read"
    )


CHANGE_NOTHING_BUT_FLAGS = [("XOR n", 0), ("OR n", 0), ("AND n", 0xFF), ("ADD A,n", 0), ("SUB n", 0)]


@pytest.mark.parametrize("idle", CHANGE_NOTHING_BUT_FLAGS, ids=lambda idle: idle[0])
@pytest.mark.parametrize(
    "rest",
    [
        pytest.param([("SUB n", 1), "SBC A,A", "LD L,A", "RET"], id="flags-set-again-at-once"),
        pytest.param(["LD B,A", "INC HL", "OR E", "LD L,A", "RET"], id="flags-set-again-later"),
        pytest.param(["LD L,A", "RET"], id="word-returns"),
        pytest.param(["LD L,A", ("CALL nn", "other"), "INC HL", "RET"], id="a-call-comes-first"),
        pytest.param(
            ["LD L,A", ("JP nn", "on"), "back:", "INC HL", "on:", "OR A", ("JP Z,nn", "back"), "RET"],
            id="set-again-where-a-jump-leads",
        ),
    ],
)
def test_tidy_drops_arithmetic_that_changes_nothing_when_no_flag_is_read(idle, rest):
    assert tidied(["word:", "LD A,C", idle, *rest]) == ["word:", "LD A,C", *rest], (
        f"{idle[0]} {idle[1]} leaves A as it was, and should go when its flags go unread"
    )


@pytest.mark.parametrize("idle", [("XOR n", 0), ("OR n", 0), ("AND n", 0xFF)], ids=lambda idle: idle[0])
def test_tidy_tests_a_by_or_where_idle_logic_is_there_for_its_flags(idle):
    rest = [("JP Z,nn", "out"), "INC HL", "out:", "RET"]

    assert tidied(["word:", "LD A,C", idle, *rest]) == ["word:", "LD A,C", "OR A", *rest], (
        f"{idle[0]} {idle[1]} read for its flags should be OR A, which sets them alike"
    )


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(
            ["word:", "LD A,C", ("ADD A,n", 0), ("JP C,nn", "out"), "INC HL", "out:", "RET"],
            id="add-read-for-its-carry",
        ),
        pytest.param(
            ["word:", "LD A,C", ("SUB n", 0), ("SBC A,n", 0), "LD L,A", "RET"],
            id="subtract-feeding-a-borrow",
        ),
        pytest.param(
            ["word:", "LD A,C", ("XOR n", 1), ("SUB n", 1), "LD L,A", "RET"], id="xor-that-changes-a"
        ),
    ],
)
def test_tidy_keeps_arithmetic_that_is_read(lines):
    assert tidied(lines) == lines, (
        "arithmetic should stay where it changes A or a flag that is read"
    )


def test_a_byte_of_a_cell_that_logic_leaves_alone_never_goes_through_a():
    lines = ["word:", "LD A,C", ("OR n", 0x80), "LD C,A", "LD A,B", ("OR n", 0), "LD B,A", "LD A,(HL)", "RET"]

    assert tidied(lines) == without(lines, 4, 5, 6), (
        "OR with a constant whose high byte is 0 should touch the low byte only"
    )


def test_tidy_joins_two_masks_that_follow_each_other():
    lines = ["word:", "LD A,C", ("AND n", 0x1F), ("AND n", 0x03), "LD L,A", "RET"]

    assert tidied(lines) == ["word:", "LD A,C", ("AND n", 0x03), "LD L,A", "RET"], (
        "AND after AND should be one AND with the bits both keep"
    )


def test_tidy_keeps_masks_that_something_can_jump_between():
    lines = ["word:", "LD A,C", ("AND n", 0x1F), "in:", ("AND n", 0x03), ("JP NZ,nn", "in"), "RET"]

    assert tidied(lines) == lines, "two masks with a label between them are reached differently"


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        pytest.param(
            ["word:", ("LD (nn),BC", "cell"), ("LD BC,(nn)", "cell"), "LD A,C", "RET"],
            ["word:", ("LD (nn),BC", "cell"), "LD A,C", "RET"],
            id="stored-then-loaded-into-the-same-pair",
        ),
        pytest.param(
            ["word:", ("LD (nn),BC", "cell"), "INC HL", ("LD DE,(nn)", "cell"), "LD A,E", "RET"],
            ["word:", ("LD (nn),BC", "cell"), "INC HL", "LD D,B", "LD E,C", "LD A,E", "RET"],
            id="stored-then-loaded-into-another-pair",
        ),
        pytest.param(
            ["word:", ("LD HL,(nn)", "cell"), "LD E,L", ("LD HL,(nn)", "cell"), "LD D,H", "RET"],
            ["word:", ("LD HL,(nn)", "cell"), "LD E,L", "LD D,H", "RET"],
            id="loaded-twice",
        ),
        pytest.param(
            ["word:", ("LD BC,nn", 0), ("LD (nn),BC", "one"), ("LD BC,nn", 0), ("LD (nn),BC", "two"), "RET"],
            ["word:", ("LD BC,nn", 0), ("LD (nn),BC", "one"), ("LD (nn),BC", "two"), "RET"],
            id="same-constant-for-the-next-store",
        ),
    ],
)
def test_tidy_drops_a_load_of_what_a_pair_still_holds(lines, expected):
    assert tidied(lines) == expected, (
        "a pair that still holds a cell or a constant should not be loaded with it again"
    )


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(
            ["word:", ("LD (nn),BC", "cell"), "INC BC", ("LD BC,(nn)", "cell"), "LD A,C", "RET"],
            id="pair-changed-since",
        ),
        pytest.param(
            ["word:", ("LD (nn),BC", "cell"), "LD (HL),E", ("LD BC,(nn)", "cell"), "LD A,C", "RET"],
            id="a-store-through-a-pointer-in-between",
        ),
        pytest.param(
            ["word:", ("LD (nn),BC", "cell"), ("LD (nn),DE", "other"), ("LD BC,(nn)", "cell"), "LD A,C", "RET"],
            id="a-store-to-another-cell-in-between",
        ),
        pytest.param(
            ["word:", ("LD (nn),BC", "cell"), ("CALL nn", "other"), ("LD BC,(nn)", "cell"), "LD A,C", "RET"],
            id="a-call-in-between",
        ),
        pytest.param(
            ["word:", ("LD (nn),BC", "cell"), "in:", ("LD BC,(nn)", "cell"), "INC BC", "LD A,C", ("JP NZ,nn", "in"), "RET"],
            id="something-can-jump-in-between",
        ),
        pytest.param(
            ["word:", ("LD HL,(nn)", FRAME_COUNTER), "LD E,L", ("LD HL,(nn)", FRAME_COUNTER), "LD D,H", "RET"],
            id="the-frame-counter-which-the-interrupt-changes",
        ),
        pytest.param(
            ["word:", ("LD BC,nn", 0), ("LD (nn),BC", "one"), ("LD BC,nn", 1), ("LD (nn),BC", "two"), "RET"],
            id="another-constant",
        ),
    ],
)
def test_tidy_keeps_a_load_of_a_cell_that_may_have_changed(lines):
    assert tidied(lines) == lines, (
        "a load from memory should stay unless a pair is known to hold that very cell"
    )


def test_tidy_reads_zero_from_a_subtraction_of_pairs():
    lines = ["word:", "OR A", "SBC HL,BC", "LD A,H", "OR L", ("JP Z,nn", "out"), "INC DE", "out:", "RET"]

    assert tidied(lines, "DE") == without(lines, 3, 4), (
        "SBC HL sets the zero flag for the whole pair, so the pair need not be tested again"
    )


@pytest.mark.parametrize(
    ("lines", "returned"),
    [
        pytest.param(
            ["word:", "OR A", "SBC HL,BC", "LD A,H", "OR L", ("JP Z,nn", "out"), "LD E,A", "out:", "RET"],
            "DE",
            id="a-is-read-afterwards",
        ),
        pytest.param(
            ["word:", "OR A", "SBC HL,BC", "LD A,H", "OR L", ("JP Z,nn", "out"), "RL E", "out:", "RET"],
            "DE",
            id="the-cleared-carry-is-read-afterwards",
        ),
        pytest.param(
            ["word:", "ADD HL,BC", "LD A,H", "OR L", ("JP Z,nn", "out"), "INC DE", "out:", "RET"],
            "DE",
            id="an-addition-which-leaves-zero-alone",
        ),
    ],
)
def test_tidy_keeps_a_test_of_a_pair_that_is_needed(lines, returned):
    assert tidied(lines, returned) == lines, (
        "the test of a pair should stay where its A or its flags are read, or "
        "where the instruction before it does not set zero for the pair"
    )


EIGHT_RIGHT = [shift for _ in range(8) for shift in ("SRL D", "RR E")]
EIGHT_LEFT = ["ADD HL,HL"] * 8


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        pytest.param(
            ["word:", *EIGHT_RIGHT, "LD A,E", "RET"],
            ["word:", "LD E,D", ("LD D,n", 0), "LD A,E", "RET"],
            id="right-by-eight",
        ),
        pytest.param(
            ["word:", *EIGHT_RIGHT, "SRL D", "RR E", "SRL D", "RR E", "LD A,E", "RET"],
            ["word:", "LD E,D", ("LD D,n", 0), "SRL E", "SRL E", "LD A,E", "RET"],
            id="right-by-ten",
        ),
        pytest.param(
            ["word:", *EIGHT_LEFT, "LD A,H", "RET"],
            ["word:", "LD H,L", ("LD L,n", 0), "LD A,H", "RET"],
            id="left-by-eight",
        ),
        pytest.param(
            ["word:", *EIGHT_LEFT, "ADD HL,HL", "LD A,H", "RET"],
            ["word:", "LD H,L", ("LD L,n", 0), "SLA H", "LD A,H", "RET"],
            id="left-by-nine",
        ),
    ],
)
def test_tidy_moves_a_byte_where_a_pair_is_shifted_by_eight(lines, expected):
    assert tidied(lines) == expected, (
        "a shift of a pair by eight places is its one byte moved into the other"
    )


WIDENED = ["LD L,A", ("LD H,n", 0)]


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        pytest.param(
            ["word:", ("AND n", 0x18), *["ADD A,A"] * 3, *WIDENED, *["ADD HL,HL"] * 5, "LD E,(HL)", "RET"],
            ["word:", ("AND n", 0x18), "LD H,A", ("LD L,n", 0), "LD E,(HL)", "RET"],
            id="masked-byte-that-loses-no-bit",
        ),
        pytest.param(
            ["word:", ("AND n", 0x18), *["ADD A,A"] * 3, *WIDENED, *["ADD HL,HL"] * 6, "LD E,(HL)", "RET"],
            ["word:", ("AND n", 0x18), "ADD A,A", "LD H,A", ("LD L,n", 0), "LD E,(HL)", "RET"],
            id="nine-places-in-all",
        ),
        pytest.param(
            ["word:", *["ADD A,A"] * 3, *WIDENED, *["ADD HL,HL"] * 5, "LD E,(HL)", "RET"],
            ["word:", ("AND n", 0x1F), "LD H,A", ("LD L,n", 0), "LD E,(HL)", "RET"],
            id="any-byte-whose-top-bits-the-shifts-in-a-dropped",
        ),
        pytest.param(
            ["word:", ("AND n", 0x38), *["ADD A,A"] * 3, *WIDENED, *["ADD HL,HL"] * 5, "LD E,(HL)", "RET"],
            ["word:", ("AND n", 0x18), "LD H,A", ("LD L,n", 0), "LD E,(HL)", "RET"],
            id="mask-that-leaves-a-bit-the-shifts-in-a-dropped",
        ),
    ],
)
def test_tidy_moves_a_into_the_high_byte_where_a_shift_by_eight_begins_in_a(lines, expected):
    assert tidied(lines, "DE") == expected, (
        "a byte shifted left in A, widened and shifted on to eight places in "
        "all is that byte in the high half of the pair"
    )


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(["word:", *EIGHT_RIGHT[:14], "LD A,E", "RET"], id="right-by-seven"),
        pytest.param(["word:", *EIGHT_LEFT[:7], "LD A,H", "RET"], id="left-by-seven"),
        pytest.param(
            ["word:", *EIGHT_RIGHT, ("JP C,nn", "out"), "INC DE", "out:", "RET"],
            id="the-bit-shifted-out-is-read",
        ),
        pytest.param(
            ["word:", *EIGHT_RIGHT[:8], "in:", *EIGHT_RIGHT[8:], "LD A,E", ("JP NZ,nn", "in"), "RET"],
            id="something-can-jump-into-the-middle",
        ),
        pytest.param(
            ["word:", *["ADD A,A"] * 3, *WIDENED, *["ADD HL,HL"] * 5, "LD E,A", "LD D,(HL)", "RET"],
            id="begun-in-a-and-a-is-read-afterwards",
        ),
    ],
)
def test_tidy_keeps_shifts_it_cannot_replace(lines):
    assert tidied(lines) == lines, (
        "shifts should stay when they are fewer than eight, when a flag of "
        "theirs is read, when they can be entered midway, or when A is needed as they leave it"
    )


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        pytest.param(
            ["word:", ("LD HL,nn", 7), ("LD BC,nn", 0xFFFD), "LD A,L", "OUT (C),A", "RET"],
            ["word:", ("LD BC,nn", 0xFFFD), ("LD A,n", 7), "OUT (C),A", "RET"],
            id="value-for-a-port",
        ),
        pytest.param(
            ["word:", ("LD DE,nn", 0x1234), "LD A,D", "LD (HL),A", "RET"],
            ["word:", ("LD A,n", 0x12), "LD (HL),A", "RET"],
            id="high-byte",
        ),
    ],
)
def test_tidy_loads_a_constant_where_it_is_wanted(lines, expected):
    assert tidied(lines, "") == expected, (
        "a constant loaded into a pair only to be copied on should be loaded where it goes"
    )


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(
            ["word:", ("LD HL,nn", 7), "LD A,L", "LD (HL),A", "RET"], id="the-pair-is-read-afterwards"
        ),
        pytest.param(
            ["word:", ("LD HL,nn", 7), "LD E,(HL)", "LD A,L", "LD (BC),A", "RET"],
            id="the-pair-is-read-before",
        ),
        pytest.param(
            ["word:", ("LD HL,nn", "cell"), "LD A,L", "LD (BC),A", "RET"], id="an-address-not-a-number"
        ),
        pytest.param(
            ["word:", ("LD HL,nn", 7), "in:", "LD A,L", "LD (BC),A", ("LD HL,nn", 8), ("JP nn", "in")],
            id="something-can-jump-in-between",
        ),
    ],
)
def test_tidy_keeps_a_copy_out_of_a_pair_that_has_to_be_loaded_anyway(lines):
    assert tidied(lines, "") == lines, (
        "a copy of one byte costs less than a load, so it should stay unless "
        "the pair's own load can go"
    )


@pytest.mark.parametrize("ticks", [21, 28, 35, 75, 91, 4000])
def test_tidy_changes_nothing_in_code_that_is_there_to_take_time(ticks):
    items = [Label("word"), *delay(ticks), instruction("RET")]

    assert tidy(items, frozenset()) == items, (
        f"a pause of {ticks} T-states is made of instructions chosen for how "
        "long they take, and every one of them should stay as it is"
    )


def items_of(lines):
    return [item(text) for text in lines]


@pytest.mark.parametrize("ticks", [8, 10, 21, 100, 101, 4000])
def test_what_a_pair_holds_is_still_known_after_a_pause(ticks):
    write = items_of([("LD BC,nn", 0xFE), "OUT (C),A"])
    before = [Label("word"), *write, *delay(ticks)]
    after = [instruction("RET")]

    assert tidy([*before, *write, *after], frozenset()) == [*before, write[1], *after], (
        f"a pause of {ticks} T-states changes no register, so a pair should not be "
        "loaded again after it with what it held before"
    )


@pytest.mark.parametrize("ticks", [21, 100, 4000])
def test_flags_set_before_a_pause_are_still_there_after_it(ticks):
    kept = [Label("word"), *items_of(["LD A,C", ("XOR n", 1)]), *delay(ticks)]
    reading = items_of([("JP Z,nn", "out"), "INC HL", "out:", "RET"])
    setting = items_of([("SUB n", 1), "LD L,A", "RET"])
    idle = instruction("XOR n", 0)

    assert tidy([*kept[:3], idle, *kept[3:], *reading], ALL) == [
        *kept[:3],
        instruction("OR A"),
        *kept[3:],
        *reading,
    ], "a pause hands the flags on, so a test read after it should stay a test"
    assert tidy([*kept[:3], idle, *kept[3:], *setting], ALL) == [*kept, *setting], (
        "a pause reads no flag, so idle arithmetic before it should go when "
        "what follows the pause sets the flags afresh"
    )


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        pytest.param(
            ["word:", ("LD BC,nn", 7), "PUSH BC", ("CALL nn", "other"), "POP BC", ("LD BC,nn", 7), "LD A,C", "RET"],
            ["word:", ("LD BC,nn", 7), "PUSH BC", ("CALL nn", "other"), "POP BC", "LD A,C", "RET"],
            id="constant-saved-round-a-call",
        ),
        pytest.param(
            ["word:", ("LD BC,(nn)", "cell"), "PUSH BC", "INC BC", "POP DE", ("LD DE,(nn)", "cell"), "LD A,E", "RET"],
            ["word:", ("LD BC,(nn)", "cell"), "PUSH BC", "INC BC", "POP DE", "LD A,E", "RET"],
            id="cell-pushed-from-one-pair-and-popped-into-another",
        ),
    ],
)
def test_a_pair_popped_holds_what_was_pushed(lines, expected):
    assert tidied(lines) == expected, (
        "POP gives a pair what the matching PUSH put on the stack, and that "
        "should not be loaded again"
    )


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(
            ["word:", ("LD BC,(nn)", "cell"), "PUSH BC", ("CALL nn", "other"), "POP BC", ("LD BC,(nn)", "cell"), "LD A,C", "RET"],
            id="a-call-may-have-stored-in-the-cell",
        ),
        pytest.param(
            ["word:", ("LD BC,(nn)", "cell"), "PUSH BC", "LD (HL),E", "POP BC", ("LD BC,(nn)", "cell"), "LD A,C", "RET"],
            id="a-store-through-a-pointer-while-it-was-on-the-stack",
        ),
        pytest.param(
            ["word:", ("LD BC,nn", 7), "PUSH BC", "EX (SP),HL", "POP BC", ("LD BC,nn", 7), "LD A,C", "RET"],
            id="the-top-of-the-stack-was-exchanged",
        ),
        pytest.param(
            ["word:", ("LD BC,nn", 7), "PUSH BC", "in:", "POP BC", ("LD BC,nn", 7), "LD A,C", ("JP NZ,nn", "in"), "RET"],
            id="something-can-jump-in-between",
        ),
    ],
)
def test_a_pair_popped_is_loaded_when_the_stack_may_hold_something_else(lines):
    assert tidied(lines) == lines, (
        "what POP brings back is known only while nothing can have changed "
        "the cell or the top of the stack"
    )
