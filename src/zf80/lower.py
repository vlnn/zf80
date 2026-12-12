from collections.abc import Callable, Iterable, Iterator, Mapping
from functools import cache
from importlib import resources
from dataclasses import replace
from itertools import count

from zf80.errors import CompileError
from zf80.ir import (
    Binary,
    Block,
    BranchIfZero,
    Call,
    Const,
    Function,
    Instruction,
    Jump,
    Load8,
    Load16,
    Module,
    Return,
    Store8,
    Store16,
    Terminator,
    Unary,
    Value,
    substituted,
)
from zf80.labels import data_label, vector_label, word_label, word_named_by
from zf80.lexer import Token
from zf80.machines import SPECTRUM_48K, Machine
from zf80.parser import parse
from zf80.runtime import (
    FRAMES,
    PAGE_READ,
    PAGE_WRITE,
    PAUSE,
    PORT_IN,
    PORT_OUT,
    SYNC,
    is_routine,
)
from zf80.syntax import (
    Begin,
    Data,
    Definition,
    For,
    If,
    Is,
    Paged,
    Node,
    Number,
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

ENTRY = "main"
MOST_VALUES_IN_A_CALL = 3
PRINTER = "type"
MAX_CELL = 0xFFFF
VECTOR_PREFIX = vector_label("")
Effect = tuple[int, int]
LOOP_INDEX = "i"
EXIT = "exit"

STACK_WORDS = {
    "dup": (1, lambda a: (a, a)),
    "drop": (1, lambda a: ()),
    "swap": (2, lambda a, b: (b, a)),
    "over": (2, lambda a, b: (a, b, a)),
    "rot": (3, lambda a, b, c: (b, c, a)),
    "2swap": (4, lambda a, b, c, d: (c, d, a, b)),
    "2over": (4, lambda a, b, c, d: (a, b, c, d, a, b)),
}
BINARY_WORDS = {
    "+": "add",
    "-": "sub",
    "and": "and",
    "or": "or",
    "xor": "xor",
    "<": "lt",
    "u<": "ult",
    "=": "eq",
    "*": "mul",
}
PAIRED_WORDS = {"u/mod": ("umod", "udiv"), "um*": ("mul", "mulhi")}
DOUBLE_WORDS = {"d+": ("add", "carry"), "d-": ("sub", "borrow")}
UNARY_WORDS = {"rol8": "rol8", "u2/": "shr1"}
FETCHES = {"c@": Load8, "@": Load16}
STORES = {"c!": Store8, "!": Store16}
CORE_WORDS = frozenset(
    {
        *STACK_WORDS,
        *BINARY_WORDS,
        *PAIRED_WORDS,
        *DOUBLE_WORDS,
        *UNARY_WORDS,
        *FETCHES,
        *STORES,
        LOOP_INDEX,
        EXIT,
    }
)
# The words for the machine, LINES and the routine words below, are looked
# up after a program's own names: a program that has its own LINES or PAUSE
# means its own.
# The word that turns scan lines into T-states, which depends on the machine.
LINES = "lines"
# Words that are calls to routines: (routine, values taken, values left).
ROUTINE_WORDS = {
    "p!": (PORT_OUT, 2, 0),
    "p@": (PORT_IN, 1, 1),
    "sync": (SYNC, 0, 0),
    "frames": (FRAMES, 0, 1),
    "pause": (PAUSE, 1, 0),
}


def _check_paged_has_pages(lowering: "_Lowering", functions: dict[str, Function]) -> None:
    for name, token in lowering.paged_without_pages.items():
        if name in functions:
            raise CompileError(
                "PAGED needs a machine with RAM pages; this is built for the "
                f"{lowering.machine.name}",
                token,
            )


def _words_named(body: tuple[Node, ...]) -> Iterator[str]:
    """Every name a word's body mentions, inside its loops and arms too."""
    for node in body:
        match node:
            case WordRef(name) | Paged(name):
                yield name
            case Is(target):
                yield target
        for inner in ("body", "rest", "then_body", "else_body"):
            yield from _words_named(getattr(node, inner, ()))


def lower(program: Program, machine: Machine = SPECTRUM_48K) -> Module:
    _check_no_core_word_is_defined(program)
    definitions = _by_name(_prelude().definitions + program.definitions)
    data = _data_sizes(program.data, definitions)
    data_pages = _data_pages(program.data, machine)
    vectors = _vector_effects(program.vectors, definitions, data)
    values = frozenset(d.name for d in program.data if d.value)
    lowering = _Lowering(definitions, data, vectors, data_pages, machine, values)
    for definition in program.definitions:
        lowering.function(definition.name)
    functions = _reachable_from_entry(lowering)
    _check_paged_has_pages(lowering, functions)
    banks = _pages(program.definitions, functions, machine)
    windows = _windows(program.definitions, functions, machine)
    asked_to_stay = {d.name for d in program.definitions if d.resident}
    resident = frozenset(asked_to_stay | lowering.paged_residents.intersection(functions))
    return Module(
        functions,
        data,
        vectors_used(functions.values(), vectors),
        banks,
        resident,
        data_pages=data_pages,
        windows=windows,
        never_inlined=_saying(program.definitions, functions, "noinline"),
        always_inlined=_saying(program.definitions, functions, "inline"),
    )


def _saying(
    definitions: Iterable[Definition], functions: dict[str, Function], inlining: str
) -> frozenset[str]:
    """The reachable words that say NOINLINE, or those that say INLINE."""
    saying = [d for d in definitions if d.inlining == inlining and d.name in functions]
    for definition in saying:
        _check_inlining(definition, functions)
    return frozenset(d.name for d in saying)


def _check_inlining(definition: Definition, functions: dict[str, Function]) -> None:
    name, function = definition.name, functions[definition.name]
    values = max(len(function.params), function.result_count)
    if definition.inlining == "noinline" and values > MOST_VALUES_IN_A_CALL:
        problem = f"'{name}' is NOINLINE and passes more than three values one way"
    elif definition.inlining == "inline" and reaches_itself(name, functions):
        problem = f"'{name}' calls itself and cannot be INLINE"
    else:
        return
    raise CompileError(problem, definition.token)


def reaches_itself(name: str, functions: Mapping[str, Function]) -> bool:
    """True for a word that can come back to itself through the words it calls."""
    seen: set[str] = set()
    pending = _callees(functions[name])
    while pending:
        callee = pending.pop()
        if callee == name:
            return True
        if callee not in seen and callee in functions:
            seen.add(callee)
            pending += _callees(functions[callee])
    return False


def _pages(
    definitions: Iterable[Definition], functions: dict[str, Function], machine: Machine
) -> dict[str, int]:
    """The RAM page of every reachable word that is placed in one."""
    placed = [d for d in definitions if d.bank is not None]
    for definition in placed:
        _check_placement(definition, functions.get(definition.name), machine)
    return {d.name: d.bank for d in placed if d.name in functions}


def _check_placement(
    definition: Definition, function: Function | None, machine: Machine
) -> None:
    name, page = definition.name, definition.bank
    if name == ENTRY:
        problem = f"'{name}' is where the program starts and cannot be placed in a page"
    elif (problem := _no_such_page(name, page, machine, "code")) is not None:
        pass
    elif function and max(len(function.params), function.result_count) > MOST_VALUES_IN_A_CALL:
        problem = f"'{name}' is placed in a page and passes more than three values one way"
    else:
        return
    raise CompileError(problem, definition.token)


def _windows(
    definitions: Iterable[Definition], functions: dict[str, Function], machine: Machine
) -> dict[str, int]:
    """The page each reachable word with WINDOW wants in the window."""
    wanting = [d for d in definitions if d.window is not None]
    for definition in wanting:
        _check_window(definition, functions.get(definition.name), machine)
    return {d.name: d.window for d in wanting if d.name in functions}


def _check_window(
    definition: Definition, function: Function | None, machine: Machine
) -> None:
    name, page = definition.name, definition.window
    if not machine.is_paged:
        problem = (
            f"'{name}' wants RAM page {page} in the window, but the "
            f"{machine.name} has no paged memory"
        )
    elif (problem := _no_such_page(name, page, machine, "the window")) is not None:
        pass
    elif function and max(len(function.params), function.result_count) > MOST_VALUES_IN_A_CALL:
        problem = (
            f"'{name}' runs with a page in the window and passes more than "
            "three values one way"
        )
    else:
        return
    raise CompileError(problem, definition.token)


def _no_such_page(name: str, page: int, machine: Machine, contents: str) -> str | None:
    """What is wrong with placing something in that page of the machine."""
    if not machine.is_paged:
        return (
            f"'{name}' is placed in RAM page {page}, but the {machine.name} "
            "has no paged memory"
        )
    if page not in machine.bank_pages:
        pages = ", ".join(map(str, machine.bank_pages))
        return f"the {machine.name} has no RAM page {page} for {contents}; it has {pages}"
    return None


def _check_no_core_word_is_defined(program: Program) -> None:
    """A core word has its meaning built in and is found before any
    definition, so one of its name would never be used."""
    for named in (*program.definitions, *program.data, *program.vectors):
        if named.name in CORE_WORDS:
            raise CompileError(
                f"'{named.name}' is a core word and cannot be defined again", named.token
            )


def _data_pages(declarations: Iterable[Data], machine: Machine) -> dict[str, int]:
    """The RAM page of each piece of data that is placed in one."""
    placed = [declaration for declaration in declarations if declaration.bank is not None]
    for declaration in placed:
        problem = _no_such_page(declaration.name, declaration.bank, machine, "data")
        if problem is not None:
            raise CompileError(problem, declaration.token)
    return {declaration.name: declaration.bank for declaration in placed}


def _vector_effects(
    declarations: Iterable[Vector],
    definitions: dict[str, Definition],
    data: dict[str, bytes],
) -> dict[str, Effect]:
    """How many values each vector takes and leaves."""
    effects: dict[str, Effect] = {}
    for vector in declarations:
        if vector.name in effects or vector.name in definitions or vector.name in data:
            raise CompileError(f"'{vector.name}' is already defined", vector.token)
        effect = len(vector.signature.inputs), len(vector.signature.outputs)
        if max(effect) > MOST_VALUES_IN_A_CALL:
            raise CompileError(
                f"vector '{vector.name}' passes more than three values one way",
                vector.token,
            )
        effects[vector.name] = effect
    return effects


def vectors_used(
    functions: Iterable[Function], vectors: Iterable[str]
) -> tuple[str, ...]:
    """The vectors that some function calls or retargets."""
    mentioned = {
        name
        for function in functions
        for block in function.blocks
        for item in block.instructions
        for name in _vectors_mentioned(item)
    }
    return tuple(sorted(mentioned.intersection(vectors)))


def _vectors_mentioned(item: Instruction) -> Iterator[str]:
    match item:
        case Call(callee):
            yield callee
        case Const(_, str(label)) if label.startswith(VECTOR_PREFIX):
            yield label.removeprefix(VECTOR_PREFIX)


def words_referred_to(function: Function) -> list[str]:
    """Words whose address the function takes, which IS does."""
    return [
        name
        for block in function.blocks
        for item in block.instructions
        if isinstance(item, Const) and (name := word_named_by(item.value)) is not None
    ]


def _data_sizes(
    declarations: Iterable[Data], definitions: dict[str, Definition]
) -> dict[str, int]:
    contents: dict[str, bytes] = {}
    for declaration in declarations:
        if declaration.name in contents or declaration.name in definitions:
            raise CompileError(
                f"'{declaration.name}' is already defined", declaration.token
            )
        contents[declaration.name] = declaration.content
    return contents


@cache
def _prelude() -> Program:
    return parse(resources.files("zf80").joinpath("prelude.zf").read_text())


@cache
def prelude_words() -> frozenset[str]:
    return frozenset(definition.name for definition in _prelude().definitions)


def _by_name(definitions: Iterable[Definition]) -> dict[str, Definition]:
    by_name: dict[str, Definition] = {}
    for definition in definitions:
        if definition.name in by_name:
            raise CompileError(
                f"'{definition.name}' is already defined", definition.token
            )
        by_name[definition.name] = definition
    return by_name


def _reachable_from_entry(lowering: "_Lowering") -> dict[str, Function]:
    entry = lowering.entry()
    reachable = {entry.name: entry}
    pending = [entry]
    while pending:
        function = pending.pop()
        for callee in (*_callees(function), *words_referred_to(function)):
            if callee not in reachable and lowering.defines(callee):
                reachable[callee] = lowering.function(callee)
                pending.append(reachable[callee])
    return reachable


def _callees(function: Function) -> list[str]:
    return [
        instruction.callee
        for block in function.blocks
        for instruction in block.instructions
        if isinstance(instruction, Call)
    ]


def _signed(cell: int) -> int:
    return cell - MAX_CELL - 1 if cell > MAX_CELL // 2 else cell


def _mentions(nodes: Iterable[Node], name: str) -> bool:
    """True when a word of this name is used in the nodes or in a body within them."""
    for node in nodes:
        match node:
            case WordRef(used) if used == name:
                return True
            case Times(body) | Walk(body) | For(body=body):
                if _mentions(body, name):
                    return True
            case If(then_body, else_body):
                if _mentions(then_body, name) or _mentions(else_body, name):
                    return True
            case Begin(body, _, rest):
                if _mentions(body, name) or _mentions(rest, name):
                    return True
    return False


def _reads_index(nodes: Iterable[Node]) -> bool:
    """True when a TIMES body mentions I outside any nested TIMES loop.

    A body that never reads its index can step the counter last, right
    before the jump back, where the step's flags can serve as the loop test.
    """
    for node in nodes:
        match node:
            case WordRef(name) if name == LOOP_INDEX:
                return True
            case Walk(body) | For(body=body):
                if _reads_index(body):
                    return True
            case If(then_body, else_body):
                if _reads_index(then_body) or _reads_index(else_body):
                    return True
            case Begin(body, _, rest):
                if _reads_index(body) or _reads_index(rest):
                    return True
    return False


def _scopes(definition: Definition) -> tuple[str, ...]:
    """Where a word's body looks a name up, nearest first: among its own
    subwords and those of the words it is written in, then in its module."""
    return definition.scopes + ((definition.module,) if definition.module else ())


def _plural(amount: int, noun: str) -> str:
    return f"{amount} {noun}" if amount == 1 else f"{amount} {noun}s"


class _Lowering:
    def __init__(
        self,
        definitions: dict[str, Definition],
        data: dict[str, int],
        vectors: dict[str, Effect],
        data_pages: dict[str, int],
        machine: Machine = SPECTRUM_48K,
        values: frozenset[str] = frozenset(),
    ) -> None:
        self._values = values
        self._texts: dict[bytes, str] = {}
        self._qualified: dict[str, list[str]] = {}
        for qualified in (*definitions, *data, *vectors):
            if "." in qualified.strip("."):
                self._qualified.setdefault(qualified.rpartition(".")[2], []).append(qualified)
        self._definitions = definitions
        self._data = data
        self._vectors = vectors
        self._data_pages = data_pages
        self.machine = machine
        self._functions: dict[str, Function] = {}
        self._in_progress: set[str] = set()
        self.paged_residents: set[str] = set()
        self.paged_without_pages: dict[str, Token] = {}
        self._kept_with_their_callees: set[str] = set()

    def defines(self, name: str) -> bool:
        return name in self._definitions

    def has_data(self, name: str) -> bool:
        return name in self._data

    def is_value(self, name: str) -> bool:
        return name in self._values

    def name_in(self, scopes: Iterable[str], name: str) -> str:
        """`scope.name` for the first of the scopes that has something of
        that name, else the name."""
        inside = (f"{scope}.{name}" for scope in scopes)
        return next(filter(self._names_something, inside), name)

    def unknown(self, name: str) -> str:
        """What to say of a name that means nothing where it is used."""
        problem = f"unknown word '{name}'"
        inside = sorted(filter(self._names_something, self._qualified.get(name, ())))
        if not inside:
            return problem
        owner = inside[0].removesuffix(f".{name}")
        kind = "word" if owner in self._definitions else "module"
        return f"{problem}; {kind} '{owner}' has one, reached as {inside[0]}"

    def _names_something(self, name: str) -> bool:
        return name in self._definitions or name in self._data or name in self._vectors

    def text(self, content: bytes) -> str:
        """The name of the data that holds a string written in a word. One
        text is held once; the space in the name keeps it from being a word."""
        name = self._texts.setdefault(content, f'z" {len(self._texts)}')
        self._data[name] = content
        return name

    def constant(self, name: str) -> int | None:
        """The number a word stands for, if all it does is leave one."""
        definition = self._definitions.get(name)
        match definition and (definition.signature, definition.body):
            case (Signature(inputs=()), (Number(value),)):
                return value
        return None

    def data_page(self, name: str) -> int | None:
        return self._data_pages.get(name)

    def check_can_be_paged(self, name: str, caller: Definition, token: Token) -> None:
        """PAGED changes the page in the window, so neither the word that
        says it nor the word it runs may live there or ask for a page. On
        a machine without pages it is only noted: a library word that
        says PAGED is no error in a program that never reaches it."""
        if not self.machine.is_paged:
            self.paged_without_pages.setdefault(caller.name, token)
        if self.has_data(name) or self.is_vector(name):
            raise CompileError(f"'{name}' is not a word PAGED can call", token)
        if not self.defines(name):
            raise CompileError(f"unknown word '{name}'", token)
        called = self._definitions[name]
        if called.bank is not None or called.window is not None:
            raise CompileError(
                f"'{name}' has a page of its own, and PAGED would give it another", token
            )
        if caller.bank is not None:
            raise CompileError(
                f"'{caller.name}' is placed in a page and cannot change the page it runs in",
                token,
            )

    def keep_resident(self, caller: str, called: str) -> None:
        """The word that says PAGED must stay out of the pages, and so
        must the word it runs and all that one calls."""
        self.paged_residents.add(caller)
        pending = [called]
        while pending:
            name = pending.pop()
            if name not in self._kept_with_their_callees and name in self._definitions:
                self._kept_with_their_callees.add(name)
                pending += _words_named(self._definitions[name].body)
        self.paged_residents |= self._kept_with_their_callees

    def is_vector(self, name: str) -> bool:
        return name in self._vectors

    def function(self, name: str, caller: Token | None = None) -> Function:
        if name not in self._functions:
            self._functions[name] = self._lower(name, caller)
        return self._functions[name]

    def entry(self) -> Function:
        if not self.defines(ENTRY):
            raise CompileError(f"program has no '{ENTRY}' word")
        function = self.function(ENTRY)
        if function.params:
            raise CompileError(
                f"'{ENTRY}' cannot take inputs", self._definitions[ENTRY].token
            )
        return function

    def effect(self, name: str, caller: Token) -> Effect:
        """How many values a call to `name` takes and leaves.

        A word still being lowered is calling itself, directly or not, so its
        effect has to come from its signature.
        """
        if name in self._vectors:
            return self._vectors[name]
        if name not in self._in_progress:
            function = self.function(name)
            return len(function.params), function.result_count
        signature = self._definitions[name].signature
        if signature is None:
            raise CompileError(f"recursive word '{name}' needs a signature", caller)
        return len(signature.inputs), len(signature.outputs)

    def _lower(self, name: str, caller: Token | None) -> Function:
        self._in_progress.add(name)
        function = _WordLowering(self, self._definitions[name]).lower()
        self._in_progress.discard(name)
        return function


class _WordLowering:
    def __init__(self, lowering: _Lowering, definition: Definition) -> None:
        self._lowering = lowering
        self._definition = definition
        self._value_ids = count()
        self._loop_numbers = count()
        self._params: list[Value] = []
        self._names: dict[str, Value] = {}
        self._named_input_used = False
        self._stack: list[Value] = []
        self._loop_indices: list[Value] = []
        self._indices: dict[str, Callable[[], Value]] = {}
        self._known: dict[Value, int] = {}
        self._loops_open = 0
        self._exited = False
        self._exit_counts: list[int] = []
        self._aliases: dict[Value, Value] = {}
        self._carried_by_open_loops: list[set[Value]] = []
        self._left_beneath_in_loops: list[list[Value]] = []
        self._blocks: list[Block] = []
        self._open("entry", ())

    def lower(self) -> Function:
        self._bind_inputs()
        self._lower_nodes(self._definition.body)
        results = self._results()
        self._close(Return(results))
        if any(count != len(results) for count in self._exit_counts):
            raise self._error(
                f"EXIT in '{self._definition.name}' leaves a different number "
                "of values than its end"
            )
        for beneath in self._left_beneath_in_loops:
            if [self._original(value) for value in beneath] != self._params[: len(beneath)]:
                raise self._left_beneath(beneath)
        function = Function(
            self._definition.name,
            tuple(self._params),
            tuple(self._blocks),
            len(results),
        )
        return substituted(function, self._aliases)

    def _bind_inputs(self) -> None:
        signature = self._definition.signature
        if signature is None:
            return
        for name in signature.inputs:
            if name in self._names:
                raise CompileError(
                    f"input name '{name}' is used twice", self._definition.token
                )
            self._names[name] = self._value()
        self._params = list(self._names.values())
        self._stack = list(self._params)

    def _results(self) -> tuple[Value, ...]:
        signature = self._definition.signature
        if signature is None:
            return tuple(self._stack)
        name, expected = self._definition.name, len(signature.outputs)
        if len(self._stack) < expected:
            raise self._error(
                f"'{name}' should leave {_plural(expected, 'value')} "
                f"but leaves {len(self._stack)}"
            )
        beneath = self._stack[: len(self._stack) - expected]
        if beneath != self._params[: len(beneath)]:
            if not self._may_prove_to_be_the_inputs(beneath):
                raise self._left_beneath(beneath)
            self._left_beneath_in_loops.append(beneath)
        if beneath and not self._named_input_used:
            raise self._error(f"'{name}' does not consume all of its inputs")
        return tuple(self._stack[len(beneath) :])

    def _may_prove_to_be_the_inputs(self, beneath: list[Value]) -> bool:
        """Inside a loop the stack holds the loop's own values. Which of
        them are inputs the loop leaves alone is known when it is closed,
        so an EXIT above them is judged then."""
        carried = set().union(*self._carried_by_open_loops)
        return len(beneath) <= len(self._params) and all(
            value == param or value in carried for value, param in zip(beneath, self._params)
        )

    def _original(self, value: Value) -> Value:
        """What a value carried round loops was before the outermost of
        them, if none of them changes it."""
        while value in self._aliases:
            value = self._aliases[value]
        return value

    def _left_beneath(self, beneath: list[Value]) -> CompileError:
        return self._error(
            f"'{self._definition.name}' leaves {_plural(len(beneath), 'value')} "
            "beneath its results"
        )

    def _error(self, message: str) -> CompileError:
        return CompileError(message, self._definition.token)

    def _lower_nodes(self, nodes: Iterable[Node]) -> None:
        for node in nodes:
            match node:
                case Number(value):
                    self._push(self._const(value))
                case Text(content):
                    self._push(self._const(data_label(self._lowering.text(content))))
                case Print(content):
                    self._print(node)
                case Times() | Walk() | For():
                    self._loop(node)
                case If():
                    self._if(node)
                case Begin():
                    self._begin(node)
                case Is():
                    self._retarget(node)
                case To():
                    self._store_in_value(node)
                case Paged():
                    self._paged(node)
                case WordRef():
                    self._word(node)

    def _word(self, node: WordRef) -> None:
        name, token = self._resolved(node.name), node.token
        node = replace(node, name=name)
        if name in self._indices:
            self._push(self._indices[name]())
        elif name in self._names:
            self._named_input_used = True
            self._push(self._names[name])
        elif name == LOOP_INDEX:
            self._push(self._innermost_index(token))
        elif name in STACK_WORDS:
            arity, shuffle = STACK_WORDS[name]
            self._push(*shuffle(*self._pop(arity, token)))
        elif name in BINARY_WORDS:
            self._push(self._binary(BINARY_WORDS[name], *self._pop(2, token)))
        elif name == EXIT:
            self._exit()
        elif name in UNARY_WORDS:
            result = self._value()
            self._emit(Unary(UNARY_WORDS[name], result, *self._pop(1, token)))
            self._push(result)
        elif name in FETCHES:
            result = self._value()
            self._emit(FETCHES[name](result, *self._pop(1, token)))
            self._push(result)
        elif name in STORES:
            self._emit(STORES[name](*self._pop(2, token)))
        elif name in DOUBLE_WORDS:
            self._push(*self._double(*DOUBLE_WORDS[name], *self._pop(4, token)))
        elif name in PAIRED_WORDS:
            left, right = self._pop(2, token)
            self._push(*(self._binary(op, left, right) for op in PAIRED_WORDS[name]))
        elif self._lowering.is_value(name):
            self._push(self._fetched(name, token))
        elif self._lowering.has_data(name):
            self._check_data_is_in_reach(name, token)
            self._push(self._const(data_label(name)))
        elif self._lowering.defines(name) or self._lowering.is_vector(name):
            self._call(node)
        elif name == LINES:
            (count,) = self._pop(1, token)
            per_line = self._const(self._lowering.machine.line_ticks)
            self._push(self._binary(LINES, count, per_line))
        elif name in ROUTINE_WORDS:
            routine, taken, left = ROUTINE_WORDS[name]
            results = tuple(self._value() for _ in range(left))
            self._emit(Call(routine, results, tuple(self._pop(taken, token))))
            self._push(*results)
        else:
            raise CompileError(self._lowering.unknown(name), token)

    def _print(self, node: Print) -> None:
        """Leaves the text's address and calls TYPE, the program's or a library's."""
        printer = self._resolved(PRINTER)
        if not (self._lowering.defines(printer) or self._lowering.is_vector(printer)):
            raise CompileError(
                "'.\"' needs a word TYPE to print with; INCLUDE text.zf has one", node.token
            )
        self._push(self._const(data_label(self._lowering.text(node.content))))
        self._word(WordRef(PRINTER, node.token))

    def _resolved(self, name: str) -> str:
        """The full name of what a name means here: an index or an input
        first, then a subword of this word or of one it is written in,
        then a name of its module, then one from outside."""
        if name in self._indices or name in self._names:
            return name
        return self._lowering.name_in(_scopes(self._definition), name)

    def _check_data_is_in_reach(self, name: str, token: Token) -> None:
        """Data in a RAM page is only there while a word that runs with
        that page in the window does."""
        page = self._lowering.data_page(name)
        if page is not None and page not in (self._definition.bank, self._definition.window):
            raise CompileError(
                f"'{name}' is in RAM page {page}; only a word with BANK {page} "
                f"or WINDOW {page} can use it",
                token,
            )

    def _fetched(self, value: str, token: Token) -> Value:
        self._check_data_is_in_reach(value, token)
        held = self._value()
        self._emit(Load16(held, self._const(data_label(value))))
        return held

    def _store_in_value(self, node: To) -> None:
        name, token = self._resolved(node.value), node.token
        if name in self._indices:
            reason = "is the index of a loop"
        elif name in self._names:
            reason = "is an input of this word"
        elif not self._lowering.is_value(name):
            reason = "is not a value"
        else:
            (stored,) = self._pop(1, token)
            if node.adding:
                stored = self._binary("add", self._fetched(name, token), stored)
            self._check_data_is_in_reach(name, token)
            self._emit(Store16(stored, self._const(data_label(name))))
            return
        raise CompileError(f"'{name}' {reason}, so {token.word.upper()} cannot store in it", token)

    def _paged(self, node: Paged) -> None:
        """Runs the word with the page on the stack in the window: notes
        the page that is there, brings the other in, and puts the first
        back when the word is done."""
        lowering, token = self._lowering, node.token
        name = self._resolved(node.word)
        lowering.check_can_be_paged(name, self._definition, token)
        (page,) = self._pop(1, token)
        before = self._value()
        self._emit(Call(PAGE_READ, (before,), ()))
        self._emit(Call(PAGE_WRITE, (), (page,)))
        self._word(WordRef(name, token))
        self._emit(Call(PAGE_WRITE, (), (before,)))
        lowering.keep_resident(self._definition.name, name)

    def _retarget(self, node: Is) -> None:
        """Stores the word's address where the vector keeps its jump target."""
        lowering, token = self._lowering, node.token
        node = replace(node, target=self._resolved(node.target), vector=self._resolved(node.vector))
        if not lowering.is_vector(node.vector):
            raise CompileError(f"'{node.vector}' is not a vector", token)
        if lowering.has_data(node.target) or lowering.is_vector(node.target):
            raise CompileError(
                f"'{node.target}' is not a word a vector can lead to", token
            )
        if not lowering.defines(node.target):
            raise CompileError(f"unknown word '{node.target}'", token)
        taken, left = lowering.effect(node.target, token)
        needed = lowering.effect(node.vector, token)
        if (taken, left) != needed:
            raise CompileError(
                f"'{node.target}' takes {_plural(taken, 'value')} and leaves {left}, "
                f"but '{node.vector}' takes {needed[0]} and leaves {needed[1]}",
                token,
            )
        address = self._const(vector_label(node.vector))
        self._emit(Store16(self._const(word_label(node.target)), address))

    def _innermost_index(self, token: Token) -> Value:
        if not self._loop_indices:
            raise CompileError("'I' outside a TIMES loop", token)
        return self._loop_indices[-1]

    def _call(self, node: WordRef) -> None:
        taken, left = self._lowering.effect(node.name, node.token)
        arguments = tuple(self._pop(taken, node.token))
        results = tuple(self._value() for _ in range(left))
        self._emit(Call(node.name, results, arguments))
        self._push(*results)
        number = self._lowering.constant(node.name)
        if number is not None:
            self._known[results[0]] = number

    def _exit(self) -> None:
        results = self._results()
        self._exit_counts.append(len(results))
        self._close(Return(results))
        self._open(f"after-exit{next(self._loop_numbers)}", ())
        self._exited = True

    def _if(self, node: If) -> None:
        (flag,) = self._pop(1, node.token)
        number = next(self._loop_numbers)
        then, otherwise, join = (
            f"if{number}.{part}" for part in ("then", "else", "join")
        )
        before = list(self._stack)
        self._close(BranchIfZero(flag, if_zero=otherwise, otherwise=then))
        arriving = [
            arrival
            for name, body in ((then, node.then_body), (otherwise, node.else_body))
            if (arrival := self._branch(name, body, before, join)) is not None
        ]
        stacks = [stack for _, stack in arriving] or [before]
        if len({len(stack) for stack in stacks}) > 1:
            raise CompileError(
                "IF and ELSE leave different stack depths", node.token
            )
        differing = [
            k
            for k in range(len(stacks[0]))
            if len({stack[k] for stack in stacks}) > 1
        ]
        merged = {k: self._value() for k in differing}
        for block, stack in arriving:
            self._blocks[block] = replace(
                self._blocks[block],
                terminator=Jump(join, tuple(stack[k] for k in differing)),
            )
        self._open(join, tuple(merged.values()))
        self._stack = [merged.get(k, value) for k, value in enumerate(stacks[0])]

    def _branch(
        self, name: str, body: tuple[Node, ...], before: list[Value], join: str
    ) -> tuple[int, list[Value]] | None:
        """Lowers one side of an IF; returns its last block and stack, or None if it exits."""
        self._open(name, ())
        self._stack = list(before)
        self._exited = False
        self._loops_open += 1
        self._lower_nodes(body)
        self._loops_open -= 1
        exited, self._exited = self._exited, False
        if exited:
            self._close(Return(()))
            return None
        self._close(Jump(join, ()))
        return len(self._blocks) - 1, list(self._stack)

    def _loop(self, node: Times | Walk | For) -> None:
        """Lowers a counted loop; stack slots the body leaves alone stay as they were.

        WALK carries its address round the loop beside the count. So does
        FOR its index, unless where it starts and how often it runs are
        known here: then the index is worked out from the count where it is
        read, as one would write it with TIMES and I, and nothing more has
        to live through the body.
        """
        *start, iterations = self._pop(1 if isinstance(node, Times) else 2, node.token)
        step = self._step(node.step) if isinstance(node, For) else 1
        last = self._last_index(node, start, iterations, step)
        if last is not None:
            start = []
        number = next(self._loop_numbers)
        head, body, after = (
            f"{node.token.word}{number}.{part}" for part in ("head", "body", "after")
        )
        counter = self._value()
        pointer = [self._value() for _ in start]
        before = list(self._stack)
        carried = [self._value() for _ in before]
        self._carried_by_open_loops.append(set(carried))
        entry = len(self._blocks)
        self._close(Jump(head, ()))
        self._open(head, ())
        self._close(BranchIfZero(counter, if_zero=after, otherwise=body))
        self._open(body, ())
        self._stack = list(carried)
        if isinstance(node, Walk):
            self._stack += pointer
            self._loop_nodes(node, len(carried))
            index = self._binary("sub", counter, self._const(1))
        elif isinstance(node, For) and pointer:
            self._lower_with_index(node, lambda: pointer[0], len(carried))
            index = self._binary("sub", counter, self._const(1))
        elif isinstance(node, For) and _mentions(node.body, node.index):
            index = self._binary("sub", counter, self._const(1))
            self._lower_with_index(
                node, lambda: self._index_from_count(last, index, step), len(carried)
            )
        elif isinstance(node, For):
            self._lower_with_index(node, lambda: counter, len(carried))
            index = self._binary("sub", counter, self._const(1))
        elif _reads_index(node.body):
            index = self._binary("sub", counter, self._const(1))
            self._loop_indices.append(index)
            self._loop_nodes(node, len(carried))
            self._loop_indices.pop()
        else:
            self._loop_indices.append(counter)
            self._loop_nodes(node, len(carried))
            self._loop_indices.pop()
            index = self._binary("sub", counter, self._const(1))
        self._carried_by_open_loops.pop()
        stepped = [self._binary("add", address, self._const(step)) for address in pointer]
        changing = [k for k, value in enumerate(self._stack) if value != carried[k]]

        def changed(values: list[Value]) -> list[Value]:
            return [values[k] for k in changing]

        self._close(Jump(head, (index, *stepped, *changed(self._stack))))
        self._blocks[entry] = replace(
            self._blocks[entry],
            terminator=Jump(head, (iterations, *start, *changed(before))),
        )
        self._blocks[entry + 1] = replace(
            self._blocks[entry + 1], params=(counter, *pointer, *changed(carried))
        )
        self._aliases.update(
            (carried[k], before[k]) for k in range(len(before)) if k not in changing
        )
        self._open(after, ())
        self._stack = [
            carried[k] if k in changing else before[k] for k in range(len(before))
        ]

    def _last_index(
        self, node: Times | Walk | For, start: list[Value], iterations: Value, step: int
    ) -> int | None:
        """The index of a FOR's last pass, when its range is known here."""
        if not isinstance(node, For):
            return None
        first, count = self._known.get(start[0]), self._known.get(iterations)
        if first is None or count is None:
            return None
        return (first + (count - 1) * _signed(step)) & MAX_CELL

    def _index_from_count(self, last: int, left: Value, step: int) -> Value:
        """The index of the pass after which `left` more are to come."""
        moves = _signed(step)
        back = left if abs(moves) == 1 else self._binary("mul", left, self._const(abs(moves)))
        return self._binary("sub" if moves > 0 else "add", self._const(last), back)

    def _lower_with_index(
        self, node: For, index: Callable[[], Value], expected_depth: int
    ) -> None:
        """Lowers the body of a FOR, in which the name of its index leaves it."""
        name = node.index
        if name in self._indices:
            raise CompileError(f"'{name}' is already the index of a loop around this one", node.token)
        if name in self._names:
            raise CompileError(f"'{name}' is already an input of this word", node.token)
        self._indices[name] = index
        self._loop_nodes(node, expected_depth)
        del self._indices[name]

    def _step(self, step: Number | WordRef | None) -> int:
        match step:
            case None:
                return 1
            case Number(value):
                moves, token = value, step.token
            case WordRef(written):
                name = self._resolved(written)
                moves, token = self._lowering.constant(name), step.token
                if moves is None:
                    raise CompileError(f"'{name}' is not a constant, so BY cannot step by it", token)
        if moves == 0:
            raise CompileError("BY 0 would never move the index", token)
        return moves

    def _loop_nodes(
        self, node: Times | Walk | For | Begin, expected_depth: int | None
    ) -> None:
        self._loops_open += 1
        self._lower_nodes(node.body)
        self._loops_open -= 1
        drift = 0 if expected_depth is None else len(self._stack) - expected_depth
        if drift:
            raise CompileError(
                f"{node.token.text.upper()} body changes the stack depth by {drift}",
                node.token,
            )

    def _pop(self, amount: int, token: Token) -> list[Value]:
        while len(self._stack) < amount:
            self._stack.insert(0, self._implicit_input(token))
        taken = self._stack[len(self._stack) - amount :]
        del self._stack[len(self._stack) - amount :]
        return taken

    def _implicit_input(self, token: Token) -> Value:
        underflow = f"stack underflow at '{token.text}'"
        if self._loops_open:
            raise CompileError(f"{underflow} inside a loop or IF", token)
        if self._definition.signature is not None:
            raise CompileError(underflow, token)
        value = self._value()
        self._params.insert(0, value)
        return value

    def _push(self, *values: Value) -> None:
        self._stack.extend(values)

    def _const(self, value: int | str) -> Value:
        result = self._value()
        self._emit(Const(result, value))
        if isinstance(value, int):
            self._known[result] = value
        return result

    def _begin(self, node: Begin) -> None:
        """Lowers BEGIN loops; slots the loop leaves alone keep their value."""
        number = next(self._loop_numbers)
        head, again, body, after = (
            f"begin{number}.{part}" for part in ("head", "again", "body", "after")
        )
        before = list(self._stack)
        carried = [self._value() for _ in before]
        self._carried_by_open_loops.append(set(carried))
        entry = len(self._blocks)
        self._close(Jump(head, ()))
        self._open(head, ())
        self._stack = list(carried)
        self._loop_nodes(node, None)
        leaving = list(self._stack)
        if node.ends == "again":
            back = len(self._blocks)
            self._close(Jump(head, ()))
            leaving = list(carried)
        else:
            (flag,) = self._pop(1, node.token)
            leaving = list(self._stack)
            if node.ends == "until":
                self._close(BranchIfZero(flag, if_zero=again, otherwise=after))
                self._open(again, ())
            else:
                self._close(BranchIfZero(flag, if_zero=after, otherwise=body))
                self._open(body, ())
                self._loops_open += 1
                self._lower_nodes(node.rest)
                self._loops_open -= 1
            back = len(self._blocks)
            self._close(Jump(head, ()))
        self._carried_by_open_loops.pop()
        drift = len(self._stack) - len(carried)
        if drift:
            raise CompileError(
                f"BEGIN loop changes the stack depth by {drift}", node.token
            )
        changing = [k for k, value in enumerate(self._stack) if value != carried[k]]
        self._blocks[back] = replace(
            self._blocks[back],
            terminator=Jump(head, tuple(self._stack[k] for k in changing)),
        )
        self._blocks[entry] = replace(
            self._blocks[entry],
            terminator=Jump(head, tuple(before[k] for k in changing)),
        )
        self._blocks[entry + 1] = replace(
            self._blocks[entry + 1], params=tuple(carried[k] for k in changing)
        )
        aliases = {
            carried[k]: before[k] for k in range(len(before)) if k not in changing
        }
        self._aliases.update(aliases)
        self._open(after, ())
        self._stack = [aliases.get(value, value) for value in leaving]

    def _double(
        self, op: str, carry: str, low: Value, high: Value, other_low: Value, other_high: Value
    ) -> tuple[Value, Value]:
        """Adds or subtracts two cells apiece; what the low cells carry or
        borrow goes into the high ones."""
        carried = self._binary(carry, low, other_low)
        highs = self._binary(op, high, other_high)
        return self._binary(op, low, other_low), self._binary(op, highs, carried)

    def _binary(self, op: str, left: Value, right: Value) -> Value:
        result = self._value()
        self._emit(Binary(op, result, left, right))
        return result

    def _value(self) -> Value:
        return Value(next(self._value_ids))

    def _emit(self, instruction: Instruction) -> None:
        self._instructions.append(instruction)

    def _open(self, name: str, params: tuple[Value, ...]) -> None:
        self._block_name = name
        self._block_params = params
        self._instructions: list[Instruction] = []

    def _close(self, terminator: Terminator) -> None:
        self._blocks.append(
            Block(
                self._block_name,
                self._block_params,
                tuple(self._instructions),
                terminator,
            )
        )
