import re

from zf80.errors import CompileError
from zf80.lexer import Token, tokenize
from zf80.syntax import (
    Definition,
    Node,
    Number,
    Program,
    Signature,
    Times,
    WordRef,
)

RESERVED = frozenset({":", ";", "(", ")", "--", "times", "next"})
BLOCK_CLOSERS = frozenset({";", "next"})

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
    while tokens:
        definitions.append(_definition(tokens))
    return Program(tuple(definitions))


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
    if _literal_value(name.text) is not None:
        raise CompileError("a definition's name cannot be a number", name)
    if name.word in RESERVED:
        raise CompileError(f"a definition cannot be named '{name.text}'", name)
    return name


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
    nodes = []
    while (token := tokens.take_or_raise(unclosed)).word != closer:
        if token.word in BLOCK_CLOSERS:
            raise _misplaced_closer(token, unclosed)
        if token.word == "(":
            _skip_comment(tokens, token)
        else:
            nodes.append(_node(token, tokens))
    return tuple(nodes)


def _misplaced_closer(token: Token, unclosed: CompileError) -> CompileError:
    if token.word == "next":
        return CompileError("'NEXT' without a matching 'TIMES'", token)
    return unclosed


def _skip_comment(tokens: _Tokens, opening: Token) -> None:
    unclosed = CompileError("comment is not closed with ')'", opening)
    while tokens.take_or_raise(unclosed).word != ")":
        pass


def _node(token: Token, tokens: _Tokens) -> Node:
    if token.word == ":":
        raise CompileError("':' inside a definition; is a ';' missing?", token)
    if token.word == "times":
        unclosed = CompileError("'TIMES' is not closed with 'NEXT'", token)
        return Times(_body(tokens, "next", unclosed), token)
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
