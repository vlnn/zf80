import pytest

from zf80.banking import PagesFull, packed

CAPACITY = 100


@pytest.mark.parametrize(
    ("words", "sizes", "calls", "placed", "expected"),
    [
        pytest.param(
            ["a", "b"],
            {"a": 40, "b": 50},
            {},
            {},
            {"a": 0, "b": 0},
            id="all-in-the-first-page-while-it-has-room",
        ),
        pytest.param(
            ["a", "b", "c"],
            {"a": 60, "b": 60, "c": 30},
            {},
            {},
            {"a": 0, "b": 1, "c": 0},
            id="next-page-when-the-first-is-full-and-back-when-something-fits",
        ),
        pytest.param(
            ["a", "b", "c"],
            {"a": 60, "b": 60, "c": 30},
            {"c": {"b"}},
            {},
            {"a": 0, "b": 1, "c": 1},
            id="beside-the-word-it-calls",
        ),
        pytest.param(
            ["a", "b", "c"],
            {"a": 60, "b": 60, "c": 30},
            {"b": {"c"}},
            {},
            {"a": 0, "b": 1, "c": 1},
            id="beside-the-word-that-calls-it",
        ),
        pytest.param(
            ["a"],
            {"a": 20, "given": 90},
            {},
            {"given": 0},
            {"a": 1},
            id="words-placed-by-hand-take-their-room-first",
        ),
        pytest.param(
            ["a"],
            {"a": 20, "given": 50},
            {"a": {"given"}},
            {"given": 3},
            {"a": 3},
            id="beside-a-word-placed-by-hand-that-it-calls",
        ),
        pytest.param(
            ["a", "b"],
            {"a": 20, "b": 90, "given": 50},
            {"b": {"given"}},
            {"given": 3},
            {"a": 0, "b": 1},
            id="elsewhere-when-the-page-of-its-callee-is-full",
        ),
    ],
)
def test_packed_fills_pages_in_order_and_keeps_callers_with_callees(
    words, sizes, calls, placed, expected
):
    assert packed(words, sizes, calls, placed, pages=(0, 1, 3), capacity=CAPACITY) == expected, (
        "packed should give each word the page with room that holds most of "
        "the words it calls or is called by, else the first page with room"
    )


def test_packed_says_which_word_found_no_room():
    with pytest.raises(PagesFull, match="'b'"):
        packed(["a", "b"], {"a": 80, "b": 80}, {}, {}, pages=(0,), capacity=CAPACITY)


def test_packed_rejects_a_page_overfilled_by_hand():
    with pytest.raises(ValueError, match="RAM page 1 .* 120 bytes"):
        packed([], {"x": 70, "y": 50}, {}, {"x": 1, "y": 1}, pages=(0, 1), capacity=CAPACITY)
