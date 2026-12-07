import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from zf80.compiler import DEFAULT_ORG, compile_source
from zf80.errors import CompileError
from zf80.harness import Ran, TickBudgetExceeded, executed
from zf80.instructions import WINDOW, Assembly
from zf80.labels import word_label
from zf80.levels import DEFAULT, LEVELS, Level
from zf80.machines import MACHINES, SPECTRUM_48K
from zf80.profile import report, word_costs
from zf80.racing import SETTINGS, raced
from zf80.snapshot import sna_snapshot, z80_snapshot

STACK_TOP = 0x0000
WRITERS = {"z80": z80_snapshot, "sna": sna_snapshot}
DEFAULT_FORMAT = "z80"


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    try:
        assembly = _compiled(arguments)
        costs = word_costs(assembly, _executed(assembly, arguments)) if arguments.profile else None
    except CompileError as error:
        separator = ":" if error.line else ": "
        return _fail(f"{error.file or arguments.source}{separator}{error}")
    except OSError as error:
        return _fail(f"{arguments.source}: {error.strerror}")
    except ValueError as error:
        return _fail(f"{arguments.source}: {error}")
    except TickBudgetExceeded as error:
        return _fail(f"{arguments.source}: cannot be measured, the {error}")
    _output_path(arguments).write_bytes(_snapshot(assembly, arguments))
    if arguments.map:
        arguments.map.write_text(_symbol_map(assembly))
    if assembly.moved:
        print(f"{arguments.source}: {_moved(assembly)}", file=sys.stderr)
    if costs is not None:
        print(report(costs))
    return 0


def _compiled(arguments: argparse.Namespace) -> Assembly:
    source = arguments.source.read_text()
    level = LEVELS[arguments.level]
    machine = MACHINES[arguments.machine]
    measured = None
    if arguments.tune:
        level, measured = _tuning(arguments, source)
    assembly = compile_source(
        source,
        org=arguments.org,
        level=level,
        measured=measured,
        machine=machine,
        path=arguments.source,
    )
    _snapshot(assembly, arguments)
    return assembly


def _executed(assembly: Assembly, arguments: argparse.Namespace) -> Ran:
    machine = MACHINES[arguments.machine]
    return executed(assembly.image, assembly.org, machine=machine, banks=assembly.banks)


def _tuning(arguments: argparse.Namespace, source: str) -> tuple[Level, dict[str, int]]:
    """The level and the counts to build with, from the file. If it does
    not exist yet the program is first run with a few global settings, and
    the counts of the fastest go there, with the settings if they are not
    the level's own."""
    file = arguments.tune
    level = LEVELS[arguments.level]
    if not file.exists():
        settings, counts = raced(
            source, level, MACHINES[arguments.machine], arguments.org, arguments.source
        )
        file.write_text(json.dumps(counts | ({SETTINGS: settings} if settings else {}), indent=2))
    recorded = json.loads(file.read_text())
    settings = recorded.pop(SETTINGS, {})
    return replace(level, **settings), recorded


def _symbol_map(assembly: Assembly) -> str:
    """Every symbol with its address, resident ones first; a symbol in a
    RAM page has the page before its address."""
    names = sorted(assembly.symbols, key=lambda name: (assembly.location(name), name))
    return "".join(f"{_place(assembly, name)} {name}\n" for name in names)


def _place(assembly: Assembly, name: str) -> str:
    address = f"{assembly.symbols[name]:04X}"
    return f"{assembly.pages[name]:02}:{address}" if name in assembly.pages else address


def _moved(assembly: Assembly) -> str:
    words = ", ".join(
        f"{name} (page {assembly.pages[word_label(name)]})" for name in assembly.moved
    )
    return f"moved to RAM pages to fit: {words}"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="zf80", description="Compile a zf80 program to a ZX Spectrum snapshot."
    )
    parser.add_argument("source", type=Path, help="zf80 source file")
    parser.add_argument("-o", "--output", type=Path, help="snapshot to write")
    parser.add_argument(
        "-O",
        dest="level",
        choices=sorted(LEVELS),
        default=DEFAULT.name,
        help="s for small code, 2 for the default, 3 for speed at any size",
    )
    parser.add_argument("--map", type=Path, help="write the address of every symbol here")
    parser.add_argument(
        "--profile",
        action="store_true",
        help="run the program and print each word's calls and T-states",
    )
    parser.add_argument(
        "--tune",
        type=Path,
        metavar="FILE",
        help="weigh blocks by how often they ran; counts are read from FILE, "
        "or measured and written to it if it does not exist, with the "
        "fastest of a few global settings the program was run with",
    )
    parser.add_argument(
        "--format",
        choices=sorted(WRITERS),
        help="snapshot format (default: from the output file's name, else z80)",
    )
    parser.add_argument(
        "--machine",
        choices=list(MACHINES),
        default=SPECTRUM_48K.name,
        help="machine to build for (default: %(default)s); the others have "
        "RAM pages that BANK can place words in",
    )
    parser.add_argument(
        "--org",
        type=lambda text: int(text, 0),
        default=DEFAULT_ORG,
        help="address of the image (default: %(default)#x)",
    )
    return parser


def _snapshot(assembly: Assembly, arguments: argparse.Namespace) -> bytes:
    machine = MACHINES[arguments.machine]
    return WRITERS[_format(arguments)](
        assembly.image,
        org=assembly.org,
        start=assembly.symbols["start"],
        stack_top=WINDOW if machine.is_paged else STACK_TOP,
        machine=machine,
        banks=assembly.banks,
    )


def _format(arguments: argparse.Namespace) -> str:
    """The format asked for, else the one the output file's name implies."""
    suffix = arguments.output.suffix[1:] if arguments.output else ""
    return arguments.format or (suffix if suffix in WRITERS else DEFAULT_FORMAT)


def _output_path(arguments: argparse.Namespace) -> Path:
    return arguments.output or arguments.source.with_suffix(f".{_format(arguments)}")


def _fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1
