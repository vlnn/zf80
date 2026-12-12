from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import replace

from zf80.addresses import Place, is_place, label_of, moved
from zf80.ir import (
    fresh_ids,
    operands,
    results,
    reverse_postorder,
    substituted,
    with_operands,
    with_results,
    successors,
    Binary,
    Block,
    BranchIfZero,
    Call,
    Const,
    Function,
    Instruction,
    HasEffects,
    Jump,
    Load8,
    Module,
    Return,
    Store8,
    Terminator,
    Unary,
    Value,
)
from zf80.expansion import expanded
from zf80.labels import data_label, inlined_prefix
from zf80.loops import loop_order
from zf80.levels import DEFAULT, Level
from zf80.lower import ENTRY, reaches_itself, vectors_used, words_referred_to
from zf80.placement import placed
from zf80.runtime import ROUTINES, is_routine

CELL_MODULUS = 0x10000
MOST_VALUES_IN_REGISTERS = 3
LARGEST_ADDEND = 0x7FFF
SIGN_BIT = 0x8000


def _less(left: int, right: int) -> int:
    return 0xFFFF if (left ^ SIGN_BIT) < (right ^ SIGN_BIT) else 0


def _unless_by_zero(divide: Callable[[int, int], int]) -> Callable[[int, int], int | None]:
    return lambda left, right: divide(left, right) if right else None


FOLDED = {
    "and": int.__and__,
    "or": int.__or__,
    "xor": int.__xor__,
    "lt": _less,
    "ult": lambda left, right: 0xFFFF if left < right else 0,
    "eq": lambda left, right: 0xFFFF if left == right else 0,
    "mul": lambda left, right: left * right % CELL_MODULUS,
    "mulhi": lambda left, right: left * right // CELL_MODULUS,
    "udiv": _unless_by_zero(int.__floordiv__),
    "umod": _unless_by_zero(int.__mod__),
    "carry": lambda left, right: (left + right) // CELL_MODULUS,
    "borrow": lambda left, right: int(left < right),
}

FOLDED_OF_ONE = {
    "shr1": lambda value: value >> 1,
    "rol8": lambda value: ((value << 1) | ((value & 0xFF) >> 7)) & 0xFF,
}

Rename = Callable[[Value], Value]
Affine = tuple[Value | None, int]


def optimize(module: Module, level: Level = DEFAULT) -> Module:
    """Inlines, folds and expands every word reachable from the entry.

    A word stays a call when it calls itself, when it says NOINLINE, when it
    is placed in a RAM page, when it is to be placed in one, or when the
    level finds it too large to copy to each of several call sites and it
    does not say INLINE. One of the last two kinds that then cannot be given
    registers is inlined after all. A word in a page is still inlined into
    the words of the same page.
    """
    always = _recursive(module) | module.never_inlined
    kept = always | set(module.banks) | set(module.windows)
    worth_calling = _worth_calling(module, level.inline_limit) - module.always_inlined
    called = (worth_calling | set(module.floating)) - kept
    while True:
        functions = _optimized(module, kept | called, always | called)
        unplaced = {
            name
            for name in called.intersection(functions)
            if placed(functions[name], False, level) is None
        }
        if not unplaced:
            return replace(
                module,
                functions=functions,
                data=(data := _data_used(functions.values(), module.data)),
                data_pages={
                    name: page for name, page in module.data_pages.items() if name in data
                },
                vectors=vectors_used(functions.values(), module.vectors),
                banks={name: page for name, page in module.banks.items() if name in functions},
                windows={
                    name: page for name, page in module.windows.items() if name in functions
                },
                floating=tuple(
                    name
                    for name in module.floating
                    if name in functions and name in kept | called
                ),
            )
        called -= unplaced


def _optimized(
    module: Module, kept: frozenset[str], kept_everywhere: frozenset[str]
) -> dict[str, Function]:
    inliner = _Inliner(module, kept, kept_everywhere)
    functions: dict[str, Function] = {}
    pending = [ENTRY]
    while pending:
        name = pending.pop()
        if name not in functions:
            functions[name] = tidied(expanded(tidied(inliner.inlined(name))))
            needed = (*_callees(functions[name]), *words_referred_to(functions[name]))
            pending += [word for word in needed if word in module.functions]
    return _knowing_their_reentry(functions, module.vectors)


