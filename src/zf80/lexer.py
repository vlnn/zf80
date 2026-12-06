import re
from collections.abc import Iterator
from dataclasses import dataclass

LINE_COMMENT = "\\"
STRING_OR_WORD = re.compile(r'(?<!\S)(?:[zZ]|\.)"\s(.*?)"(?!\S)|\S+')
PRINTED = '."'


@dataclass(frozen=True)
class Token:
    text: str
    line: int
    column: int
    string: str | None = None
    file: str | None = None

    @property
    def word(self) -> str:
        return self.text.lower()

    @property
    def is_data(self) -> bool:
        """True for Z" text", a string that data can hold; ." text" is printed."""
        return self.string is not None and not self.text.startswith(PRINTED)


def tokenize(source: str, file: str | None = None) -> list[Token]:
    """`file` names an included file the source was read from."""
    return [
        token
        for number, line in enumerate(source.splitlines(), start=1)
        for token in _line_tokens(line, number, file)
    ]


def _line_tokens(line: str, number: int, file: str | None) -> Iterator[Token]:
    for match in STRING_OR_WORD.finditer(line):
        if match.group() == LINE_COMMENT:
            return
        yield Token(match.group(), number, match.start() + 1, match.group(1), file)
