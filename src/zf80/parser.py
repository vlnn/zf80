import re
from collections import ChainMap
from collections.abc import Collection, Iterator, MutableMapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from zf80.errors import CompileError
from zf80.lexer import Token, tokenize
from zf80.syntax import (
    Begin,
    Data,
    Definition,
    For,
    If,
    Is,
    Node,
    Number,
    Paged,
    Print,
    Program,
    Signature,
    Text,
    Times,
    To,
    Vector,
    Walk,
    WordRef,
)

RESERVED = frozenset(
    {
        ":", ";", "(", ")", "--",
        "times", "walk", "next", "if", "else", "then", "create", "allot",
        "begin", "until", "again", "while", "repeat", "c,", ",",
        "constant", "variable", "vector", "is", "bank", "resident", "window", "paged",
        "inline", "noinline", "value", "to", "+to", "for", "by", "bytes:", "cells:",
        "module", "end", "include", "public:",
    }
)
CELL_SIZE = 2
CONSTANT_EXPECTED = "expected CONSTANT or VALUE after a number outside a definition"
STORES_IN_A_VALUE = ("to", "+to")
NAMES_A_NUMBER = ("constant", "value")
LIBRARY = Path(__file__).parent / "lib"
PUBLIC_OUTSIDE = "PUBLIC: belongs inside a module"
SUBWORD_MISPLACED = "':' inside IF or a loop; a subword is defined straight in a word's body"
ENDS_A_DEFINITION_EARLY = ("module", "end", "include")
_Attributes = tuple[int | None, bool, int | None, str | None]
BLOCK_ITEM_SIZES = {"bytes:": 1, "cells:": CELL_SIZE}
LEAST_NEGATIVE_BYTE = 0xFF80
LOOPS = {"times": Times, "walk": Walk}
BLOCK_CLOSERS = frozenset(
    {";", "next", "else", "then", "until", "again", "while", "repeat"}
)
PLACEMENTS = ("bank", "resident", "window")
INLININGS = ("inline", "noinline")
DATA_WORDS = {"allot": lambda n: bytes(n), "c,": lambda n: bytes([n & 0xFF]), ",": lambda n: n.to_bytes(2, "little")}

DECIMAL = re.compile(r"-?[0-9]+")
HEX = (re.compile(r"[#$][0-9a-fA-F]+"), 16)
PREFIXED = {"#": HEX, "$": HEX, "%": (re.compile(r"%[01]+"), 2)}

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

    def next_is_one_of(self, words: Collection[str]) -> bool:
        return bool(self) and self._tokens[self._index].word in words

    def one_after_is_one_of(self, words: Collection[str]) -> bool:
        after = self._index + 1
        return after < len(self._tokens) and self._tokens[after].word in words

    def next_is_string(self) -> bool:
        return bool(self) and self._tokens[self._index].is_data

    def take(self) -> Token:
        token = self._tokens[self._index]
        self._index += 1
        return token

    def take_or_raise(self, error: CompileError) -> Token:
        if not self:
            raise error
        return self.take()


def _unfused(tokens: list[Token]) -> Iterator[Token]:
    """Splits `;INLINE`, an attribute written against the `;` before it, in two."""
    for token in tokens:
        if token.word[:1] == ";" and token.word[1:] in PLACEMENTS + INLININGS:
            yield replace(token, text=";")
            yield replace(token, text=token.text[1:], column=token.column + 1)
        else:
            yield token


@dataclass
class _Read:
    """What has been read so far: of a program, of one module of it, or of
    one word's body. `subwords` names the words of it that were defined
    in the body of another."""

    definitions: list[Definition] = field(default_factory=list)
    data: list[Data] = field(default_factory=list)
    vectors: list[Vector] = field(default_factory=list)
    constants: MutableMapping[str, int] = field(default_factory=dict)
    included: set[Path] = field(default_factory=set)
    subwords: set[str] = field(default_factory=set)


def parse(source: str, path: Path | None = None) -> Program:
    """`path` is the file the source was read from. INCLUDE looks beside it
    first, and without it only in the library."""
    read = _Read()
    if path is not None:
        read.included.add(path.resolve())
    _read_file(source, path, None, read)
    return Program(tuple(read.definitions), tuple(read.data), tuple(read.vectors))


