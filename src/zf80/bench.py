import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from zf80.compiler import compile_source
from zf80.harness import Run, kernel_ticks, run_image
from zf80.instructions import Assembly
from zf80.labels import data_label
from zf80.levels import DEFAULT, LEVELS, Level
from zf80.par import report
from zf80.x80cc_reference import KERNEL_FIGURES

EMPTY_KERNEL = ": main ( -- n ) 0 ;"
KERNEL_PATTERN = "k_*.zf"
DATA_PREFIX = data_label("")


@dataclass(frozen=True)
class Cost:
    ticks: int
    size: int


def kernel_cost(source: str, level: Level = DEFAULT) -> Cost:
    (kernel_run, kernel_size), (empty_run, empty_size) = (
        _measured(source, level),
        _measured(EMPTY_KERNEL, level),
    )
    return Cost(kernel_ticks(kernel_run, empty_run), kernel_size - empty_size)


def directory_costs(directory: Path, level: Level = DEFAULT) -> dict[str, Cost]:
    return {
        path.stem: kernel_cost(path.read_text(), level)
        for path in sorted(directory.glob(KERNEL_PATTERN))
    }


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    costs = directory_costs(arguments.directory, LEVELS[arguments.level])
    if arguments.report:
        print(report(costs, [f for f in KERNEL_FIGURES if f.name in costs]))
    else:
        print(json.dumps({name: asdict(cost) for name, cost in costs.items()}, indent=2))
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m zf80.bench",
        description="Measure every k_*.zf kernel in a directory.",
    )
    parser.add_argument("directory", type=Path)
    parser.add_argument("-O", dest="level", choices=sorted(LEVELS), default=DEFAULT.name)
    parser.add_argument(
        "--report",
        action="store_true",
        help="print T-states and bytes beside x80cc's, and whether par holds",
    )
    return parser


def _measured(source: str, level: Level) -> tuple[Run, int]:
    assembly = compile_source(source, level=level)
    return run_image(assembly.image, assembly.org), _code_size(assembly)


def _code_size(assembly: Assembly) -> int:
    end = assembly.org + len(assembly.image)
    data = [a for name, a in assembly.symbols.items() if name.startswith(DATA_PREFIX)]
    return min(data, default=end) - assembly.org


if __name__ == "__main__":
    sys.exit(main())