def _knowing_their_reentry(
    functions: dict[str, Function], vectors: Iterable[str]
) -> dict[str, Function]:
    """Each word with the callees through which it can be entered again."""
    leads_to = _leads_to(functions, vectors)
    return {
        name: replace(function, reentered_through=_ways_back(name, leads_to))
        for name, function in functions.items()
    }


def _leads_to(functions: dict[str, Function], vectors: Iterable[str]) -> dict[str, set[str]]:
    """Where a call of each word or vector can go next. A vector leads to
    every word whose address some word takes, since any IS may have set it."""
    set_by_is = {word for function in functions.values() for word in words_referred_to(function)}
    steps = {name: set(_callees(function)) for name, function in functions.items()}
    return steps | {vector: set(set_by_is) for vector in vectors}


def _ways_back(name: str, leads_to: dict[str, set[str]]) -> frozenset[str]:
    return frozenset(
        callee for callee in leads_to[name] if name in _reached_from(callee, leads_to)
    )


def _reached_from(start: str, leads_to: dict[str, set[str]]) -> set[str]:
    """`start` and everything a call of it can lead to."""
    reached: set[str] = set()
    pending = [start]
    while pending:
        name = pending.pop()
        if name not in reached:
            reached.add(name)
            pending += leads_to.get(name, ())
    return reached


def _worth_calling(module: Module, limit: int | None) -> frozenset[str]:
    """Words used in several places that are larger than `limit` instructions
    and pass no more than three values each way."""
    if limit is None:
        return frozenset()
    sites = Counter(
        callee for function in module.functions.values() for callee in _callees(function)
    )
    return frozenset(
        name
        for name, function in module.functions.items()
        if sites[name] > 1
        and _instruction_count(function) > limit
        and max(len(function.params), function.result_count) <= MOST_VALUES_IN_REGISTERS
    )


def _instruction_count(function: Function) -> int:
    return sum(len(block.instructions) for block in function.blocks)


def _callees(function: Function) -> list[str]:
    """The words a word calls. A routine of the runtime is not a word."""
    return [
        i.callee
        for block in function.blocks
        for i in block.instructions
        if isinstance(i, Call) and not is_routine(i.callee)
    ]


def _recursive(module: Module) -> frozenset[str]:
    """Words that can reach themselves through calls; these keep their calls."""
    return frozenset(name for name in module.functions if reaches_itself(name, module.functions))


def _data_used(
    functions: Iterable[Function], data: dict[str, bytes]
) -> dict[str, bytes]:
    labels = {
        label_of(i.value)
        for function in functions
        for block in function.blocks
        for i in block.instructions
        if isinstance(i, Const) and is_place(i.value)
    }
    return {name: content for name, content in data.items() if data_label(name) in labels}


class _Inliner:
    """`kept` are the words that stay calls; those not in `kept_everywhere`
    stay calls only because they run with a page of their own."""

    def __init__(
        self, module: Module, kept: frozenset[str], kept_everywhere: frozenset[str]
    ) -> None:
        self._module = module
        self._kept = kept
        self._kept_everywhere = kept_everywhere
        self._done: dict[str, Function] = {}

    def inlined(self, name: str) -> Function:
        if name not in self._done:
            function = self._module.functions[name]
            kept = (self._kept - self._seeing_the_page_of(name)) | set(self._module.vectors)
            while (site := _first_call(function, kept)) is not None:
                function = _inlined(function, site, self.inlined(site[2].callee))
            self._done[name] = function
        return self._done[name]

    def _seeing_the_page_of(self, name: str) -> frozenset[str]:
        """The words `name` can have written into it though they run with a
        page of their own: those that run with the same page as it does."""
        module = self._module
        seen = module.page_seen_by(name)
        if seen is None:
            return frozenset()
        alike = {
            word for word in (*module.banks, *module.windows) if module.page_seen_by(word) == seen
        }
        return frozenset(alike) - self._kept_everywhere


CallSite = tuple[int, int, Call]


def _first_call(function: Function, kept: frozenset[str]) -> CallSite | None:
    for block_index, block in enumerate(function.blocks):
        for index, instruction in enumerate(block.instructions):
            if not isinstance(instruction, Call) or is_routine(instruction.callee):
                continue
            if instruction.callee not in kept:
                return block_index, index, instruction
    return None


