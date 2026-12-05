import json
from pathlib import Path

import pytest

from zf80.bench import Cost
from zf80.par import KERNEL_CEILING, SUITE_CEILING, over_the_ceiling, report, suite_ratio
from zf80.x80cc_reference import KERNEL_FIGURES, KernelFigure

KERNEL_DIRECTORY = Path(__file__).parent.parent / "kernels"
BASELINE = {
    name: Cost(**cost)
    for name, cost in json.loads((KERNEL_DIRECTORY / "baseline.json").read_text()).items()
}
FIGURES = (KernelFigure("k_one", 1000, 10, 0), KernelFigure("k_two", 3000, 30, 0))


def costs(one, two):
    return {"k_one": Cost(one, 11), "k_two": Cost(two, 29)}


def test_every_x80cc_kernel_is_ported():
    assert sorted(BASELINE) == sorted(figure.name for figure in KERNEL_FIGURES), (
        "par is defined over all of x80cc's kernels, so each needs a zf80 port"
    )


def test_suite_costs_no_more_than_a_tenth_over_x80cc():
    assert suite_ratio(BASELINE) <= SUITE_CEILING, (
        "the kernels together should cost at most 1.10 times x80cc's total "
        "(DESIGN.md, section 2.2)"
    )


def test_no_kernel_costs_more_than_half_again_what_x80cc_does():
    assert over_the_ceiling(BASELINE) == [], (
        "no single kernel should cost more than 1.5 times its x80cc figure "
        "(DESIGN.md, section 2.2)"
    )


@pytest.mark.parametrize(
    ("measured", "expected"),
    [
        pytest.param(costs(1000, 3000), 1.0, id="equal"),
        pytest.param(costs(2000, 3000), 1.25, id="one-kernel-dearer"),
        pytest.param(costs(500, 1500), 0.5, id="half"),
    ],
)
def test_suite_ratio_compares_totals_not_an_average_of_ratios(measured, expected):
    assert suite_ratio(measured, FIGURES) == expected, (
        "suite_ratio should divide the summed T-states by x80cc's summed T-states"
    )


@pytest.mark.parametrize(
    ("measured", "expected"),
    [
        pytest.param(costs(1500, 4500), [], id="exactly-at-the-ceiling"),
        pytest.param(costs(1501, 3000), ["k_one"], id="one-over"),
        pytest.param(costs(1600, 4600), ["k_one", "k_two"], id="both-over"),
    ],
)
def test_over_the_ceiling_names_each_kernel_past_one_and_a_half(measured, expected):
    assert over_the_ceiling(measured, FIGURES) == expected, (
        "over_the_ceiling should list the kernels costing more than 1.5 times x80cc"
    )


def test_ceilings_are_the_ones_the_design_sets():
    assert (SUITE_CEILING, KERNEL_CEILING) == (1.10, 1.5), (
        "par is the suite within 10% and every kernel within 1.5 times"
    )


def test_report_puts_size_next_to_speed_and_ends_with_the_verdict():
    lines = report(costs(2000, 3000), FIGURES).splitlines()

    assert lines == [
        "kernel      T-states     x80cc  ratio   bytes  x80cc",
        "k_one           2000      1000   2.00      11     10",
        "k_two           3000      3000   1.00      29     30",
        "total           5000      4000   1.25      40     40",
        "suite within 1.10 of x80cc: no (1.250)",
        "every kernel within 1.50: no (k_one)",
    ], "report should list each kernel's T-states and bytes beside x80cc's, then the totals and the gate"


def test_report_says_yes_when_both_conditions_hold():
    lines = report(costs(1000, 3000), FIGURES).splitlines()

    assert lines[-2:] == [
        "suite within 1.10 of x80cc: yes (1.000)",
        "every kernel within 1.50: yes",
    ], "report should end with a yes for each par condition that holds"
