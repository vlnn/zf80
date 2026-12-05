"""Where a program spends its T-states, word by word and block by block."""

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from zf80.instructions import Assembly
from zf80.labels import FAR_PREFIX, PAGE_IN, WORD_PREFIX, word_written_in
from zf80.lower import prelude_words

BLOCK_PREFIX = "block:"
STARTUP = "(startup)"
PAGING = "(paging)"
ROW = "{:24} {:>8} {:>10} {:>6}"


@dataclass(frozen=True)
class WordCost:
    """`calls` is None for a word that was inlined everywhere."""

    name: str
    calls: int | None
    ticks: int


def block_counts(assembly: Assembly, executed: Mapping[int, int]) -> dict[str, int]:
    """How often each block's first instruction ran."""
    return {
        name: executed.get(assembly.location(name), 0)
        for name in assembly.symbols
        if name.startswith(BLOCK_PREFIX)
    }


def word_costs(assembly: Assembly, executed: Mapping[int, int]) -> list[WordCost]:
    """T-states by the word each instruction was written in, dearest first."""
    owners = _owners(assembly)
    ticks: Counter[str] = Counter()
    for address, count in executed.items():
        ticks[owners[address]] += count * assembly.timing[address]
    entered = {
        name.removeprefix(WORD_PREFIX): executed.get(assembly.location(name), 0)
        for name in assembly.symbols
        if name.startswith(WORD_PREFIX) and "." not in name.removeprefix(WORD_PREFIX)
    }
    costs = [WordCost(name, entered.get(name), spent) for name, spent in ticks.items()]
    return sorted(costs, key=lambda cost: (-cost.ticks, cost.name))


def _owners(assembly: Assembly) -> dict[int, str]:
    """The word each instruction belongs to: the one named by the nearest
    word or block label at or before it. Entries to words in pages and the
    routine that changes pages count as paging."""
    labels = sorted(
        (assembly.location(name), _owner(name))
        for name in assembly.symbols
        if _owner(name) is not None
    )
    owners: dict[int, str] = {}
    current, upcoming = STARTUP, iter(labels)
    following = next(upcoming, None)
    for address in sorted(assembly.timing):
        while following is not None and following[0] <= address:
            current = following[1]
            following = next(upcoming, None)
        owners[address] = current
    return owners


def _owner(label: str) -> str | None:
    if label.startswith(BLOCK_PREFIX):
        function, _, block = label.removeprefix(BLOCK_PREFIX).partition("/")
        return word_written_in(function, block, prelude_words())
    if label.startswith(WORD_PREFIX):
        return label.removeprefix(WORD_PREFIX).partition(".")[0]
    if label.startswith(FAR_PREFIX) or label == PAGE_IN:
        return PAGING
    return None


def report(costs: Iterable[WordCost]) -> str:
    costs = list(costs)
    total = sum(cost.ticks for cost in costs) or 1
    rows = [
        ROW.format(
            cost.name,
            "-" if cost.calls is None else cost.calls,
            cost.ticks,
            f"{100 * cost.ticks / total:.1f}%",
        )
        for cost in costs
    ]
    return "\n".join([ROW.format("word", "calls", "T-states", "share"), *rows])
