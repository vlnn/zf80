from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from zf80.banking import PagesFull, coldest_first, fitted, stack_room
from zf80.codegen import generate
from zf80.harness import executed
from zf80.instructions import (
    MEMORY_SIZE,
    WINDOW,
    Assembly,
    LayoutAssumptionBroken,
    assemble,
)
from zf80.ir import Jump, Module
from zf80.labels import INTERRUPT_HANDLER, block_label, word_label
from zf80.levels import DEFAULT, Level
from zf80.lower import lower
from zf80.machines import SPECTRUM_48K, Machine
from zf80.optimize import optimize
from zf80.parser import parse
from zf80.profile import block_counts
from zf80.stack import stack_need
from zf80.tuning import tuned

DEFAULT_ORG = 0x8000


def compile_source(
    source: str,
    org: int = DEFAULT_ORG,
    level: Level = DEFAULT,
    measured: Mapping[str, int] | None = None,
    machine: Machine = SPECTRUM_48K,
    path: Path | None = None,
) -> Assembly:
    """Compiles a program to an image. `measured`, from measured_block_counts,
    replaces the estimates of how often each block runs and each word is
    called. `path` is the file the source was read from, beside which the
    files it includes are looked for.

    On a machine with paged memory, what is always in memory has to end
    below the window with room left for the stack. If it does not, the least
    often called words are moved to RAM pages until it does.
    """
    lowered = lower(parse(source, path), machine)

    def finished(module: Module, trusting_layout: bool) -> Module:
        return tuned(module, level, measured, trusting_layout)

    build = _builder(lowered, org, level, machine, finished)
    return _fitting(lowered, build, machine, measured).assembly


def measured_block_counts(
    source: str,
    level: Level = DEFAULT,
    machine: Machine = SPECTRUM_48K,
    org: int = DEFAULT_ORG,
    path: Path | None = None,
) -> dict[str, int]:
    """Runs the program and counts how often each block is entered.

    The program is built without tuning, so the counts are for exactly the
    blocks that tuning will later weigh. It has to return for the run to end.
    If it needs words moved to RAM pages to fit, the calls of every word
    that may move are counted first, under the word's label, and decide
    which ones move.
    """
    lowered = lower(parse(source, path), machine)
    build = _builder(lowered, org, level, machine, lambda module, trusting_layout: module)
    calls = _calls_of_movable_words(lowered, build, machine)
    built = _fitting(lowered, build, machine, calls)
    counted = block_counts(built.assembly, _executed(built.assembly, machine))
    return counted | _counts_of_folded_blocks(built.module, counted) | calls


@dataclass(frozen=True)
class _Built:
    assembly: Assembly
    module: Module


_Builder = Callable[[tuple[str, ...]], _Built]


def _builder(
    lowered: Module,
    org: int,
    level: Level,
    machine: Machine,
    finished: Callable[[Module, bool], Module],
) -> _Builder:
    """Builds the program with the given words left to be placed in pages.

    The code may assume things of the layout that only assembling can
    confirm. When one of them fails, the program is built again without
    any such assumption.
    """

    def built(floating: tuple[str, ...]) -> _Built:
        optimized = optimize(replace(lowered, floating=floating), level)
        try:
            return assembled(finished(optimized, True))
        except LayoutAssumptionBroken:
            return assembled(finished(optimized, False))

    def assembled(module: Module) -> _Built:
        items = generate(module, level, machine)
        assembly = replace(
            assemble(items, org), moved=module.floating, stack_need=stack_need(items)
        )
        return _Built(assembly, module)

    return built


def _fitting(
    lowered: Module, build: _Builder, machine: Machine, measured: Mapping[str, int] | None
) -> _Built:
    def fits(built: _Built) -> bool:
        return _resident_end(built.assembly) <= _resident_limit(built.assembly, machine)

    if machine.is_paged:
        return fitted(coldest_first(lowered, measured), build, fits)
    whole = build(())
    if not fits(whole):
        raise ValueError(
            f"the program ends at {_resident_end(whole.assembly):#06x}, past the "
            f"interrupt jump at {machine.interrupt_jump:#06x} that SYNC and FRAMES need"
        )
    return whole


def _resident_end(assembly: Assembly) -> int:
    return assembly.org + len(assembly.image)


def _resident_limit(assembly: Assembly, machine: Machine) -> int:
    """Where what is always in memory has to end: below the stack's room
    on a paged machine, which is what the program's own calls need, and
    below the interrupt jump in a program that has the frame interrupt
    set up."""
    room = stack_room(assembly.stack_need)
    below_the_stack = WINDOW - room if machine.is_paged else MEMORY_SIZE
    if INTERRUPT_HANDLER in assembly.symbols:
        return min(below_the_stack, machine.interrupt_jump)
    return below_the_stack


def _leaves_the_window(built: _Built) -> bool:
    return _resident_end(built.assembly) <= WINDOW - stack_room(built.assembly.stack_need)


def _calls_of_movable_words(lowered: Module, build: _Builder, machine: Machine) -> dict[str, int]:
    """How often each word that may move was called, measured in a build
    with all of them in pages; nothing for a program that fits as it is."""
    if not machine.is_paged or _leaves_the_window(build(())):
        return {}
    try:
        assembly = build(coldest_first(lowered)).assembly
    except PagesFull:
        return {}
    ran = _executed(assembly, machine)
    labels = map(word_label, assembly.moved)
    return {label: ran.get(assembly.location(label), 0) for label in labels}


def _executed(assembly: Assembly, machine: Machine) -> dict[int, int]:
    return executed(assembly.image, assembly.org, machine=machine, banks=assembly.banks)


def _counts_of_folded_blocks(module: Module, counted: dict[str, int]) -> dict[str, int]:
    """A short block that only tests is folded into the jumps that reach it
    and has no address of its own. It runs as often as those jumps do."""
    arrivals: Counter[str] = Counter()
    for function in module.functions.values():
        for block in function.blocks:
            if isinstance(block.terminator, Jump):
                target = block_label(function.name, block.terminator.target)
                arrivals[target] += counted.get(block_label(function.name, block.name), 0)
    return {label: count for label, count in arrivals.items() if label not in counted}
