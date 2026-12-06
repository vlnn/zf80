import pytest

from zf80.effects import ALL, effect
from zf80.harness import run_image
from zf80.instructions import OPCODES, Operand, assemble, instruction

ORG = 0x8000
SCRATCH = 0x5000
STATE = {"A": 0x41, "B": 0x52, "C": 0x63, "D": 0x54, "E": 0x75, "H": 0x66, "L": 0x47}
OTHER_VALUE = 0x58
OPERANDS = {Operand.NONE: None, Operand.BYTE: 0x2D, Operand.WORD: SCRATCH}
LEAVES_THE_LINE = ("JP", "JR", "DJNZ", "CALL", "RET", "HALT")
USES_THE_STACK = ("PUSH", "POP", "EX (SP)")
STRAIGHT_LINE = sorted(
    mnemonic
    for mnemonic in OPCODES
    if not mnemonic.startswith(LEAVES_THE_LINE + USES_THE_STACK)
)


def pair(state, name):
    return state[name[0]] << 8 | state[name[1]]


def outcome(mnemonic, state):
    tested = instruction(mnemonic, OPERANDS[OPCODES[mnemonic].operand])
    setup = [
        instruction("LD A,n", state["A"]),
        *(instruction(f"LD {name},nn", pair(state, name)) for name in ("BC", "DE", "HL")),
    ]
    run = run_image(assemble([*setup, tested, instruction("RET")], ORG).image, ORG)
    registers = run.registers
    after = {
        "A": registers.a,
        "B": registers.bc >> 8,
        "C": registers.bc & 0xFF,
        "D": registers.de >> 8,
        "E": registers.de & 0xFF,
        "H": registers.hl >> 8,
        "L": registers.hl & 0xFF,
    }
    return after, (registers.f, run.memory[:ORG])


@pytest.mark.parametrize("mnemonic", STRAIGHT_LINE)
def test_effect_names_every_register_an_instruction_changes(mnemonic):
    after, _ = outcome(mnemonic, STATE)
    changed = {name for name in STATE if after[name] != STATE[name]}

    assert changed <= effect(mnemonic).writes, (
        f"effect should list every register {mnemonic} changes among its writes"
    )


@pytest.mark.parametrize("mnemonic", STRAIGHT_LINE)
def test_effect_names_every_register_an_instruction_depends_on(mnemonic):
    reads, writes = effect(mnemonic).reads, effect(mnemonic).writes
    after, rest = outcome(mnemonic, STATE)
    dependent = set()
    for name in ALL - reads:
        varied = STATE | {name: OTHER_VALUE}
        varied_after, varied_rest = outcome(mnemonic, varied)
        kept = varied if name not in writes else after
        others_agree = all(varied_after[q] == after[q] for q in STATE if q != name)
        if not (others_agree and varied_rest == rest and varied_after[name] == kept[name]):
            dependent.add(name)

    assert not dependent, (
        f"{mnemonic} should neither depend on nor keep a register its effect "
        "says it does not read or does overwrite"
    )


@pytest.mark.parametrize(
    ("mnemonic", "reads", "writes"),
    [
        pytest.param("PUSH BC", "BC", "", id="push-reads-its-pair"),
        pytest.param("POP DE", "", "DE", id="pop-writes-its-pair"),
        pytest.param("PUSH AF", "A", "", id="push-af-reads-a"),
        pytest.param("POP AF", "", "A", id="pop-af-writes-a"),
        pytest.param("EX (SP),HL", "HL", "HL", id="exchange-with-the-stack"),
        pytest.param("JP nn", "", "", id="jump-touches-nothing"),
        pytest.param("JP C,nn", "", "", id="condition-is-not-a-register"),
        pytest.param("JR NC,e", "", "", id="relative-jump-touches-nothing"),
        pytest.param("DJNZ e", "B", "B", id="djnz-counts-in-b"),
        pytest.param("CP n", "A", "", id="compare-keeps-a"),
        pytest.param("OR A", "A", "", id="or-with-itself-keeps-a"),
        pytest.param("LD (HL),E", "EHL", "", id="store-reads-address-and-value"),
        pytest.param("IN A,(C)", "BC", "A", id="port-read-takes-its-port-from-bc"),
        pytest.param("OUT (C),A", "ABC", "", id="port-write-changes-no-register"),
    ],
)
def test_effect_of_instructions_the_emulator_check_leaves_out(mnemonic, reads, writes):
    assert effect(mnemonic) == (frozenset(reads), frozenset(writes)), (
        f"{mnemonic} should read {reads or 'nothing'} and write {writes or 'nothing'}"
    )


@pytest.mark.parametrize("mnemonic", ["CALL nn", "RET", "RET NZ", "HALT"])
def test_effect_assumes_everything_where_control_leaves(mnemonic):
    assert effect(mnemonic) == (ALL, ALL), (
        f"{mnemonic} should count as reading and writing every register"
    )
