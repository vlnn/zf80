from collections import Counter
from collections.abc import Mapping

from zf80.codegen import generate
from zf80.harness import executed
from zf80.instructions import WINDOW, Assembly, assemble
from zf80.ir import Jump, Module
from zf80.labels import block_label
from zf80.levels import DEFAULT, Level
from zf80.lower import lower
from zf80.machines import SPECTRUM_48K, Machine
from zf80.optimize import optimize
from zf80.parser import parse
from zf80.profile import block_counts
from zf80.tuning import tuned

DEFAULT_ORG = 0x8000


def compile_source(
    source: str,
    org: int = DEFAULT_ORG,
    level: Level = DEFAULT,
    measured: Mapping[str, int] | None = None,
    machine: Machine = SPECTRUM_48K,
) -> Assembly:
    """Compiles a program to an image. `measured`, from measured_block_counts,
    replaces the tuner's estimate of how often each block runs."""
    module = tuned(optimize(lower(parse(source), machine), level), level, measured)
    assembly = assemble(generate(module, level, machine), org)
    if machine.is_paged and org + len(assembly.image) > WINDOW:
        raise ValueError(
            f"image of {len(assembly.image)} bytes at {org:#06x} does not fit below "
            "the paged window; place words in RAM pages with BANK"
        )
    return assembly


def measured_block_counts(
    source: str, level: Level = DEFAULT, machine: Machine = SPECTRUM_48K
) -> dict[str, int]:
    """Runs the program and counts how often each block is entered.

    The program is built without tuning, so the counts are for exactly the
    blocks that tuning will later weigh. It has to return for the run to end.
    """
    module = optimize(lower(parse(source), machine), level)
    if module.banks:
        raise ValueError("a program with words placed in RAM pages cannot be measured yet")
    assembly = assemble(generate(module, level), DEFAULT_ORG)
    counted = block_counts(assembly, executed(assembly.image, assembly.org))
    return counted | _counts_of_folded_blocks(module, counted)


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
