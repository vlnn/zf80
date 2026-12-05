"""Keeps a rewrite only when the code generated for it is estimated to run faster."""

from collections.abc import Iterator
from dataclasses import replace
from math import inf

from zf80.induction import exit_replacements, reductions
from zf80.ir import Function, Module
from zf80.lower import ENTRY
from zf80.optimize import tidied
from zf80.placement import placed, weighted_ticks


def tuned(module: Module) -> Module:
    functions = {
        name: _tuned(function, is_entry=name == ENTRY)
        for name, function in module.functions.items()
    }
    return replace(module, functions=functions)


def estimated_ticks(function: Function, is_entry: bool = True) -> float:
    allocation = placed(function, is_entry)
    return inf if allocation is None else weighted_ticks(allocation)


def _tuned(function: Function, is_entry: bool) -> Function:
    best, lowest = function, estimated_ticks(function, is_entry)
    while True:
        costs = [(estimated_ticks(v, is_entry), v) for v in _rewrites(best)]
        ticks, rewrite = min(costs, key=lambda cost: cost[0], default=(inf, best))
        if ticks >= lowest:
            return best
        best, lowest = rewrite, ticks


def _rewrites(function: Function) -> Iterator[Function]:
    for reduced in map(tidied, reductions(function)):
        yield reduced
        yield from map(tidied, exit_replacements(reduced))
    yield from map(tidied, exit_replacements(function))
