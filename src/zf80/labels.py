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


def vector_label(name: str) -> str:
    """Where a vector keeps the address it jumps to."""
    return f"vector:{name}"


def block_label(function: str, block: str) -> str:
    return f"block:{function}/{block}"


def value_slot(function: str, value: Value) -> str:
    return f"slot:{function}.v{value.id}"


def spill_slot(function: str, value: Value) -> str:
    return f"slot:{function}.s{value.id}"


def result_slot(function: str, index: int) -> str:
    return f"slot:{function}.r{index}"
