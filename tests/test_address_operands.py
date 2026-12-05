import pytest

from zf80.addresses import Half, Offset
from zf80.instructions import (
    Bytes,
    Headroom,
    Label,
    LayoutAssumptionBroken,
    assemble,
    instruction,
)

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
