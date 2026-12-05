"""Par with x80cc as section 2.2 of the design defines it."""

from collections.abc import Iterable, Mapping
from typing import Protocol

from zf80.x80cc_reference import KERNEL_FIGURES, KernelFigure

SUITE_CEILING = 1.10
KERNEL_CEILING = 1.5
ROW = "{:10} {:9} {:9} {:6.2f} {:7} {:6}"
HEADING = "kernel      T-states     x80cc  ratio   bytes  x80cc"


class Measured(Protocol):
    ticks: int
    size: int


Costs = Mapping[str, Measured]


def suite_ratio(costs: Costs, figures: Iterable[KernelFigure] = KERNEL_FIGURES) -> float:
    figures = tuple(figures)
    measured = sum(costs[figure.name].ticks for figure in figures)
    return measured / sum(figure.ticks for figure in figures)


def over_the_ceiling(
    costs: Costs, figures: Iterable[KernelFigure] = KERNEL_FIGURES
) -> list[str]:
    return [
        figure.name
        for figure in figures
        if costs[figure.name].ticks > KERNEL_CEILING * figure.ticks
    ]


def report(costs: Costs, figures: Iterable[KernelFigure] = KERNEL_FIGURES) -> str:
    """Each kernel's T-states and bytes beside x80cc's, the totals, and whether
    the two conditions of par hold."""
    figures = tuple(sorted(figures, key=lambda figure: figure.name))
    rows = [_row(figure.name, costs[figure.name], figure) for figure in figures]
    return "\n".join([HEADING, *rows, _totals(costs, figures), *_verdict(costs, figures)])


def _row(name: str, cost: Measured, figure: KernelFigure) -> str:
    ratio = cost.ticks / figure.ticks
    return ROW.format(name, cost.ticks, figure.ticks, ratio, cost.size, figure.size)


def _totals(costs: Costs, figures: tuple[KernelFigure, ...]) -> str:
    measured = [costs[figure.name] for figure in figures]
    return ROW.format(
        "total",
        sum(cost.ticks for cost in measured),
        sum(figure.ticks for figure in figures),
        suite_ratio(costs, figures),
        sum(cost.size for cost in measured),
        sum(figure.size for figure in figures),
    )


def _verdict(costs: Costs, figures: tuple[KernelFigure, ...]) -> list[str]:
    ratio = suite_ratio(costs, figures)
    over = over_the_ceiling(costs, figures)
    return [
        f"suite within {SUITE_CEILING:.2f} of x80cc: "
        f"{'yes' if ratio <= SUITE_CEILING else 'no'} ({ratio:.3f})",
        f"every kernel within {KERNEL_CEILING:.2f}: "
        f"{'no (' + ', '.join(over) + ')' if over else 'yes'}",
    ]