def _inlined(function: Function, site: CallSite, callee: Function) -> Function:
    block_index, index, call = site
    block = function.blocks[block_index]
    prefix = inlined_prefix(callee.name, len(function.blocks))
    after_call = f"{prefix}return"
    before = replace(
        block,
        instructions=block.instructions[:index],
        terminator=Jump(prefix + callee.blocks[0].name, ()),
    )
    after = Block(
        after_call, call.results, block.instructions[index + 1 :], block.terminator
    )
    body = _copied_blocks(callee, call, prefix, after_call, fresh_ids(function))
    blocks = (
        *function.blocks[:block_index],
        before,
        *body,
        after,
        *function.blocks[block_index + 1 :],
    )
    return replace(function, blocks=blocks)


def _copied_blocks(
    callee: Function, call: Call, prefix: str, after_call: str, ids: Iterator[int]
) -> list[Block]:
    renamed = dict(zip(callee.params, call.arguments, strict=True))

    def rename(value: Value) -> Value:
        if value not in renamed:
            renamed[value] = Value(next(ids))
        return renamed[value]

    def terminator(original: Terminator) -> Terminator:
        match with_operands(original, rename):
            case Return(values):
                return Jump(after_call, values)
            case Jump(target, arguments):
                return Jump(prefix + target, arguments)
            case BranchIfZero(value, if_zero, otherwise):
                return BranchIfZero(value, prefix + if_zero, prefix + otherwise)

    return [
        Block(
            prefix + block.name,
            tuple(map(rename, block.params)),
            tuple(
                with_results(with_operands(i, rename), rename)
                for i in block.instructions
            ),
            terminator(block.terminator),
        )
        for block in callee.blocks
    ]


def tidied(function: Function) -> Function:
    while True:
        improved = _without_dead_code(
            _with_merged_blocks(_with_direct_branches(_simplified(function)))
        )
        if improved == function:
            return function
        function = improved


def _simplified(function: Function) -> Function:
    return _Simplifier(function).run()


class _Simplifier:
    """Tracks every value as base + offset, folding chains of constant
    add/sub. A link of a chain that something else reads is left standing:
    stepping on from it costs no register, and reaching past it to the base
    would keep the base alive beside it."""

    def __init__(self, function: Function) -> None:
        self._function = function
        self._ids = fresh_ids(function)
        self._affine: dict[Value, Affine] = {}
        self._alias: dict[Value, Value] = {}
        self._places: dict[Value, Place] = {}
        self._uses = _use_counts(function)

    def run(self) -> Function:
        blocks = tuple(self._block(b) for b in loop_order(self._function))
        return replace(self._function, blocks=blocks)

    def _block(self, block: Block) -> Block:
        instructions: list[Instruction] = []
        for instruction in block.instructions:
            instructions.extend(
                self._instruction(with_operands(instruction, self._resolve))
            )
        terminator = with_operands(block.terminator, self._resolve)
        return replace(block, instructions=tuple(instructions), terminator=terminator)

    def _resolve(self, value: Value) -> Value:
        return self._alias.get(value, value)

    def _instruction(self, instruction: Instruction) -> list[Instruction]:
        match instruction:
            case Const(result, int(value)):
                self._affine[result] = (None, value)
                return [instruction]
            case Const(result, place):
                self._places[result] = place
                return [instruction]
            case Binary():
                return self._binary(instruction)
            case Unary(op) if op in FOLDED_OF_ONE:
                return self._unary(instruction)
            case Call(callee, returned, (left, right)) if is_routine(callee):
                return [instruction] if ROUTINES[callee].acts else self._routine_call(instruction)
            case _:
                return [instruction]

    def _binary(self, binary: Binary) -> list[Instruction]:
        left, right = self._affine_of(binary.left), self._affine_of(binary.right)
        place = self._moved_place(binary, left, right)
        if place is not None:
            self._places[binary.result] = place
            return [Const(binary.result, place)]
        folded = self._folded(binary.op, left, right)
        if folded is not None:
            self._affine[binary.result] = (None, folded)
            return [Const(binary.result, folded)]
        combined = _combined(binary.op, left, right)
        if combined is None:
            return [binary]
        base, offset = combined[0], combined[1] % CELL_MODULUS
        self._affine[binary.result] = (base, offset)
        if base is None:
            return [Const(binary.result, offset)]
        if offset == 0:
            self._alias[binary.result] = base
            return []
        if base == binary.left and right[0] is None:
            return [binary]
        if self._steps_on_from_a_value_in_use(binary, left, right):
            return [binary]
        return self._offset_from(binary.result, base, offset)

    def _unary(self, unary: Unary) -> list[Instruction]:
        """A constant halved or rotated is a constant."""
        base, value = self._affine_of(unary.operand)
        if base is not None:
            return [unary]
        folded = FOLDED_OF_ONE[unary.op](value)
        self._affine[unary.result] = (None, folded)
        return [Const(unary.result, folded)]

    def _steps_on_from_a_value_in_use(self, binary: Binary, left: Affine, right: Affine) -> bool:
        """Whether this adds a constant to a link that has another reader."""
        stepped = binary.left if right[0] is None else binary.right
        return self._uses[stepped] > 1

    def _moved_place(self, binary: Binary, left: Affine, right: Affine) -> Place | None:
        """The address a label and a number add up to, which the assembler
        can work out: label + n, n + label or label - n."""
        if binary.op == "add" and binary.right in self._places and left[0] is None:
            return moved(self._places[binary.right], left[1])
        if binary.op not in ("add", "sub") or binary.left not in self._places or right[0] is not None:
            return None
        return moved(self._places[binary.left], right[1] if binary.op == "add" else -right[1])

    def _routine_call(self, call: Call) -> list[Instruction]:
        """A routine called with two constants gives constants, unless it
        would divide by zero."""
        left, right = map(self._affine_of, call.arguments)
        folded = [self._folded(op, left, right) for op in ROUTINES[call.callee].returns]
        if None in folded:
            return [call]
        self._affine.update((result, (None, value)) for result, value in zip(call.results, folded))
        return [Const(result, value) for result, value in zip(call.results, folded)]

    def _folded(self, op: str, left: Affine, right: Affine) -> int | None:
        """What an operation on two constants comes to; division by zero is left
        for the machine."""
        if op not in FOLDED or left[0] is not None or right[0] is not None:
            return None
        return FOLDED[op](left[1], right[1])

    def _affine_of(self, value: Value) -> Affine:
        return self._affine.get(value, (value, 0))

    def _offset_from(self, result: Value, base: Value, offset: int) -> list[Instruction]:
        op, amount = (
            ("add", offset)
            if offset <= LARGEST_ADDEND
            else ("sub", CELL_MODULUS - offset)
        )
        constant = Value(next(self._ids))
        self._affine[constant] = (None, amount)
        return [Const(constant, amount), Binary(op, result, base, constant)]


