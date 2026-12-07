from pathlib import Path

import pytest

from zf80.bench import kernel_cost
from zf80.compiler import compile_source
from zf80.harness import run_image
from zf80.x80cc_reference import KERNEL_FIGURES

KERNEL_DIRECTORY = Path(__file__).parent.parent / "kernels"
CHECKSUMS = {figure.name: figure.checksum for figure in KERNEL_FIGURES}
PORTED = sorted(KERNEL_DIRECTORY.glob("k_*.zf"))
INDEXED_STRUCT = (Path(__file__).parent / "indexed_struct.zf").read_text()


@pytest.mark.parametrize("path", PORTED, ids=lambda path: path.stem)
def test_ported_kernel_returns_the_x80cc_checksum(path):
    assembly = compile_source(path.read_text())

    run = run_image(assembly.image, assembly.org)

    assert run.registers.hl == CHECKSUMS[path.stem], (
        f"{path.stem} should return the checksum the x80cc build returns"
    )


def test_kernel_ports_exist():
    assert PORTED, "the kernels directory should hold at least one ported kernel"


def test_records_reached_by_an_index_return_what_the_stepped_port_returns():
    assembly = compile_source(INDEXED_STRUCT)

    run = run_image(assembly.image, assembly.org)

    assert run.registers.hl == CHECKSUMS["k_struct"], (
        "k_struct written with `i 5 * points +` should return the kernel's checksum"
    )


def test_records_reached_by_an_index_cost_about_what_a_stepped_pointer_does():
    stepped = kernel_cost((KERNEL_DIRECTORY / "k_struct.zf").read_text())

    indexed = kernel_cost(INDEXED_STRUCT)

    assert indexed.ticks <= 1.02 * stepped.ticks, (
        "an index times the record size should become the pointer the port "
        "steps by hand, within 2% of its T-states"
    )
