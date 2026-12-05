"""Keeps a rewrite only when the code generated for it is estimated to run faster."""

from collections.abc import Iterator
from dataclasses import replace
from math import inf

from zf80.induction import exit_replacements, reductions
from zf80.instructions import Instruction, Label
from zf80.ir import Function, Module
from zf80.labels import block_label
from zf80.lower import ENTRY
from zf80.optimize import tidied
from zf80.loops import loop_depths
from zf80.regalloc import LOOP_WEIGHT, allocate
from zf80.regcode import register_code


def tuned(module: Module) -> Module:
    functions = {
        name: _tuned(function, is_entry=name == ENTRY)
        for name, function in module.functions.items()
    }
    return replace(module, functions=functions)


def estimated_ticks(function: Function, is_entry: bool = True) -> float:
    """T-states of the generated code, each loop level counted eight times over."""
    allocation = allocate(function, is_entry)
    if allocation is None:
        return inf
    depths = {
        block_label(function.name, name): depth
        for name, depth in loop_depths(allocation.function).items()
    }
    depth, total = 0, 0
    for item in register_code(allocation):
        if isinstance(item, Label):
            depth = depths.get(item.name, depth)
        elif isinstance(item, Instruction):
            total += item.opcode.ticks * LOOP_WEIGHT**depth
    return total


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