def _use_counts(function: Function) -> Counter[Value]:
    return Counter(
        value
        for block in function.blocks
        for item in (*block.instructions, block.terminator)
        for value in operands(item)
    )


def _combined(op: str, left: Affine, right: Affine) -> Affine | None:
    (left_base, left_offset), (right_base, right_offset) = left, right
    if op == "add":
        if right_base is None:
            return left_base, left_offset + right_offset
        if left_base is None:
            return right_base, left_offset + right_offset
    if op == "sub":
        if right_base is None:
            return left_base, left_offset - right_offset
        if left_base == right_base:
            return None, left_offset - right_offset
    return None


def _with_direct_branches(function: Function) -> Function:
    """Sends control straight to where it ends up: a jump handing a flag to a
    block that only tests it branches itself, and nothing stops at a block that
    only jumps on."""
    return _reachable(_past_forwarding_blocks(_through_flag_tests(function)))


def _with_terminators(
    function: Function, rewritten: Callable[[Terminator], Terminator]
) -> Function:
    blocks = tuple(
        replace(block, terminator=rewritten(block.terminator))
        for block in function.blocks
    )
    return replace(function, blocks=blocks)


def _reachable(function: Function) -> Function:
    reached = {block.name for block in reverse_postorder(function)}
    blocks = tuple(block for block in function.blocks if block.name in reached)
    return replace(function, blocks=blocks)


def _through_flag_tests(function: Function) -> Function:
    tests = _flag_tests(function)
    constants = _integer_constants(function)

    def decided(jump: Jump) -> Terminator:
        test = tests[jump.target]
        (flag,) = jump.arguments
        if flag not in constants:
            return replace(test, value=flag)
        return Jump(test.otherwise if constants[flag] else test.if_zero, ())

    def rewritten(terminator: Terminator) -> Terminator:
        if isinstance(terminator, Jump) and terminator.target in tests:
            return decided(terminator)
        return terminator

    return _with_terminators(function, rewritten)


