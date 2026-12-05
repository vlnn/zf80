from pathlib import Path

import pytest

from zf80.compiler import compile_source
from zf80.harness import run_image
from zf80.x80cc_reference import KERNEL_FIGURES

KERNEL_DIRECTORY = Path(__file__).parent.parent / "kernels"
CHECKSUMS = {figure.name: figure.checksum for figure in KERNEL_FIGURES}
PORTED = sorted(KERNEL_DIRECTORY.glob("k_*.zf"))


@pytest.mark.parametrize("path", PORTED, ids=lambda path: path.stem)
def test_ported_kernel_returns_the_x80cc_checksum(path):
    assembly = compile_source(path.read_text())

    run = run_image(assembly.image, assembly.org)

    assert run.registers.hl == CHECKSUMS[path.stem], (
        f"{path.stem} should return the checksum the x80cc build returns"
    )


def test_kernel_ports_exist():
    assert PORTED, "the kernels directory should hold at least one ported kernel"
