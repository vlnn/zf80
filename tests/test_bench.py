import json
from pathlib import Path

import pytest

from zf80.bench import Cost, directory_costs, kernel_cost, main

KERNEL_DIRECTORY = Path(__file__).parent.parent / "kernels"
BASELINE = json.loads((KERNEL_DIRECTORY / "baseline.json").read_text())
PORTED = sorted(path.stem for path in KERNEL_DIRECTORY.glob("k_*.zf"))


def test_an_empty_kernel_costs_nothing():
    assert kernel_cost(": main ( -- n ) 0 ;") == Cost(ticks=0, size=0), (
        "kernel_cost should subtract everything an empty kernel also pays for"
    )


@pytest.mark.parametrize(
    ("smaller", "larger"),
    [
        pytest.param(
            ": main 0 10 times 1+ next ;",
            ": main 0 20 times 1+ next ;",
            id="more-iterations",
        ),
        pytest.param(
            ": main 0 10 times 1+ next ;",
            ": main 0 10 times 5 times 1+ next next ;",
            id="nested-loop",
        ),
    ],
)
def test_kernel_cost_grows_with_the_work_done(smaller, larger):
    assert kernel_cost(smaller).ticks < kernel_cost(larger).ticks, (
        "a kernel that does more should cost more T-states"
    )


def test_kernel_size_counts_code_but_not_declared_data():
    with_data = kernel_cost("create big 1000 allot : main ( -- n ) big drop 0 ;")

    assert with_data.size == 0, (
        "bytes reserved with ALLOT are data, not kernel code"
    )


def test_baseline_lists_exactly_the_ported_kernels():
    assert sorted(BASELINE) == PORTED, (
        "kernels/baseline.json should have one entry per kernels/k_*.zf"
    )


@pytest.mark.parametrize("kernel", PORTED)
def test_kernel_costs_match_the_recorded_baseline(kernel):
    measured = kernel_cost((KERNEL_DIRECTORY / f"{kernel}.zf").read_text())

    assert measured == Cost(**BASELINE[kernel]), (
        f"{kernel} changed cost; if intended, refresh the baseline with "
        "`uv run python -m zf80.bench kernels > kernels/baseline.json`"
    )


def test_directory_costs_measures_every_kernel_file(tmp_path):
    (tmp_path / "k_one.zf").write_text(": main 1 ;")
    (tmp_path / "k_two.zf").write_text(": main 1 2 + ;")
    (tmp_path / "notes.txt").write_text("not a kernel")

    assert sorted(directory_costs(tmp_path)) == ["k_one", "k_two"], (
        "directory_costs should measure each k_*.zf file and nothing else"
    )


def test_bench_command_prints_the_baseline_as_json(capsys):
    main([str(KERNEL_DIRECTORY)])

    assert json.loads(capsys.readouterr().out) == BASELINE, (
        "python -m zf80.bench should print what baseline.json records"
    )


def test_bench_command_reports_against_x80cc_when_asked(capsys):
    main([str(KERNEL_DIRECTORY), "--report"])
    lines = capsys.readouterr().out.splitlines()

    assert (lines[0].split()[:3], len(lines), lines[-2].startswith("suite within")) == (
        ["kernel", "T-states", "x80cc"],
        len(PORTED) + 4,
        True,
    ), "python -m zf80.bench DIR --report should print the par report for the kernels"


def test_bench_command_measures_at_the_level_asked_for(tmp_path, capsys):
    (tmp_path / "k_product.zf").write_text("create b 2 allot : main b c@ b 1+ c@ * ;")
    sizes = []
    for flag in ("-Os", "-O2"):
        main([str(tmp_path), flag])
        sizes.append(json.loads(capsys.readouterr().out)["k_product"]["size"])

    assert sizes[0] < sizes[1], (
        "python -m zf80.bench DIR -Os should measure the kernels compiled at -Os"
    )
