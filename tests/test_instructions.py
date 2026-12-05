import re

import pytest
import z80 as emulator

from zf80.harness import run_image
from zf80.instructions import (
    OPCODES,
    Address,
    Bank,
    Label,
    Operand,
    Space,
    assemble,
    instruction,
)

ORG = 0x8000
SCRATCH = 0x9000
RET_TICKS = OPCODES["RET"].ticks

NEEDS_SPECIAL_SETUP = {"RET", "HALT", "EX (SP),HL"} | {
    name for name in OPCODES if name.startswith(("PUSH", "POP"))
}
TRANSFERS_CONTROL = {name for name in OPCODES if name.startswith(("JP", "CALL"))}

OPERAND_SAMPLES = {Operand.NONE: None, Operand.BYTE: 0x12, Operand.WORD: SCRATCH}
PLACEHOLDERS = {Operand.NONE: "", Operand.BYTE: "n", Operand.WORD: "nn"}


def sample(mnemonic):
    return instruction(mnemonic, OPERAND_SAMPLES[OPCODES[mnemonic].operand])


def image_of(*items):
    return assemble(items, ORG).image


def ticks_of(*items):
    return run_image(image_of(*items, instruction("RET")), ORG).ticks - RET_TICKS


def disassemble(code, placeholder="nn"):
    decoded, size = emulator.Z80InstrBuilder().build_instr(ORG, code)
    text = repr(decoded)
    constants = [int(number) for number in re.findall(r"Const\((\d+)\)", text)]
    text = re.sub(r"At\(\(Const\(\d+\),\)\)", "(nn)", text)
    text = re.sub(r"At\(\((\w+),\)\)", r"(\1)", text)
    text = re.sub(r"Const\(\d+\)", placeholder, text)
    name, _, operands = text.partition("(")
    mnemonic = f"{name} {operands[:-1].replace(', ', ',')}".strip()
    mnemonic = mnemonic.replace("JP CF,", "JP C,")  # the carry condition, not register C
    mnemonic = mnemonic.replace("IReg", "I")
    if name == "IM":  # the mode is part of the instruction's name, not an operand
        return f"IM {constants.pop()}", size, constants
    return mnemonic, size, constants


@pytest.mark.parametrize("mnemonic", sorted(OPCODES))
def test_every_opcode_encodes_the_instruction_it_names(mnemonic):
    item = sample(mnemonic)
    expected_constants = [] if item.operand is None else [item.operand]

    decoded = disassemble(image_of(item), PLACEHOLDERS[OPCODES[mnemonic].operand])

    assert decoded == (mnemonic, OPCODES[mnemonic].size, expected_constants), (
        f"{mnemonic} should disassemble back to itself with its operand intact"
    )


@pytest.mark.parametrize(
    "mnemonic",
    sorted(set(OPCODES) - NEEDS_SPECIAL_SETUP - TRANSFERS_CONTROL),
)
def test_straight_line_opcodes_cost_their_listed_ticks(mnemonic):
    assert ticks_of(sample(mnemonic)) == OPCODES[mnemonic].ticks, (
        f"{mnemonic} should take the T-states the opcode table lists"
    )


@pytest.mark.parametrize(
    ("items", "mnemonics"),
    [
        *(
            pytest.param(
                (instruction(f"PUSH {pair}"), instruction(f"POP {pair}")),
                (f"PUSH {pair}", f"POP {pair}"),
                id=f"push-pop-{pair.lower()}",
            )
            for pair in ("BC", "DE", "HL")
        ),
        pytest.param(
            (instruction("JP nn", "next"), Label("next")),
            ("JP nn",),
            id="jp",
        ),
        pytest.param(
            (instruction("EX (SP),HL"), instruction("EX (SP),HL")),
            ("EX (SP),HL", "EX (SP),HL"),
            id="exchange-with-stack-top-twice",
        ),
        pytest.param(
            (
                instruction("LD HL,nn", 0),
                instruction("LD A,H"),
                instruction("OR L"),
                instruction("JP Z,nn", "next"),
                Label("next"),
                instruction("JP NZ,nn", "after"),
                Label("after"),
            ),
            ("LD HL,nn", "LD A,H", "OR L", "JP Z,nn", "JP NZ,nn"),
            id="conditional-jp-taken-and-not-taken",
        ),
        pytest.param(
            (
                instruction("CALL nn", "routine"),
                instruction("JP nn", "after"),
                Label("routine"),
                instruction("RET"),
                Label("after"),
            ),
            ("CALL nn", "JP nn", "RET"),
            id="call-ret",
        ),
    ],
)
def test_control_and_stack_opcodes_cost_their_listed_ticks(items, mnemonics):
    assert ticks_of(*items) == sum(OPCODES[m].ticks for m in mnemonics), (
        "the opcode table should list the T-states the emulator counts"
    )


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        pytest.param((), b"", id="nothing"),
        pytest.param((instruction("RET"),), b"\xc9", id="one-byte"),
        pytest.param(
            (instruction("LD HL,nn", 0x1234),),
            b"\x21\x34\x12",
            id="word-operand-is-little-endian",
        ),
        pytest.param(
            (instruction("LD DE,(nn)", 0x9000),),
            b"\xed\x5b\x00\x90",
            id="prefixed-opcode",
        ),
        pytest.param(
            (instruction("JP nn", "end"), instruction("NOP"), Label("end")),
            b"\xc3\x04\x80\x00",
            id="forward-label",
        ),
        pytest.param(
            (Label("top"), instruction("NOP"), instruction("JP nn", "top")),
            b"\x00\xc3\x00\x80",
            id="backward-label",
        ),
        pytest.param(
            (instruction("LD HL,(nn)", "cell"), Label("cell"), Space(2)),
            b"\x2a\x03\x80\x00\x00",
            id="space-is-zero-filled",
        ),
    ],
)
def test_assemble_encodes_items(items, expected):
    assert image_of(*items) == expected, (
        "assemble should encode instructions and resolve labels from org"
    )


