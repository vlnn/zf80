import pytest

from zf80.lexer import Token, tokenize


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param("", [], id="empty"),
        pytest.param("   \n\t\n", [], id="only-whitespace"),
        pytest.param("dup", [Token("dup", 1, 1)], id="one-word"),
        pytest.param(
            ": sq  dup * ;",
            [
                Token(":", 1, 1),
                Token("sq", 1, 3),
                Token("dup", 1, 7),
                Token("*", 1, 11),
                Token(";", 1, 13),
            ],
            id="columns-count-from-one",
        ),
        pytest.param(
            "1\n  2\n",
            [Token("1", 1, 1), Token("2", 2, 3)],
            id="lines-count-from-one",
        ),
        pytest.param(
            "1 \\ the rest is ignored\n2",
            [Token("1", 1, 1), Token("2", 2, 1)],
            id="backslash-comment-runs-to-end-of-line",
        ),
        pytest.param(
            "a\\b",
            [Token("a\\b", 1, 1)],
            id="backslash-inside-a-word-is-not-a-comment",
        ),
    ],
)
def test_tokenize_splits_on_whitespace_and_tracks_positions(source, expected):
    assert tokenize(source) == expected, (
        "tokenize should yield whitespace-separated tokens with 1-based positions"
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param("DUP", "dup", id="upper"),
        pytest.param("Dup", "dup", id="mixed"),
        pytest.param("dup", "dup", id="lower"),
    ],
)
def test_token_word_ignores_case(text, expected):
    assert Token(text, 1, 1).word == expected, (
        "Token.word should fold case because zf80 words are case-insensitive"
    )