def _read_file(source: str, path: Path | None, shown_as: str | None, read: _Read) -> None:
    tokens = _Tokens(list(_unfused(tokenize(source, shown_as))))
    while tokens:
        if tokens.next_is("include"):
            _include(tokens, path, read)
        elif tokens.next_is("module"):
            _module(tokens, read)
        elif tokens.next_is("end"):
            raise CompileError("END without a MODULE", tokens.take())
        elif tokens.next_is("public:"):
            raise CompileError(PUBLIC_OUTSIDE, tokens.take())
        else:
            _item(tokens, read)


def _item(tokens: _Tokens, read: _Read) -> None:
    """Reads one definition with its subwords, piece of data, vector,
    constant or value."""
    constants = read.constants
    if tokens.next_is("create"):
        read.data.append(_data(tokens, constants))
    elif tokens.next_is_one_of(BLOCK_ITEM_SIZES):
        read.data.append(_data_block(tokens, constants))
    elif tokens.next_is("variable"):
        read.data.append(_variable(tokens))
    elif tokens.next_is("vector"):
        read.vectors.append(_vector(tokens))
    elif tokens.next_is_number() or tokens.next_is_one_of(constants):
        named = _constant_or_value(tokens, constants)
        (read.data if isinstance(named, Data) else read.definitions).append(named)
    else:
        _word(tokens, read)


def _word(tokens: _Tokens, read: _Read) -> None:
    """Reads a definition. The definitions written in its body are its
    subwords: each is named word.name, and its body means its own
    subwords first, then those of the words it is written in, from the
    nearest out."""
    inside = _Read()
    word = _definition(tokens, inside)
    if not inside.definitions:
        read.definitions.append(word)
        return

    def known_as(name: str) -> str:
        return f"{word.name}.{name}"

    read.definitions.append(replace(word, scopes=(word.name,)))
    for subword in inside.definitions:
        scopes = (*map(known_as, subword.scopes), word.name)
        read.definitions.append(replace(subword, name=known_as(subword.name), scopes=scopes))
        read.subwords.add(known_as(subword.name))


def _include(tokens: _Tokens, includer: Path | None, read: _Read) -> None:
    """Reads the file named after INCLUDE where the INCLUDE stands, unless
    it has been read already."""
    keyword = tokens.take()
    name = tokens.take_or_raise(CompileError("INCLUDE needs a file name", keyword))
    file = _file_named(name, includer)
    if file.resolve() not in read.included:
        read.included.add(file.resolve())
        _read_file(file.read_text(), file, str(file), read)


def _file_named(name: Token, includer: Path | None) -> Path:
    """The file an INCLUDE means: beside the file that says it, or else in the library."""
    places = ([includer.parent] if includer else []) + [LIBRARY]
    for place in places:
        if (place / name.text).is_file():
            return place / name.text
    raise CompileError(f"cannot find '{name.text}' to include", name)


def _module(tokens: _Tokens, read: _Read) -> None:
    """Reads MODULE name … END and what follows END. Outside the module its
    names are module.name, but for the ones a PUBLIC: list makes plain."""
    keyword = tokens.take()
    module = _name_after(tokens, keyword).word
    inside = _Read(constants=ChainMap(_constants_of(module, read), read.constants))
    public: list[Token] = []
    while not tokens.next_is("end"):
        if not tokens:
            raise CompileError("'MODULE' is not closed with 'END'", keyword)
        if tokens.next_is("module"):
            raise CompileError("a module cannot be inside another", tokens.take())
        if tokens.next_is("include"):
            raise CompileError("INCLUDE belongs outside a module", tokens.take())
        if tokens.next_is("public:"):
            public += _public_names(tokens)
        else:
            _item(tokens, inside)
    tokens.take()
    _add_module(module, inside, public, _attributes(tokens), read)


def _constants_of(module: str, read: _Read) -> dict[str, int]:
    """The constants an earlier block of this module defined, by their names inside it."""
    prefix = f"{module}."
    return {
        name.removeprefix(prefix): number
        for name, number in read.constants.items()
        if name.startswith(prefix)
    }


def _public_names(tokens: _Tokens) -> list[Token]:
    unclosed = CompileError("'PUBLIC:' is not closed with ';'", tokens.take())
    names = []
    while (name := tokens.take_or_raise(unclosed)).word != ";":
        if name.word == "end":
            raise unclosed
        _check_name(name)
        names.append(name)
    return names


