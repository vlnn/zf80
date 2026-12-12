from dataclasses import dataclass, field

from zf80.lexer import Token

NO_TOKEN = Token("", 0, 0)


def _position() -> Token:
    return field(default=NO_TOKEN, compare=False, repr=False)


@dataclass(frozen=True)
class Signature:
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]


@dataclass(frozen=True)
class Number:
    value: int
    token: Token = _position()


@dataclass(frozen=True)
class WordRef:
    name: str
    token: Token = _position()


@dataclass(frozen=True)
class Times:
    body: tuple["Node", ...]
    token: Token = _position()


@dataclass(frozen=True)
class Walk:
    body: tuple["Node", ...]
    token: Token = _position()


@dataclass(frozen=True)
class For:
    """first count FOR index … NEXT. `step` is what follows BY, a number or
    the name of a constant; without BY the index goes up by one."""

    index: str
    step: "Number | WordRef | None"
    body: tuple["Node", ...]
    token: Token = _position()


@dataclass(frozen=True)
class If:
    then_body: tuple["Node", ...]
    else_body: tuple["Node", ...]
    token: Token = _position()


@dataclass(frozen=True)
class Begin:
    """BEGIN body UNTIL, BEGIN body AGAIN, or BEGIN body WHILE rest REPEAT."""

    body: tuple["Node", ...]
    ends: str
    rest: tuple["Node", ...] = ()
    token: Token = _position()


@dataclass(frozen=True)
class Is:
    """word IS vector: from now on the vector leads to the word."""

    target: str
    vector: str
    token: Token = _position()


@dataclass(frozen=True)
class Paged:
    """n PAGED word: the word is run with RAM page n in the window, and
    the page that was there is put back afterwards."""

    word: str
    token: Token = _position()


@dataclass(frozen=True)
class Text:
    """A string written in a word: its characters and the zero byte after them."""

    content: bytes
    token: Token = _position()


@dataclass(frozen=True)
class Print:
    """." text": the string, handed to the word TYPE."""

    content: bytes
    token: Token = _position()


@dataclass(frozen=True)
class To:
    """TO value, or +TO value when `adding`: stores in the value, or adds to it."""

    value: str
    adding: bool
    token: Token = _position()


Node = Number | WordRef | Text | Print | Times | Walk | For | If | Begin | Is | To | Paged


@dataclass(frozen=True)
class Data:
    """`bank` is the RAM page the data is placed in, if it names one. The
    name of a `value` leaves the cell it holds where other data leaves its
    address."""

    name: str
    content: bytes
    token: Token = _position()
    bank: int | None = None
    value: bool = False


@dataclass(frozen=True)
class Definition:
    """`bank` is the RAM page the word is to be placed in, if it names one;
    `resident` says it must stay in memory that is always there; `window`
    is the page it wants in the window while it runs there; `inlining` is
    "inline" or "noinline" when the word says which it is to be; `module`
    is the module it was written in, whose names its body means first;
    `scopes` are the words whose subwords its body means before those,
    nearest first: itself if it has any, then each word it is written
    in."""

    name: str
    signature: Signature | None
    body: tuple[Node, ...]
    token: Token = _position()
    bank: int | None = None
    resident: bool = False
    window: int | None = None
    inlining: str | None = None
    module: str | None = None
    scopes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Vector:
    name: str
    signature: Signature
    token: Token = _position()


@dataclass(frozen=True)
class Program:
    definitions: tuple[Definition, ...]
    data: tuple[Data, ...] = ()
    vectors: tuple[Vector, ...] = ()
