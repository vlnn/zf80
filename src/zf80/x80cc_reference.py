from collections.abc import Iterable
from dataclasses import dataclass

X80CC_VERSION = "0.11.0 (r2563)"
X80CC_FLAGS = ("-O2", "-fno-localise", "-fno-eval-loops")


@dataclass(frozen=True)
class KernelFigure:
    name: str
    ticks: int
    size: int
    checksum: int


KERNEL_FIGURES = (
    KernelFigure("k_sum", 6_227, 15, 0x4E84),
    KernelFigure("k_fill", 23_897, 37, 0x7F80),
    KernelFigure("k_bytes", 18_929, 75, 0x005A),
    KernelFigure("k_crc", 34_104, 81, 0x0000),
    KernelFigure("k_sort", 153_634, 193, 0x06A0),
    KernelFigure("k_sieve", 222_781, 97, 0x00AC),
    KernelFigure("k_string", 74_335, 103, 0x2310),
    KernelFigure("k_muldiv", 180_277, 47, 0xE5E1),
    KernelFigure("k_struct", 8_937, 135, 0xFF90),
    KernelFigure("k_calls", 24_637, 65, 0x27B6),
    KernelFigure("k_fib", 217_952, 30, 0x0262),
    KernelFigure("k_long", 53_777, 155, 0xB2E8),
    KernelFigure("k_memset", 39_119, 70, 0x0855),
    KernelFigure("k_columns", 152_088, 101, 0x1E00),
    KernelFigure("k_bits", 94_167, 114, 0xCD14),
)


def total_ticks(figures: Iterable[KernelFigure]) -> int:
    return sum(figure.ticks for figure in figures)


def total_size(figures: Iterable[KernelFigure]) -> int:
    return sum(figure.size for figure in figures)
