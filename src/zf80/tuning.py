"""Keeps a rewrite only when the code generated for it is estimated to run faster."""

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import replace
from math import inf

from zf80.induction import (
    bound_replacements,
    exit_replacements,
    reductions,
    scaled_reductions,
)
from zf80.ir import Function, Module
from zf80.labels import block_label, data_label
from zf80.levels import DEFAULT, Level
from zf80.lower import ENTRY
from zf80.optimize import tidied
from zf80.placement import Estimate, block_weights, estimate, placed
from zf80.reuse import reading_once, reading_one_cell_once, summed_once
from zf80.unrolling import odd_pass_first, repeatable, repeated, unrollable, unrolled


def tuned(
    module: Module,
    level: Level = DEFAULT,
    measured: Mapping[str, int] | None = None,
    trusting_layout: bool = True,
) -> Module:
    """`measured` maps block labels to how often each block ran; without it
    the pass counts are estimated from the loops. With `trusting_layout`
    off, no rewrite is tried that assumes where the data ends up."""
    extents = {data_label(name): len(content) for name, content in module.data.items()}
    functions = {
        name: _tuned(_weighed(function, measured), name == ENTRY, level, trusting_layout, extents)
        for name, function in module.functions.items()
    }
    return replace(module, functions=functions)


def _weighed(function: Function, measured: Mapping[str, int] | None) -> Function:
    if measured is None:
        return replace(function, passes=block_weights(function))
    counts = {
        block.name: measured.get(block_label(function.name, block.name), 0)
        for block in function.blocks
    }
    return replace(function, passes=counts)


def estimated_ticks(
    function: Function, is_entry: bool = True, level: Level = DEFAULT
) -> float:
    return _estimated(function, is_entry, level).ticks


def _estimated(function: Function, is_entry: bool, level: Level) -> Estimate:
    allocation = placed(function, is_entry, level)
    return Estimate(inf, 0) if allocation is None else estimate(allocation, level)


def _tuned(
    function: Function,
    is_entry: bool,
    level: Level,
    trusting_layout: bool = True,
    extents: Mapping[str, int] | None = None,
) -> Function:
    """`extents` gives the size of each piece of data by its label, which
    tells stores to one piece from fetches of another."""
    best, cost = function, _estimated(function, is_entry, level)
    while True:
        chosen = _first_that_pays(best, cost, is_entry, level, trusting_layout, extents or {})
        if chosen is None:
            return best
        cost, best = chosen


def _first_that_pays(
    function: Function,
    cost: Estimate,
    is_entry: bool,
    level: Level,
    trusting_layout: bool,
    extents: Mapping[str, int],
) -> tuple[Estimate, Function] | None:
    """The rewrite worth most among those of a loop, or, when none of
    those pays, among those that reuse every known cell or every repeated
    sum, or, when those do not pay either, among those that reuse one
    cell. Reuse holds values in registers, so the loops are given theirs
    first. Each kind is only built and placed when the one before it
    came to nothing, since placing a word is what a build spends its
    time on."""
    kinds = (
        _loop_rewrites(function, level.unroll_limit, trusting_layout),
        _reuse_rewrites(function, extents),
        map(tidied, reading_one_cell_once(function, extents)),
    )
    for rewrites in kinds:
        costs = [(_estimated(rewrite, is_entry, level), rewrite) for rewrite in rewrites]
        choice = worth_most(cost, [found for found, _ in costs], level.ticks_per_byte)
        if choice is not None:
            return costs[choice]
    return None


def _on_pointers(function: Function, trusting_layout: bool) -> Iterator[Function]:
    """The loops of `function` ended on a pointer instead of an index, less
    those that assume something of the layout when that is not to be trusted."""
    for rewrite in bound_replacements(function):
        if trusting_layout or rewrite.assumes == function.assumes:
            yield tidied(rewrite)


def worth_most(now: Estimate, rewrites: Sequence[Estimate], ticks_per_byte: int) -> int | None:
    """Which rewrite to take: one that is faster without being longer, the
    fastest such; else the one that saves most T-states per byte it adds,
    if that is at least `ticks_per_byte`. None when no rewrite qualifies."""

    def saved(rewrite: Estimate) -> float:
        return now.ticks - rewrite.ticks

    def grown(rewrite: Estimate) -> int:
        return rewrite.size - now.size

    def rate(index: int) -> tuple[float, float]:
        rewrite = rewrites[index]
        per_byte = saved(rewrite) / grown(rewrite) if grown(rewrite) > 0 else inf
        return per_byte, saved(rewrite)

    worthwhile = [
        index
        for index, rewrite in enumerate(rewrites)
        if saved(rewrite) > 0 and saved(rewrite) >= ticks_per_byte * grown(rewrite)
    ]
    return max(worthwhile, key=rate, default=None)


def _reuse_rewrites(function: Function, extents: Mapping[str, int]) -> Iterator[Function]:
    yield from map(tidied, filter(None, [reading_once(function, extents), summed_once(function)]))


def _loop_rewrites(
    function: Function, unroll_limit: int, trusting_layout: bool = True
) -> Iterator[Function]:
    for reduced in map(tidied, (*reductions(function), *scaled_reductions(function))):
        yield reduced
        yield from map(tidied, exit_replacements(reduced))
        yield from _on_pointers(reduced, trusting_layout)
    yield from map(tidied, exit_replacements(function))
    yield from _on_pointers(function, trusting_layout)
    for counted in unrollable(function, unroll_limit):
        yield tidied(unrolled(function, counted))
    for wanted in repeatable(function, unroll_limit):
        yield tidied(repeated(function, wanted))
    for header, with_a_pass_first in odd_pass_first(function, unroll_limit):
        yield from _in_rounds_after_a_pass(tidied(with_a_pass_first), header, unroll_limit)


def _in_rounds_after_a_pass(function: Function, header: str, unroll_limit: int) -> Iterator[Function]:
    """The loop under `header`, which had an odd count before its first
    pass was written out, run in rounds."""
    for wanted in repeatable(function, unroll_limit):
        if wanted.loop.header == header:
            yield tidied(repeated(function, wanted))