def _add_module(
    module: str, inside: _Read, public: list[Token], attributes: _Attributes, read: _Read
) -> None:
    defined = {named.name for named in (*inside.definitions, *inside.data, *inside.vectors)}
    for name in public:
        _check_public(name, module, defined, inside.subwords)
    plain = {name.word for name in public}
    constants = inside.constants.maps[0]

    def known_as(name: str) -> str:
        return name if name in plain else f"{module}.{name}"

    for definition in inside.definitions:
        word = definition if definition.name in constants else _in_module(definition, attributes)
        scopes = tuple(f"{module}.{scope}" for scope in word.scopes)
        read.definitions.append(replace(word, name=known_as(word.name), module=module, scopes=scopes))
    read.data += [replace(data, name=known_as(data.name)) for data in inside.data]
    read.vectors += [replace(vector, name=known_as(vector.name)) for vector in inside.vectors]
    read.constants.update({known_as(name): number for name, number in constants.items()})


def _check_public(name: Token, module: str, defined: set[str], subwords: set[str]) -> None:
    if name.word in subwords:
        raise CompileError(f"'{name.text}' is a subword and cannot be made public", name)
    if name.word not in defined:
        raise CompileError(
            f"'{name.text}' is made public, but module '{module}' does not define it", name
        )


def _in_module(word: Definition, attributes: _Attributes) -> Definition:
    """The word with what its module says about placement and inlining,
    wherever the word does not say otherwise itself."""
    page, resident, window, inlining = attributes
    paged = page is not None or window is not None
    placed = word.bank is not None or word.resident or word.window is not None
    if not placed and not (paged and word.inlining == "inline"):
        word = replace(word, bank=page, resident=resident, window=window)
    stays_a_call = word.bank is not None or word.window is not None
    if word.inlining is None and not (stays_a_call and inlining == "inline"):
        word = replace(word, inlining=inlining)
    return word


def _data(tokens: _Tokens, constants: dict[str, int]) -> Data:
    """Reads CREATE and what fills it; a constant defined earlier counts as a number."""
    create = tokens.take()
    name = _name_after(tokens, create)
    content = b""
    while _fills_data(tokens, constants):
        item = tokens.take()
        if item.is_data:
            content += item.string.encode("latin-1") + b"\0"
            continue
        expected = CompileError("expected ALLOT, C, or , after a number", item)
        word = tokens.take_or_raise(expected)
        if word.word not in DATA_WORDS:
            raise CompileError("expected ALLOT, C, or , after a number", word)
        content += DATA_WORDS[word.word](_number(item, constants))
    return Data(name.word, content, name, _data_page(tokens))


def _data_block(tokens: _Tokens, constants: dict[str, int]) -> Data:
    """Reads BYTES: or CELLS:, a name, and up to the `;` the numbers that
    each fill one byte or one cell of the data."""
    opener = tokens.take()
    name = _name_after(tokens, opener)
    unclosed = CompileError(f"'{opener.word.upper()}' is not closed with ';'", opener)
    content = b""
    while (item := tokens.take_or_raise(unclosed)).word != ";":
        content += _block_item(item, opener, constants)
    return Data(name.word, content, name, _data_page(tokens))


def _block_item(item: Token, opener: Token, constants: dict[str, int]) -> bytes:
    block = opener.word.upper()
    if item.is_data:
        if opener.word != "bytes:":
            raise CompileError(f"a string goes in BYTES:, not in {block}", item)
        return item.string.encode("latin-1") + b"\0"
    if _literal_value(item.text) is None and item.word not in constants:
        raise CompileError(f"expected a number or ';' in {block}, found '{item.text}'", item)
    number = _number(item, constants)
    if opener.word == "bytes:":
        return bytes([_as_byte(number, item)])
    return number.to_bytes(CELL_SIZE, "little")


def _as_byte(cell: int, token: Token) -> int:
    """The byte for a cell from -128 to 255; negative cells arrive wrapped."""
    if 0xFF < cell < LEAST_NEGATIVE_BYTE:
        raise CompileError(f"{token.text} does not fit in a byte", token)
    return cell & 0xFF


