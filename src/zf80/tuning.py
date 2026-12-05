"""Keeps a rewrite only when the code generated for it is estimated to run faster."""

from collections.abc import Iterator, Mapping
from dataclasses import replace
from math import inf

from zf80.induction import exit_replacements, reductions
from zf80.ir import Function, Module
from zf80.labels import block_label
from zf80.levels import DEFAULT, Level
from zf80.lower import ENTRY
from zf80.optimize import tidied
from zf80.placement import block_weights, placed, weighted_ticks
from zf80.unrolling import unrollable, unrolled


def tuned(
    module: Module, level: Level = DEFAULT, measured: Mapping[str, int] | None = None
) -> Module:
    """`measured` maps block labels to how often each block ran; without it
    the pass counts are estimated from the loops."""
    functions = {
        name: _tuned(_weighed(function, measured), name == ENTRY, level)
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
    allocation = placed(function, is_entry, level)
    return inf if allocation is None else weighted_ticks(allocation, level)


def _tuned(function: Function, is_entry: bool, level: Level) -> Function:
    best, lowest = function, estimated_ticks(function, is_entry, level)
    while True:
        rewrites = _rewrites(best, level.unroll_limit)
        costs = [(estimated_ticks(v, is_entry, level), v) for v in rewrites]
        ticks, rewrite = min(costs, key=lambda cost: cost[0], default=(inf, best))
        if ticks >= lowest:
            return best
        best, lowest = rewrite, ticks


def _rewrites(function: Function, unroll_limit: int) -> Iterator[Function]:
    for reduced in map(tidied, reductions(function)):
        yield reduced
        yield from map(tidied, exit_replacements(reduced))
    yield from map(tidied, exit_replacements(function))
    for counted in unrollable(function, unroll_limit):
        yield tidied(unrolled(function, counted))
