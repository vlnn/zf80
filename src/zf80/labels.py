from zf80.ir import Value

ENTRY_LABEL = "entry"
START_LABEL = "start"


def data_label(name: str) -> str:
    return f"data:{name}"


def word_label(name: str) -> str:
    return f"word:{name}"


def block_label(function: str, block: str) -> str:
    return f"block:{function}/{block}"


def value_slot(function: str, value: Value) -> str:
    return f"slot:{function}.v{value.id}"


def spill_slot(function: str, value: Value) -> str:
    return f"slot:{function}.s{value.id}"


def result_slot(function: str, index: int) -> str:
    return f"slot:{function}.r{index}"
