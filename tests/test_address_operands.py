import pytest

from zf80.addresses import Half, Offset
from zf80.codegen import generate
from zf80.compiler import compile_source
from zf80.harness import run_image
from zf80.instructions import (
    Bytes,
    Headroom,
    Instruction,
    Label,
    LayoutAssumptionBroken,
    assemble,
    instruction,
)
from zf80.lower import lower
from zf80.optimize import optimize
from zf80.parser import parse
from zf80.tuning import tuned

ORG = 0x8000
DATA = [Label("d"), Bytes(bytes(4))]


def assembled(*items, org=ORG):
    return assemble([*items, *DATA], org)


@pytest.mark.parametrize(
    ("operand", "expected"),
    [
        pytest.param("d", 0x8003, id="label"),
        pytest.param(Offset("d", 5), 0x8008, id="label-and-offset"),
        pytest.param(Offset("d", 0x400), 0x8403, id="offset-into-the-next-page"),
        pytest.param(Offset("d", 0x7FFD), 0x0000, id="wraps-at-the-top-of-memory"),
        pytest.param(Offset("d", -1), 0x8002, id="offset-back"),
    ],
)
def test_word_operand_may_be_a_label_with_an_offset(operand, expected):
    image = assembled(instruction("LD HL,nn", operand)).image

    assert int.from_bytes(image[1:3], "little") == expected, (
        "a label with an offset should assemble to the label's address plus the offset"
    )


@pytest.mark.parametrize(
    ("operand", "expected"),
    [
        pytest.param(Half("d", 0), 0x02, id="low-byte-of-a-label"),
        pytest.param(Half("d", 8), 0x80, id="high-byte-of-a-label"),
        pytest.param(Half(Offset("d", 0x400), 8), 0x84, id="high-byte-with-an-offset"),
        pytest.param(Half(Offset("d", 0xFE), 0), 0x00, id="low-byte-with-an-offset-that-carries"),
        pytest.param(Half(Offset("d", 0xFE), 8), 0x81, id="high-byte-takes-the-carry"),
    ],
)
def test_byte_operand_may_be_half_of_an_address(operand, expected):
    image = assembled(instruction("SUB n", operand)).image

    assert image[1] == expected, (
        "half of an address should assemble to that byte of where the label ends up"
    )


def test_a_whole_label_is_still_refused_as_a_byte_operand():
    with pytest.raises(ValueError, match="cannot take a label"):
        assembled(instruction("SUB n", "d"))


@pytest.mark.parametrize(
    ("org", "room", "fits"),
    [
        pytest.param(0x8000, 0x7FFF, True, id="just-enough"),
        pytest.param(0x8000, 0x8000, False, id="one-too-many"),
        pytest.param(0xFF00, 0x400, False, id="data-near-the-top"),
        pytest.param(0xFF00, 0x80, True, id="near-the-top-with-little-asked"),
    ],
)
def test_headroom_is_checked_once_the_label_has_its_address(org, room, fits):
    items = [Headroom("d", room), *DATA]
    if fits:
        assert assemble(items, org).symbols["d"] == org, (
            "an assumption that holds should add nothing to the image"
        )
    else:
        with pytest.raises(LayoutAssumptionBroken, match="'d'"):
            assemble(items, org)


ENDS_ON_AN_ADDRESS = (
    "create b 40 allot "
    ": main 0 b begin dup b 40 + u< while swap 1+ swap 3 + repeat drop ;"
)
SIGNED_AGAINST_AN_ADDRESS = (
    "create b 40 allot "
    ": main 0 b begin dup b 40 + < while swap 1+ swap 3 + repeat drop ;"
)


def code_of(source):
    module = tuned(optimize(lower(parse(source))))
    return [item for item in generate(module) if isinstance(item, Instruction)]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(ENDS_ON_AN_ADDRESS, id="unsigned"),
        pytest.param(SIGNED_AGAINST_AN_ADDRESS, id="signed"),
    ],
)
def test_comparison_with_an_address_needs_no_register_for_it(source):
    code = code_of(source)
    limit = Offset("data:b", 40)
    loaded = [i for i in code if i.operand == limit]
    halves = sorted(i.operand.shift for i in code if i.operand in (Half(limit, 0), Half(limit, 8)))

    assert (loaded, halves[:2], halves[-2:]) == ([], [0, 0], [8, 8]), (
        "an address compared against should be two byte operands of the "
        "subtraction, at the loop's entry and at its end, and never be "
        "loaded into a register pair"
    )


def test_loop_that_ends_on_an_address_still_counts_right():
    assembly = compile_source(ENDS_ON_AN_ADDRESS)

    assert run_image(assembly.image, assembly.org).word(assembly.symbols["slot:main.r0"]) == 14, (
        "stepping by 3 through 40 bytes takes 14 passes"
    )
