import re

from zf80.ir import Value

ENTRY_LABEL = "entry"
START_LABEL = "start"
WORD_PREFIX = "word:"
UNSET_VECTOR = "vector unset"


def data_label(name: str) -> str:
    return f"data:{name}"


def word_label(name: str) -> str:
    return f"{WORD_PREFIX}{name}"


def word_named_by(label: object) -> str | None:
    """The word a label is the address of, if it is one."""
    if isinstance(label, str) and label.startswith(WORD_PREFIX):
        return label.removeprefix(WORD_PREFIX)
    return None


INTERRUPT_HANDLER = "interrupt handler"
FRAME_COUNTER = "frame counter"
PAGE_IN = "page in"
PAGE_NOW = "page now"
FAR_PREFIX = "far:"


def far_label(name: str) -> str:
    """Where a word placed in a RAM page is entered from outside that page."""
    return f"{FAR_PREFIX}{name}"


def vector_label(name: str) -> str:
    """Where a vector keeps the address it jumps to."""
    return f"vector:{name}"


def block_label(function: str, block: str) -> str:
    return f"block:{function}/{block}"


def value_slot(function: str, value: Value) -> str:
    return f"slot:{function}.v{value.id}"


def spill_slot(function: str, value: Value) -> str:
    return f"slot:{function}.s{value.id}"


SPILL_SLOT = re.compile(r"slot:.*\.s\d+")


def is_spill_slot(label: object) -> bool:
    """Whether the label is the slot of a spilled value, which only the
    word's own loads and stores of it reach."""
    return isinstance(label, str) and SPILL_SLOT.fullmatch(label) is not None


def result_slot(function: str, index: int) -> str:
    return f"slot:{function}.r{index}"


INLINED_PREFIX_END = re.compile(r"#\d+\.")


def inlined_prefix(word: str, number: int) -> str:
    """What the blocks of an inlined word are named with, so that code can
    be traced back to the word it was written in."""
    return f"{word}#{number}."


def word_written_in(
    function: str, block: str, helpers: frozenset[str] = frozenset()
) -> str:
    """The word whose source a block came from: the innermost inlined one
    that is not a helper, or the function itself."""
    *inlined, _ = INLINED_PREFIX_END.split(block)
    written = [word for word in inlined if word not in helpers]
    return written[-1] if written else function


SELDOM = ".seldom"
TIMING = ".takes-time"
PASSES_PER_ARRIVAL = 256


def seldom_label(function: str, block: str, number: int) -> str:
    """Marks code reached about once in 256 passes of what precedes it: the
    step of the outer of two nested 8-bit counts, or the comparison of high
    bytes after the low bytes were found equal."""
    return f"{block_label(function, block)}{SELDOM}{number}"


def is_seldom(label: str) -> bool:
    return SELDOM in label


def timing_label(number: int) -> str:
    """A label inside code that is there to take time. A jump to it stays
    even where it leads to the next instruction."""
    return f"pause{number}{TIMING}"


def is_timing(label: object) -> bool:
    return isinstance(label, str) and TIMING in label
