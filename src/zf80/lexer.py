import re
from collections.abc import Iterator
from dataclasses import dataclass

LINE_COMMENT = "\\"
STRING_OR_WORD = re.compile(r'(?<!\S)[zZ]"\s(.*?)"(?!\S)|\S+')


@dataclass(frozen=True)
class Token:
    text: str
    line: int
    column: int
    string: str | None = None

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
    for match in STRING_OR_WORD.finditer(line):
        if match.group() == LINE_COMMENT:
            return
        yield Token(match.group(), number, match.start() + 1, match.group(1))
