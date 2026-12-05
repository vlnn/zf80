import pytest

from zf80.levels import DEFAULT, FAST, SMALL
from zf80.placement import Estimate
from zf80.tuning import worth_most

NOW = Estimate(ticks=1000, size=100)


@pytest.mark.parametrize(
    ("rewrites", "ticks_per_byte", "expected"),
    [
        pytest.param([], 32, None, id="nothing-offered"),
        pytest.param([Estimate(1000, 90), Estimate(1100, 50)], 0, None, id="nothing-faster"),
        pytest.param([Estimate(900, 100), Estimate(800, 100)], 32, 1, id="fastest-of-those-no-longer"),
        pytest.param([Estimate(100, 140), Estimate(990, 99)], 0, 1, id="free-speed-before-bought-speed"),
        pytest.param([Estimate(500, 110), Estimate(400, 200)], 0, 0, id="most-saved-per-byte"),
        pytest.param([Estimate(680, 110)], 32, 0, id="just-worth-its-bytes"),
        pytest.param([Estimate(681, 110)], 32, None, id="just-not-worth-its-bytes"),
        pytest.param([Estimate(999, 500)], 0, 0, id="any-gain-at-rate-zero"),
        pytest.param([Estimate(600, 120), Estimate(700, 105)], 32, 1, id="the-cheaper-step-first"),
    ],
)
def test_worth_most_takes_free_speed_first_then_the_best_rate_that_is_high_enough(
    rewrites, ticks_per_byte, expected
):
    assert worth_most(NOW, rewrites, ticks_per_byte) == expected, (
        "a rewrite should be taken when it is faster and no longer, or when "
        "it saves at least the level's T-states for every byte it adds"
    )


def test_default_level_asks_more_of_a_longer_rewrite_than_the_fast_one():
    assert (SMALL.ticks_per_byte, DEFAULT.ticks_per_byte, FAST.ticks_per_byte) == (0, 32, 0), (
        "-O2 should want 32 T-states saved per byte added; -O3 takes any "
        "gain, and -Os has its growth cut off by its other limits"
    )