def _fills_data(tokens: _Tokens, constants: dict[str, int]) -> bool:
    """True when what comes next goes into the data being read: a string, or
    a number that does not start a constant or a value of its own."""
    if tokens.next_is_string():
        return True
    number = tokens.next_is_number() or tokens.next_is_one_of(constants)
    return number and not tokens.one_after_is_one_of(NAMES_A_NUMBER)


def _data_page(tokens: _Tokens) -> int | None:
    """Reads BANK n after a data declaration; the page, if one is named."""
    return _page_number(tokens, tokens.take()) if tokens.next_is("bank") else None


def _number(item: Token, constants: dict[str, int]) -> int:
    if item.word in constants:
        return constants[item.word]
    return _as_cell(_literal_value(item.text), item)


def _name_after(tokens: _Tokens, definer: Token) -> Token:
    missing = CompileError(f"{definer.word.upper()} needs a name", definer)
    name = tokens.take_or_raise(missing)
    _check_name(name)
    return name


def _variable(tokens: _Tokens) -> Data:
    name = _name_after(tokens, tokens.take())
    return Data(name.word, bytes(CELL_SIZE), name, _data_page(tokens))


def _vector(tokens: _Tokens) -> Vector:
    name = _name_after(tokens, tokens.take())
    if not tokens.next_is("("):
        raise CompileError("VECTOR needs a signature", name)
    return Vector(name.word, _signature(tokens), name)


def _constant_or_value(tokens: _Tokens, constants: dict[str, int]) -> Definition | Data:
    """Reads a number, or a constant defined earlier, and what it is to be."""
    number = tokens.take()
    value = _number(number, constants)
    definer = tokens.take_or_raise(CompileError(CONSTANT_EXPECTED, number))
    name = _name_after(tokens, definer) if definer.word in NAMES_A_NUMBER else None
    if name is None:
        raise CompileError(CONSTANT_EXPECTED, definer)
    if definer.word == "value":
        return _value(value, name, tokens)
    constants[name.word] = value
    return _constant(value, name, number)


def _constant(value: int, name: Token, number: Token) -> Definition:
    """A constant is a word without inputs that leaves its number, so using
    one costs what the literal would."""
    signature = Signature((), (name.word,))
    return Definition(name.word, signature, (Number(value, number),), name)


def _value(starts_as: int, name: Token, tokens: _Tokens) -> Data:
    """A value is a cell of data whose name leaves what the cell holds."""
    content = starts_as.to_bytes(CELL_SIZE, "little")
    return Data(name.word, content, name, _data_page(tokens), value=True)


def _definition(tokens: _Tokens, inside: _Read) -> Definition:
    """Reads a definition; the definitions in its body are read into `inside`."""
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
    body = _body_until(tokens, (";",), unclosed, inside)[0]
    page, resident, window, inlining = _attributes(tokens)
    return Definition(name.word, signature, body, name, page, resident, window, inlining)


def _attributes(tokens: _Tokens) -> _Attributes:
    """Reads the attributes after a definition, in any order: BANK n,
    RESIDENT and WINDOW n say where the word is placed, whether it is to
    stay resident and the page it wants in the window; INLINE and NOINLINE
    say whether it is written into its callers."""
    page = window = inlining = None
    resident = False
    while tokens.next_is_one_of(PLACEMENTS + INLININGS):
        attribute = tokens.take()
        if attribute.word == "bank":
            page = _page_number(tokens, attribute)
        elif attribute.word == "window":
            window = _page_number(tokens, attribute)
        elif attribute.word == "resident":
            resident = True
        elif inlining not in (None, attribute.word):
            raise CompileError("a word cannot be both INLINE and NOINLINE", attribute)
        else:
            inlining = attribute.word
        if inlining == "inline" and (page is not None or window is not None):
            raise CompileError(
                "a word that runs with a page of its own stays a call; it cannot also say INLINE",
                attribute,
            )
        if resident and page is not None:
            raise CompileError(
                "a word cannot be placed both in a page and in memory that is always there",
                attribute,
            )
        if window is not None and page is not None:
            raise CompileError(
                "a word placed in a page runs with that page; it cannot also say WINDOW",
                attribute,
            )
    return page, resident, window, inlining


