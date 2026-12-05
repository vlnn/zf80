import json
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from zf80.compiler import compile_source
from zf80.harness import Run, kernel_ticks, run_image
from zf80.instructions import Assembly
from zf80.labels import data_label

EMPTY_KERNEL = ": main ( -- n ) 0 ;"
KERNEL_PATTERN = "k_*.zf"
DATA_PREFIX = data_label("")


@dataclass(frozen=True)
class Cost:
    ticks: int
    size: int


def kernel_cost(source: str) -> Cost:
    (kernel_run, kernel_size), (empty_run, empty_size) = (
        _measured(source),
        _measured(EMPTY_KERNEL),
    )
    return Cost(kernel_ticks(kernel_run, empty_run), kernel_size - empty_size)


def directory_costs(directory: Path) -> dict[str, Cost]:
    return {
        path.stem: kernel_cost(path.read_text())
        for path in sorted(directory.glob(KERNEL_PATTERN))
    }


def main(argv: Sequence[str] | None = None) -> int:
    (directory,) = sys.argv[1:] if argv is None else argv
    costs = directory_costs(Path(directory))
    print(json.dumps({name: asdict(cost) for name, cost in costs.items()}, indent=2))
    return 0


def _measured(source: str) -> tuple[Run, int]:
    assembly = compile_source(source)
    return run_image(assembly.image, assembly.org), _code_size(assembly)


def _code_size(assembly: Assembly) -> int:
    end = assembly.org + len(assembly.image)
    data = [a for name, a in assembly.symbols.items() if name.startswith(DATA_PREFIX)]
    return min(data, default=end) - assembly.org


if __name__ == "__main__":
    sys.exit(main())
