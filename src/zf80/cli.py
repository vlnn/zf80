import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from zf80.compiler import DEFAULT_ORG, compile_source
from zf80.errors import CompileError
from zf80.levels import DEFAULT, LEVELS, Level
from zf80.snapshot import sna_snapshot, z80_snapshot

STACK_TOP = 0x0000
WRITERS = {"z80": z80_snapshot, "sna": sna_snapshot}
DEFAULT_FORMAT = "z80"


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    try:
        snapshot = _compiled_snapshot(
            arguments.source, arguments.org, LEVELS[arguments.level], _format(arguments)
        )
    except CompileError as error:
        separator = ":" if error.line else ": "
        return _fail(f"{arguments.source}{separator}{error}")
    except OSError as error:
        return _fail(f"{arguments.source}: {error.strerror}")
    except ValueError as error:
        return _fail(f"{arguments.source}: {error}")
    _output_path(arguments).write_bytes(snapshot)
    return 0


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
    parser.add_argument(
        "--format",
        choices=sorted(WRITERS),
        help="snapshot format (default: from the output file's name, else z80)",
    )
    parser.add_argument(
        "--org",
        type=lambda text: int(text, 0),
        default=DEFAULT_ORG,
        help="address of the image (default: %(default)#x)",
    )
    return parser


def _compiled_snapshot(source: Path, org: int, level: Level, format: str) -> bytes:
    assembly = compile_source(source.read_text(), org=org, level=level)
    return WRITERS[format](
        assembly.image,
        org=assembly.org,
        start=assembly.symbols["start"],
        stack_top=STACK_TOP,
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
