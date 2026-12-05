import re

from zf80.errors import CompileError
from zf80.lexer import Token, tokenize
from zf80.syntax import (
    Begin,
    Data,
    Definition,
    If,
    Node,
    Number,
    Program,
    Signature,
    Times,
    Walk,
    WordRef,
)

RESERVED = frozenset(
    {
        ":", ";", "(", ")", "--",
        "times", "walk", "next", "if", "else", "then", "create", "allot",
        "begin", "until", "again", "while", "repeat", "c,", ",",
    }
)
LOOPS = {"times": Times, "walk": Walk}
BLOCK_CLOSERS = frozenset(
    {";", "next", "else", "then", "until", "again", "while", "repeat"}
)
DATA_WORDS = {"allot": lambda n: bytes(n), "c,": lambda n: bytes([n & 0xFF]), ",": lambda n: n.to_bytes(2, "little")}

DECIMAL = re.compile(r"-?[0-9]+")
PREFIXED = {"$": (re.compile(r"\$[0-9a-fA-F]+"), 16), "%": (re.compile(r"%[01]+"), 2)}

MIN_CELL = -0x8000
MAX_CELL = 0xFFFF


class _Tokens:
    def __init__(self, tokens: list[Token]) -> None:
        self._tokens = tokens
        self._index = 0

    def __bool__(self) -> bool:
        return self._index < len(self._tokens)

    def next_is(self, word: str) -> bool:
        return bool(self) and self._tokens[self._index].word == word

    def next_is_number(self) -> bool:
        return bool(self) and _literal_value(self._tokens[self._index].text) is not None

    def next_is_string(self) -> bool:
        return bool(self) and self._tokens[self._index].string is not None

    def take(self) -> Token:
        token = self._tokens[self._index]
        self._index += 1
        return token

    def take_or_raise(self, error: CompileError) -> Token:
        if not self:
            raise error
        return self.take()


def parse(source: str) -> Program:
    tokens = _Tokens(tokenize(source))
    definitions = []
    data = []
    while tokens:
        if tokens.next_is("create"):
            data.append(_data(tokens))
        else:
            definitions.append(_definition(tokens))
    return Program(tuple(definitions), tuple(data))


def _data(tokens: _Tokens) -> Data:
    create = tokens.take()
    name = tokens.take_or_raise(CompileError("CREATE needs a name", create))
    _check_name(name)
    content = b""
    while tokens.next_is_number() or tokens.next_is_string():
        item = tokens.take()
        if item.string is not None:
            content += item.string.encode("latin-1") + b"\0"
            continue
        expected = CompileError("expected ALLOT, C, or , after a number", item)
        word = tokens.take_or_raise(expected)
        if word.word not in DATA_WORDS:
            raise CompileError("expected ALLOT, C, or , after a number", word)
        content += DATA_WORDS[word.word](_as_cell(_literal_value(item.text), item))
    return Data(name.word, content, name)


def _definition(tokens: _Tokens) -> Definition:
    colon = tokens.take()
    if colon.word != ":":
        raise CompileError(
            f"expected ':' to start a definition, found '{colon.text}'", colon
        )
    name = _definition_name(tokens, colon)
    signature = _signature(tokens) if tokens.next_is("(") else None
    unclosed = CompileError(
        f"definition of '{name.text}' is not closed with ';'", colon
    )
    return Definition(name.word, signature, _body(tokens, ";", unclosed), name)


def _definition_name(tokens: _Tokens, colon: Token) -> Token:
    name = tokens.take_or_raise(CompileError("definition needs a name", colon))
    _check_name(name)
    return name


def _check_name(name: Token) -> None:
    if _literal_value(name.text) is not None:
        raise CompileError("a name cannot be a number", name)
    if name.word in RESERVED:
        raise CompileError(f"'{name.text}' cannot be used as a name", name)


def _signature(tokens: _Tokens) -> Signature:
    opening = tokens.take()
    unclosed = CompileError("signature is not closed with ')'", opening)
    inputs = _names_until(tokens, "--", unclosed, opening)
    outputs = _names_until(tokens, ")", unclosed, opening)
    return Signature(inputs, outputs)


def _names_until(
    tokens: _Tokens, closer: str, unclosed: CompileError, opening: Token
) -> tuple[str, ...]:
    names = []
    while (token := tokens.take_or_raise(unclosed)).word != closer:
        if token.word == ")":
            raise CompileError(
                "signature needs '--' between inputs and outputs", opening
            )
        names.append(token.word)
    return tuple(names)


def _body(tokens: _Tokens, closer: str, unclosed: CompileError) -> tuple[Node, ...]:
    return _body_until(tokens, (closer,), unclosed)[0]


def _body_until(
    tokens: _Tokens, closers: tuple[str, ...], unclosed: CompileError
) -> tuple[tuple[Node, ...], str]:
    nodes = []
    while (token := tokens.take_or_raise(unclosed)).word not in closers:
        if token.word in BLOCK_CLOSERS:
            raise _misplaced_closer(token, unclosed)
        if token.word == "(":
            _skip_comment(tokens, token)
        else:
            nodes.append(_node(token, tokens))
    return tuple(nodes), token.word


def _misplaced_closer(token: Token, unclosed: CompileError) -> CompileError:
    if token.word == "next":
        return CompileError("'NEXT' without a matching 'TIMES' or 'WALK'", token)
    if token.word in ("else", "then"):
        return CompileError(f"'{token.word.upper()}' without a matching 'IF'", token)
    if token.word in ("until", "again", "while", "repeat"):
        return CompileError(
            f"'{token.word.upper()}' without a matching 'BEGIN'", token
        )
    return unclosed


def _skip_comment(tokens: _Tokens, opening: Token) -> None:
    unclosed = CompileError("comment is not closed with ')'", opening)
    while tokens.take_or_raise(unclosed).word != ")":
        pass


def _node(token: Token, tokens: _Tokens) -> Node:
    if token.word == ":":
        raise CompileError("':' inside a definition; is a ';' missing?", token)
    if token.word in LOOPS:
        unclosed = CompileError(
            f"'{token.word.upper()}' is not closed with 'NEXT'", token
        )
        return LOOPS[token.word](_body(tokens, "next", unclosed), token)
    if token.word == "begin":
        unclosed = CompileError("'BEGIN' is not closed", token)
        body, ends = _body_until(tokens, ("until", "again", "while"), unclosed)
        rest = _body(tokens, "repeat", unclosed) if ends == "while" else ()
        return Begin(body, ends, rest, token)
    if token.word == "if":
        unclosed = CompileError("'IF' is not closed with 'THEN'", token)
        then_body, closer = _body_until(tokens, ("else", "then"), unclosed)
        else_body = _body(tokens, "then", unclosed) if closer == "else" else ()
        return If(then_body, else_body, token)
    value = _literal_value(token.text)
    if value is None:
        return WordRef(token.word, token)
    return Number(_as_cell(value, token), token)


def _as_cell(value: int, token: Token) -> int:
    if not MIN_CELL <= value <= MAX_CELL:
        raise CompileError(f"{token.text} does not fit in 16 bits", token)
    return value & MAX_CELL


def _literal_value(text: str) -> int | None:
    if len(text) == 3 and text[0] == text[2] == "'":
        return ord(text[1])
    if DECIMAL.fullmatch(text):
        return int(text)
    pattern, base = PREFIXED.get(text[0], (None, 0))
    if pattern and pattern.fullmatch(text):
        return int(text[1:], base)
    return None
