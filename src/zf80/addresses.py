"""Addresses that are only numbers once the image is laid out."""

from dataclasses import dataclass

BYTE_MASK = 0xFF


@dataclass(frozen=True)
class Offset:
    """Where a label is, moved by a number of bytes."""

    label: str
    by: int


Place = str | Offset


@dataclass(frozen=True)
class Half:
    """One byte of an address: the low one for a shift of 0, the high one
    for a shift of 8."""

    of: Place
    shift: int


def label_of(place: Place) -> str:
    return place if isinstance(place, str) else place.label


def offset_of(place: Place) -> int:
    return 0 if isinstance(place, str) else place.by


def moved(place: Place, by: int) -> Place:
    """The place `by` bytes further on; a plain label where that is no move."""
    total = offset_of(place) + by
    return Offset(label_of(place), total) if total else label_of(place)


def is_place(constant: object) -> bool:
    return isinstance(constant, str | Offset)


def half_of(constant: int | Place, shift: int) -> int | Half:
    """One byte of a constant, worked out now for a number and left to the
    assembler for an address."""
    if isinstance(constant, int):
        return constant >> shift & BYTE_MASK
    return Half(constant, shift)
