import re
from collections.abc import Iterator
from dataclasses import dataclass

LINE_COMMENT = "\\"


@dataclass(frozen=True)
class Token:
    text: str
    line: int
    column: int

    @property
    def word(self) -> str:
        return self.text.lower()


def tokenize(source: str) -> list[Token]:
    return [
        token
        for number, line in enumerate(source.splitlines(), start=1)
        for token in _line_tokens(line, number)
    ]


def _line_tokens(line: str, number: int) -> Iterator[Token]:
    for match in re.finditer(r"\S+", line):
        if match.group() == LINE_COMMENT:
            return
        yield Token(match.group(), number, match.start() + 1)