def _flag_tests(function: Function) -> dict[str, BranchIfZero]:
    """Blocks that do nothing but test their one parameter, read nowhere else."""
    uses = Counter(
        value
        for block in function.blocks
        for item in (*block.instructions, block.terminator)
        for value in operands(item)
    )
    return {
        block.name: block.terminator
        for block in function.blocks[1:]
        if not block.instructions
        and isinstance(block.terminator, BranchIfZero)
        and block.params == (block.terminator.value,)
        and uses[block.terminator.value] == 1
    }


def _integer_constants(function: Function) -> dict[Value, int]:
    return {
        i.result: i.value
        for block in function.blocks
        for i in block.instructions
        if isinstance(i, Const) and isinstance(i.value, int)
    }


def _past_forwarding_blocks(function: Function) -> Function:
    onward = {
        block.name: block.terminator.target
        for block in function.blocks[1:]
        if _only_jumps_on(block)
    }

    def destination(name: str) -> str:
        passed: set[str] = set()
        while name in onward and name not in passed:
            passed.add(name)
            name = onward[name]
        return name

    def rewritten(terminator: Terminator) -> Terminator:
        match terminator:
            case Jump(target, ()):
                return Jump(destination(target), ())
            case BranchIfZero(value, if_zero, otherwise):
                return _branch_or_jump(value, destination(if_zero), destination(otherwise))
            case _:
                return terminator

    return _with_terminators(function, rewritten)


def _only_jumps_on(block: Block) -> bool:
    return (
        not block.params
        and not block.instructions
        and isinstance(block.terminator, Jump)
        and not block.terminator.arguments
    )


def _branch_or_jump(value: Value, if_zero: str, otherwise: str) -> Terminator:
    if if_zero == otherwise:
        return Jump(if_zero, ())
    return BranchIfZero(value, if_zero, otherwise)


def _with_merged_blocks(function: Function) -> Function:
    while (pair := _mergeable(function)) is not None:
        function = _merged(function, *pair)
    return function


def _mergeable(function: Function) -> tuple[Block, Block, tuple[Value, ...]] | None:
    """A block and the one it alone jumps to."""
    entry = function.blocks[0].name
    incoming = Counter(
        target for block in function.blocks for target in successors(block.terminator)
    )
    by_name = {block.name: block for block in function.blocks}
    for block in function.blocks:
        match block.terminator:
            case Jump(target, arguments) if (
                incoming[target] == 1 and target not in (entry, block.name)
            ):
                return block, by_name[target], arguments
    return None


def _merged(
    function: Function, first: Block, second: Block, arguments: tuple[Value, ...]
) -> Function:
    joined = replace(
        first,
        instructions=first.instructions + second.instructions,
        terminator=second.terminator,
    )
    blocks = tuple(
        joined if block is first else block
        for block in function.blocks
        if block is not second
    )
    mapping = dict(zip(second.params, arguments, strict=True))
    return substituted(replace(function, blocks=blocks), mapping)


def _without_dead_code(function: Function) -> Function:
    """Drops what nothing observes, block parameters that only feed themselves included."""
    live = _live_values(function)
    entry = function.blocks[0].name
    kept = {
        block.name: [
            index
            for index, param in enumerate(block.params)
            if param in live or block.name == entry
        ]
        for block in function.blocks
    }

    def terminator(original: Terminator) -> Terminator:
        if isinstance(original, Jump):
            arguments = tuple(original.arguments[i] for i in kept[original.target])
            return replace(original, arguments=arguments)
        return original

    blocks = tuple(
        replace(
            block,
            params=tuple(block.params[i] for i in kept[block.name]),
            instructions=tuple(
                i
                for i in block.instructions
                if isinstance(i, HasEffects) or live.intersection(results(i))
            ),
            terminator=terminator(block.terminator),
        )
        for block in function.blocks
    )
    return replace(function, blocks=blocks)


def _live_values(function: Function) -> set[Value]:
    feeds: dict[Value, list[Value]] = {}
    pending: list[Value] = []
    params = {block.name: block.params for block in function.blocks}
    for block in function.blocks:
        for instruction in block.instructions:
            if isinstance(instruction, HasEffects):
                pending += operands(instruction)
            for result in results(instruction):
                feeds.setdefault(result, []).extend(operands(instruction))
        match block.terminator:
            case Jump(target, arguments):
                for param, argument in zip(params[target], arguments, strict=True):
                    feeds.setdefault(param, []).append(argument)
            case other:
                pending += operands(other)
    live: set[Value] = set()
    while pending:
        value = pending.pop()
        if value not in live:
            live.add(value)
            pending += feeds.get(value, [])
    return live