def test_assemble_reports_symbol_addresses():
    assembly = assemble(
        (Label("start"), instruction("NOP"), Label("data"), Space(3), Label("end")),
        ORG,
    )

    assert assembly.symbols == {"start": ORG, "data": ORG + 1, "end": ORG + 4}, (
        "assemble should map every label to its absolute address"
    )


@pytest.mark.parametrize(
    ("build", "message"),
    [
        pytest.param(
            lambda: assemble((instruction("JP nn", "nowhere"),), ORG),
            "undefined label 'nowhere'",
            id="undefined-label",
        ),
        pytest.param(
            lambda: assemble((Label("twice"), Label("twice")), ORG),
            "label 'twice' is defined twice",
            id="duplicate-label",
        ),
        pytest.param(
            lambda: assemble((Space(2),), 0xFFFF),
            "does not fit",
            id="image-past-end-of-memory",
        ),
        pytest.param(
            lambda: instruction("RET", 1),
            "RET takes no operand",
            id="unexpected-operand",
        ),
        pytest.param(
            lambda: instruction("JP nn"),
            "JP nn needs an operand",
            id="missing-operand",
        ),
        pytest.param(
            lambda: instruction("LD HL,nn", 0x10000),
            "does not fit in 16 bits",
            id="operand-too-large",
        ),
        pytest.param(
            lambda: instruction("LD A,n", 256),
            "does not fit in 8 bits",
            id="byte-operand-too-large",
        ),
        pytest.param(
            lambda: instruction("LD A,n", "label"),
            "cannot take a label",
            id="label-as-byte-operand",
        ),
        pytest.param(
            lambda: instruction("FROB"),
            "unknown instruction 'FROB'",
            id="unknown-mnemonic",
        ),
    ],
)
def test_assembler_rejects_malformed_input(build, message):
    with pytest.raises(ValueError, match=re.escape(message)):
        build()


def test_an_address_item_assembles_to_where_its_label_is():
    image = image_of(Address("end"), instruction("NOP"), Label("end"))

    assert image == (ORG + 3).to_bytes(2, "little") + b"\x00", (
        "Address should take two bytes holding its label's address, low byte first"
    )


def test_an_address_item_needs_its_label_defined():
    with pytest.raises(ValueError, match="undefined label 'nowhere'"):
        image_of(Address("nowhere"))


def test_items_after_a_bank_go_into_that_page_from_the_window_start():
    assembly = assemble(
        [
            instruction("CALL nn", "far"),
            Bank(3),
            Label("far"),
            instruction("RET"),
            Bank(None),
            Label("back"),
            instruction("NOP"),
        ],
        ORG,
    )

    assert (assembly.image, assembly.banks, assembly.symbols) == (
        b"\xcd\x00\xc0\x00",
        {3: b"\xc9"},
        {"far": 0xC000, "back": ORG + 3},
    ), "a Bank item should send what follows to its page, addressed from #C000"


def test_a_bank_continues_where_its_page_left_off():
    assembly = assemble(
        [Bank(1), instruction("NOP"), Bank(4), Label("other"), instruction("RET"), Bank(1), Label("second"), instruction("RET")],
        ORG,
    )

    assert (assembly.banks, assembly.symbols) == (
        {1: b"\x00\xc9", 4: b"\xc9"},
        {"other": 0xC000, "second": 0xC001},
    ), "returning to a page should continue after what is already there"


def test_a_page_holds_no_more_than_the_window():
    with pytest.raises(ValueError, match="does not fit in RAM page 6"):
        assemble([Bank(6), Space(0x4001)], ORG)
