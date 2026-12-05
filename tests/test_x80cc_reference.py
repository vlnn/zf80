import pytest

from zf80.x80cc_reference import KERNEL_FIGURES, total_size, total_ticks


@pytest.mark.parametrize(
    ("total", "published"),
    [
        pytest.param(total_ticks, 1_304_861, id="ticks"),
        pytest.param(total_size, 1_318, id="size"),
    ],
)
def test_reference_totals_match_the_published_totals(total, published):
    assert total(KERNEL_FIGURES) == published, (
        "per-kernel figures should add up to the total x80cc publishes"
    )


def test_reference_covers_fifteen_distinct_kernels():
    names = {figure.name for figure in KERNEL_FIGURES}

    assert len(names) == len(KERNEL_FIGURES) == 15, (
        "the reference should list each of the 15 kernels exactly once"
    )


@pytest.mark.parametrize("figure", KERNEL_FIGURES, ids=lambda figure: figure.name)
def test_reference_checksums_fit_the_result_register(figure):
    assert 0 <= figure.checksum <= 0xFFFF, (
        "a kernel checksum should fit HL, where the kernel returns it"
    )