def _page_number(tokens: _Tokens, attribute: Token) -> int:
    missing = CompileError(f"{attribute.word.upper()} needs a page number", attribute)
    if not tokens.next_is_number():
        raise missing
    return _as_cell(_literal_value(tokens.take().text), attribute)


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
    tokens: _Tokens, closers: tuple[str, ...], unclosed: CompileError, inside: _Read | None = None
) -> tuple[tuple[Node, ...], str]:
    """Reads nodes up to one of the closers. In the body of a word, which
    has an `inside`, a definition is a subword: it is read into `inside`
    and is no part of the body."""
    nodes = []
    while True:
        if inside is not None and tokens.next_is(":"):
            _word(tokens, inside)
            continue
        token = tokens.take_or_raise(unclosed)
        if token.word in closers:
            break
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
        raise CompileError(SUBWORD_MISPLACED, token)
    if token.word in ENDS_A_DEFINITION_EARLY:
        raise CompileError(f"'{token.word.upper()}' inside a definition; is a ';' missing?", token)
    if token.word == "public:":
        raise CompileError(PUBLIC_OUTSIDE, token)
    if token.word in LOOPS:
        unclosed = CompileError(
            f"'{token.word.upper()}' is not closed with 'NEXT'", token
        )
        return LOOPS[token.word](_body(tokens, "next", unclosed), token)
    if token.word in BLOCK_ITEM_SIZES:
        raise CompileError(f"{token.word.upper()} belongs outside a definition", token)
    if token.word == "for":
        return _for(token, tokens)
    if token.word == "by":
        raise CompileError("BY belongs after the name of a FOR index", token)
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
    if token.word == "is":
        raise CompileError("IS needs a word before it", token)
    if token.word in STORES_IN_A_VALUE:
        return _store_in_a_value(token, tokens)
    if token.word == "paged":
        return _paged(token, tokens)
    if token.string is not None:
        text = token.string.encode("latin-1") + b"\0"
        return Text(text, token) if token.is_data else Print(text, token)
    value = _literal_value(token.text)
    if value is not None:
        return Number(_as_cell(value, token), token)
    if tokens.next_is("is"):
        return _retargeting(token, tokens)
    return WordRef(token.word, token)


def _for(keyword: Token, tokens: _Tokens) -> For:
    index = _index_name(tokens, keyword)
    step = _step(tokens) if tokens.next_is("by") else None
    unclosed = CompileError("'FOR' is not closed with 'NEXT'", keyword)
    return For(index.word, step, _body(tokens, "next", unclosed), keyword)


def _index_name(tokens: _Tokens, keyword: Token) -> Token:
    if not tokens or tokens.next_is_one_of(BLOCK_CLOSERS):
        raise CompileError("FOR needs a name for its index", keyword)
    name = tokens.take()
    _check_name(name)
    return name


def _step(tokens: _Tokens) -> Number | WordRef:
    """Reads BY and the step after it: a number, or a name for lowering to
    find a constant under."""
    missing = CompileError("BY needs a number or a constant after it", tokens.take())
    step = tokens.take_or_raise(missing)
    value = _literal_value(step.text)
    if value is not None:
        return Number(_as_cell(value, step), step)
    if step.word in RESERVED:
        raise missing
    return WordRef(step.word, step)


def _store_in_a_value(keyword: Token, tokens: _Tokens) -> To:
    missing = CompileError(f"{keyword.word.upper()} needs the name of a value after it", keyword)
    name = tokens.take_or_raise(missing)
    if name.word in RESERVED or _literal_value(name.text) is not None:
        raise missing
    return To(name.word, keyword.word == "+to", keyword)


def _retargeting(target: Token, tokens: _Tokens) -> Is:
    keyword = tokens.take()
    missing = CompileError("IS needs the name of a vector after it", keyword)
    vector = tokens.take_or_raise(missing)
    if vector.word in RESERVED or _literal_value(vector.text) is not None:
        raise missing
    return Is(target.word, vector.word, target)


def _paged(keyword: Token, tokens: _Tokens) -> Paged:
    missing = CompileError("PAGED needs the name of a word after it", keyword)
    if not tokens or tokens.next_is_one_of(BLOCK_CLOSERS):
        raise missing
    word = tokens.take()
    if word.word in RESERVED or word.string is not None or _literal_value(word.text) is not None:
        raise missing
    return Paged(word.word, keyword)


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
