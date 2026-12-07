"""Register allocation over HL, DE, BC and their halves by graph colouring.

Values that do not fit are moved to static slots one at a time; a function
that still cannot be allocated is reported and the caller falls back to slots
for everything.
"""

from collections.abc import Iterator
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from functools import lru_cache
from heapq import heapify, heappop, heappush
from itertools import count

from zf80.addresses import is_place
from zf80.ir import (
    Binary,
    Block,
    BranchIfZero,
    Call,
    Const,
    Function,
    Instruction,
    Jump,
    Return,
    Load8,
    Load16,
    LoadSlot,
    Pop,
    Push,
    Store8,
    Store16,
    StoreSlot,
    Terminator,
    Unary,
    Value,
    defined_values,
    operands,
    results,
    successors,
    with_operands,
    with_results,
)
from zf80.bytewise import (
    BYTE,
    CARRIES,
    CARRY,
    CELL_LOGIC,
    COMPARE,
    COMPARISONS,
    ORDERINGS,
    STEP,
    THROUGH_HL,
    ByteFacts,
    byte_facts,
    path,
    steps_in_place,
)
from zf80.labels import spill_slot
from zf80.loops import loop_depths
from zf80.ranges import unsigned_comparisons, value_ranges
from zf80.runtime import argument_registers, pairs_changed_by, routine_called
from zf80.liveness import backwards, live_before_instructions, live_out

REGISTERS = ("HL", "DE", "BC")
DEFAULT_ORDER = ("BC", "DE", "HL")
ACCUMULATOR = "HL"
ABI_REGISTERS = ("HL", "DE", "BC")
COMMUTATIVE = ("add", "and", "or", "xor", "eq")
OTHER_PAIRS = ("DE", "BC")
SINGLES = ("C", "B", "E", "D", "L", "H")
PAIR_OF = {"H": "HL", "L": "HL", "D": "DE", "E": "DE", "B": "BC", "C": "BC"}
LOW_OF = {"HL": "L", "DE": "E", "BC": "C"}
OVERLAPS = {pair: {pair, *(s for s in SINGLES if PAIR_OF[s] == pair)} for pair in REGISTERS} | {
    single: {single, PAIR_OF[single]} for single in SINGLES
}
SPILL_LIMIT = 64
JUST_PLACED = 8
BYTE_MAX = 0xFF
LOOP_WEIGHT = 8
BITWISE = ("and", "or", "xor")


@dataclass(frozen=True)
class Allocation:
    function: Function
    registers: dict[Value, str]
    immediates: dict[Value, int | str]
    byte_steps: frozenset[Value]
    facts: ByteFacts
    fused: frozenset[Value]
    saved: dict[Call, tuple[Value, ...]]
    is_entry: bool
    spill_slots: tuple[str, ...] = ()
    unsigned: frozenset[Value] = frozenset()
    halved_steps: dict[Value, Value] = field(default_factory=dict)

    def path(self, binary: Binary) -> str:
        return path(binary, self.facts, self.immediates)


@dataclass(frozen=True)
class Routines:
    """How calls to runtime routines are allowed for. `compact` says which
    spelling of the routines the program gets, since the compact ones count
    in B. With `hold`, a value wanted after a routine stays in a register
    where the routine leaves a pair for it; otherwise it is parked on the
    stack as it is round a word."""

    compact: bool = False
    hold: bool = False

    def pairs_through(self, call: Call, value: Value | None = None) -> tuple[str, ...]:
        """The pairs that are after the call what they were before it, with
        `value` in them: those the callee does not change and nothing else
        is passed in."""
        changed = pairs_changed_by(call.callee, self.compact)
        passed = dict(zip(argument_registers(call.callee, ABI_REGISTERS), call.arguments))
        return tuple(
            pair
            for pair in DEFAULT_ORDER
            if pair not in changed and passed.get(pair, value) == value
        )

    def parked(self, call: Call, wanted_after: list[Value], held_anyway: int) -> list[Value]:
        """Those of `wanted_after`, listed from the first that could be
        parked, that go on the stack. A value passed in a pair the callee
        keeps stays there, and the pairs nothing is passed in take the last
        of the others, after the `held_anyway` values no stack can take."""
        if not self.hold:
            return wanted_after
        free = self.pairs_through(call)
        others = [value for value in wanted_after if self.pairs_through(call, value) == free]
        room = max(0, len(free) - held_anyway)
        return others[: max(0, len(others) - room)]

    def holds_through(self, call: Call) -> bool:
        return self.hold and any(self.pairs_through(call, value) for value in (None, *call.arguments))


def allocate(
    function: Function,
    is_entry: bool = True,
    addresses_may_stay_in_hl: bool = False,
    routines: Routines = Routines(),
) -> Allocation | None:
    """Assigns registers, or returns None when three pairs are not enough.

    A word other than the entry passes its inputs and results in HL, DE and BC.
    Values are moved to memory one at a time until the rest fit; afterwards each
    is tried back in a register, the most used first, because a later choice
    often makes an earlier one unnecessary.

    A cell is reached through HL. An address normally lives elsewhere and
    lends each access a copy, which leaves HL to arithmetic; allowed to stay
    in HL, it shares the register with those copies.
    """
    widest = max(len(function.params), 0 if is_entry else function.result_count)
    if widest > len(ABI_REGISTERS):
        return None
    attempt = _Attempt(function, is_entry, addresses_may_stay_in_hl, routines)
    allocation, victims = attempt.run((), may_spill=True)
    if allocation is None:
        return None
    cost = _access_costs(function)
    for victim in sorted(victims, key=lambda v: (-cost[v], v.id)):
        fewer = tuple(v for v in victims if v != victim)
        retried, _ = attempt.run(fewer, may_spill=False)
        if retried is not None:
            allocation, victims = retried, fewer
    return allocation


@lru_cache(maxsize=JUST_PLACED)
def _read_off(function: Function) -> tuple[frozenset[Value], frozenset[Value]]:
    """The values that fit a byte and the comparisons the carry answers. A
    word is placed several ways one after another, and these are the same
    each time."""
    known_bytes = frozenset(
        v for v, (_, high) in value_ranges(function).items() if high <= BYTE_MAX
    )
    return known_bytes, unsigned_comparisons(function)


class _Attempt:
    """One function's allocation, repeatable with a chosen set of values in memory."""

    def __init__(
        self,
        function: Function,
        is_entry: bool,
        addresses_may_stay_in_hl: bool = False,
        routines: Routines = Routines(),
    ) -> None:
        self._function = function
        self._is_entry = is_entry
        self._addresses_may_stay_in_hl = addresses_may_stay_in_hl
        self._routines = routines
        self._known_bytes, self._unsigned = _read_off(function)

    def run(
        self, forced: tuple[Value, ...], may_spill: bool
    ) -> tuple[Allocation | None, tuple[Value, ...]]:
        function = self._function
        legal, immediates = _legalised(function)
        ids = count(
            max(v.id for v in (*defined_values(legal), *immediates, Value(0))) + 1
        )
        legal = _split_around_calls(legal, immediates, ids, self._routines)
        slots: list[str] = []
        temporaries: set[Value] = set()
        victims: list[Value] = []
        pending = list(forced)
        for _ in range(SPILL_LIMIT):
            victim = None
            if pending:
                victim = pending.pop(0)
                if victim not in set(defined_values(legal)) | set(immediates):
                    return None, ()
            else:
                counters = byte_counter_steps(legal, immediates, self._known_bytes)
                byte_steps = frozenset(counters)
                legal = _with_steps_last(legal, byte_steps)
                facts = byte_facts(legal, immediates, self._known_bytes)
                fused = _fused_comparisons(legal) | _fused_byte_tests(
                    legal, immediates, facts
                )
                widened = _widened_for_cold_reads(
                    legal, immediates, facts, counters, ids
                )
                if widened is not None:
                    legal = widened
                    continue
                single = _single_register_values(
                    legal, immediates, facts, counters, fused
                )
                constraints = _Constraints(
                    legal,
                    immediates,
                    facts,
                    fused,
                    self._is_entry,
                    single,
                    self._addresses_may_stay_in_hl,
                    self._routines,
                )
                registers, stuck = _coloured(constraints)
                if registers is not None:
                    allocation = Allocation(
                        legal,
                        registers,
                        immediates,
                        byte_steps,
                        facts,
                        fused,
                        constraints.saved,
                        self._is_entry,
                        tuple(slots),
                        self._unsigned,
                        halved_counter_steps(legal, immediates),
                    )
                    return allocation, tuple(victims)
                if not may_spill:
                    return None, ()
                victim = _spill_candidate(stuck, constraints, temporaries, legal)
                if victim is None:
                    return None, ()
            spill = _Spill(victim, spill_slot(function.name, victim), immediates, ids)
            legal = spill.applied_to(legal)
            temporaries |= spill.temporaries
            victims.append(victim)
            if spill.uses_slot:
                slots.append(spill_slot(function.name, victim))
        return None, ()


def _split_around_calls(
    function: Function, immediates: dict[Value, int | str], ids, routines: Routines
) -> Function:
    """Parks values on the stack across calls instead of holding a pair for them.

    A value needed after a call, and only within the same block, is pushed
    just before its last use ahead of the call and popped into a new value
    afterwards. Its register is free in between, so that last use can
    overwrite it, and the copy that comes back may land in any pair.

    A routine may leave pairs as they were, and then some of the values can
    stay where they are instead.
    """
    after_block = live_out(function, immediates)
    blocks = tuple(
        _split_block(block, after_block[block.name], immediates, ids, routines)
        for block in function.blocks
    )
    return replace(function, blocks=blocks)


def _split_block(
    block: Block, live_after_block: frozenset[Value], immediates, ids, routines: Routines
) -> Block:
    instructions = list(block.instructions)
    terminator = block.terminator
    index = 0
    while index < len(instructions):
        call = instructions[index]
        if isinstance(call, Call) and not _keeps_everything(call):
            rest = replace(
                block,
                instructions=tuple(instructions[index + 1 :]),
                terminator=terminator,
            )
            needed = live_before_instructions(rest, live_after_block, immediates)
            needed -= set(call.results)
            within_the_block = sorted(
                needed - live_after_block,
                key=lambda v: (_parking_place(instructions, index, v), v.id),
            )
            parked = routines.parked(call, within_the_block, len(needed & live_after_block))
            back = {value: Value(next(ids)) for value in parked}
            head = instructions[: index + 1]
            for value in reversed(parked):
                head.insert(_parking_place(instructions, index, value), Push(value))
            pops = [Pop(back[value]) for value in reversed(parked)]
            rename = lambda value, back=back: back.get(value, value)  # noqa: E731
            tail = [with_operands(item, rename) for item in instructions[index + 1 :]]
            terminator = with_operands(terminator, rename)
            instructions = [*head, *pops, *tail]
            index = len(head) + len(pops) - 1
        index += 1
    return replace(block, instructions=tuple(instructions), terminator=terminator)


def _keeps_everything(call: Call) -> bool:
    """Whether the call is to a routine that changes no register or flag,
    so nothing has to be put out of its way."""
    routine = routine_called(call.callee)
    return routine is not None and routine.keeps_everything


def _parking_place(instructions: list[Instruction], call: int, value: Value) -> int:
    """Where to push `value` ahead of the call: before its last use, if nothing
    else touches the stack between that use and the call."""
    for index in range(call - 1, -1, -1):
        item = instructions[index]
        if isinstance(item, Call | Push | Pop) or value in results(item):
            break
        if value in operands(item):
            return index
    return call


def _spill_candidate(
    stuck: Value,
    constraints: "_Constraints",
    temporaries: set[Value],
    function: Function,
) -> Value | None:
    """Picks what to move to memory among the values competing with `stuck`.

    The best victim is cheap to keep in memory and frees a register for many
    others: the lowest access cost per value it interferes with.
    """
    cost = _access_costs(function)
    candidates = ({stuck} | constraints.interferes[stuck]) - temporaries
    return min(
        candidates,
        key=lambda v: (cost[v] / (len(constraints.interferes[v]) + 1), v.id),
        default=None,
    )


def _access_costs(function: Function) -> Counter[Value]:
    """How often each value is read or written, weighting each loop level by 8."""
    depths = loop_depths(function)
    cost: Counter[Value] = Counter()
    for block in function.blocks:
        weight = LOOP_WEIGHT ** depths[block.name]
        for value in block.params:
            cost[value] += weight
        for item in (*block.instructions, block.terminator):
            for value in operands(item):
                cost[value] += weight
            if not isinstance(item, Terminator):
                for value in results(item):
                    cost[value] += weight
    return cost


class _Spill:
    """Rewrites a function so one value lives in a static slot.

    Each read loads a short-lived copy just before it and each definition
    stores just after. A block parameter stops being a parameter: every
    jump into the block stores the argument instead. A read right after the
    definition uses the defined copy, and a constant is loaded afresh at
    each read instead of being kept in a slot.
    """

    def __init__(
        self, victim: Value, slot: str, immediates: dict[Value, int | str], ids
    ) -> None:
        self._victim = victim
        self._slot = slot
        self._immediates = immediates
        self._ids = ids
        self.temporaries: set[Value] = set()
        self.uses_slot = True
        self._constant: int | str | None = None

    def applied_to(self, function: Function) -> Function:
        for block in function.blocks:
            for item in block.instructions:
                if isinstance(item, Const) and item.result == self._victim:
                    self._constant = item.value
                    self.uses_slot = False
        params = {block.name: block.params for block in function.blocks}
        blocks = [self._block(block, params) for block in function.blocks]
        if self._victim not in function.params:
            return replace(function, blocks=tuple(blocks))
        arriving = self._temporary()
        blocks[0] = replace(
            blocks[0],
            instructions=(StoreSlot(arriving, self._slot), *blocks[0].instructions),
        )
        renamed = tuple(arriving if p == self._victim else p for p in function.params)
        return replace(function, params=renamed, blocks=tuple(blocks))

    def _temporary(self) -> Value:
        value = Value(next(self._ids))
        self.temporaries.add(value)
        return value

    def _block(self, block: Block, params: dict[str, tuple[Value, ...]]) -> Block:
        instructions: list[Instruction] = []
        fresh: Value | None = None
        for item in block.instructions:
            if fresh is not None and self._victim in operands(item):
                item = with_operands(item, self._replaced_by(fresh))
            emitted = self._instruction(item)
            fresh = (
                emitted[-1].value
                if emitted and isinstance(emitted[-1], StoreSlot)
                and emitted[-1].slot == self._slot
                else None
            )
            instructions += emitted
        terminator, stored = self._edge(block.terminator, params)
        if self._victim in operands(terminator):
            loaded = self._loaded(instructions)
            terminator = with_operands(terminator, self._replaced_by(loaded))
        for argument in stored:
            if argument in self._immediates:
                constant = self._temporary()
                instructions.append(Const(constant, self._immediates[argument]))
                argument = constant
            instructions.append(StoreSlot(argument, self._slot))
        return Block(
            block.name,
            tuple(p for p in block.params if p != self._victim),
            tuple(instructions),
            terminator,
        )

    def _instruction(self, item: Instruction) -> list[Instruction]:
        emitted: list[Instruction] = []
        if isinstance(item, Const) and item.result == self._victim:
            return []
        if self._victim in operands(item):
            item = with_operands(item, self._replaced_by(self._loaded(emitted)))
        if self._victim not in results(item):
            return [*emitted, item]
        defined = self._temporary()
        item = with_results(item, self._replaced_by(defined))
        return [*emitted, item, StoreSlot(defined, self._slot)]

    def _edge(
        self, terminator: Terminator, params: dict[str, tuple[Value, ...]]
    ) -> tuple[Terminator, list[Value]]:
        """Drops the argument for a spilled parameter; returns it to be stored."""
        if not isinstance(terminator, Jump) or self._victim not in params[terminator.target]:
            return terminator, []
        index = params[terminator.target].index(self._victim)
        passed = terminator.arguments[index]
        kept = terminator.arguments[:index] + terminator.arguments[index + 1 :]
        stored = [] if passed == self._victim else [passed]
        return replace(terminator, arguments=kept), stored

    def _loaded(self, instructions: list[Instruction]) -> Value:
        loaded = self._temporary()
        if self._constant is None:
            instructions.append(LoadSlot(loaded, self._slot))
        else:
            instructions.append(Const(loaded, self._constant))
        return loaded

    def _replaced_by(self, replacement: Value):
        return lambda value: replacement if value == self._victim else value


class _ByteUses:
    """Tells which definitions and uses can work with a single 8-bit register."""

    def __init__(
        self,
        immediates: dict[Value, int | str],
        facts: ByteFacts,
        counters: dict[Value, tuple[Value, int]],
    ) -> None:
        self._immediates = immediates
        self._facts = facts
        self._counters = counters
        self.counting = set(counters) | {counter for counter, _ in counters.values()}
        small = {
            value
            for step, (counter, start) in counters.items()
            if start <= 255
            for value in (step, counter)
        }
        self.bytes = facts.byte | small

    def defined_narrowly(self, item: Instruction) -> bool:
        match item:
            case Const(_, value):
                return isinstance(value, int)
            case Load8() | Unary("rol8"):
                return True
            case Binary(_, result):
                kind = path(item, self._facts, self._immediates)
                return kind in (BYTE, CARRY) or (
                    kind == STEP
                    and (result in self._facts.low_only or result in self._counters)
                )
            case _:
                return False

    def read_narrowly(self, item: Instruction | Terminator, value: Value) -> bool:
        match item:
            case Binary(_, _, left):
                kind = path(item, self._facts, self._immediates)
                return (
                    kind == BYTE
                    or (kind == STEP and value == left)
                    or (kind in (COMPARE, CELL_LOGIC, CARRY) and value in self.bytes)
                )
            case Unary("rol8" | "widen" | "copy") | Jump():
                return True
            case Store8(stored, address):
                return value == stored and value != address
            case Store16(stored, address):
                return value == stored and value != address and value in self.bytes
            case BranchIfZero():
                return value in self.bytes or value in self.counting
            case _:
                return False


def _single_register_values(
    function: Function,
    immediates: dict[Value, int | str],
    facts: ByteFacts,
    counters: dict[Value, tuple[Value, int]],
    fused: frozenset[Value],
) -> frozenset[Value]:
    """Values that fit one 8-bit register and are only used where one will do."""
    uses = _ByteUses(immediates, facts, counters)
    wide = set(function.params) | set(immediates) | facts.in_a | fused
    params = {block.name: block.params for block in function.blocks}
    for block in function.blocks:
        if isinstance(block.terminator, Jump):
            passed = zip(block.terminator.arguments, params[block.terminator.target])
            wide.update(
                param
                for argument, param in passed
                if is_place(immediates.get(argument))
            )
        for item in block.instructions:
            if not uses.defined_narrowly(item):
                wide.update(results(item))
        for item in (*block.instructions, block.terminator):
            wide.update(v for v in operands(item) if not uses.read_narrowly(item, v))
    candidates = facts.byte | facts.low_only | uses.counting
    wide |= set(defined_values(function)) - candidates
    for group in _move_groups(function, immediates, facts):
        if group & wide:
            wide |= group
    return frozenset(v for v in defined_values(function) if v not in wide)


def _widened_for_cold_reads(
    function: Function,
    immediates: dict[Value, int | str],
    facts: ByteFacts,
    counters: dict[Value, tuple[Value, int]],
    ids,
) -> Function | None:
    """Zero-extends a byte into a fresh pair where it is read as a cell outside
    its hottest loop, so that the byte itself can stay in a single register.

    Returns None when there is nothing to widen.
    """
    uses = _ByteUses(immediates, facts, counters)
    depths = loop_depths(function)
    hottest: Counter[Value] = Counter()
    for block in function.blocks:
        touched = set(block.params)
        for item in (*block.instructions, block.terminator):
            touched.update(operands(item))
            if not isinstance(item, Terminator):
                touched.update(results(item))
        for value in touched:
            hottest[value] = max(hottest[value], depths[block.name])

    changed = False
    blocks = []
    for block in function.blocks:
        instructions: list[Instruction] = []

        def widened(item, instructions=instructions, depth=depths[block.name]):
            nonlocal changed
            replacements = {}
            for value in operands(item):
                cold = depth < hottest[value]
                if cold and value in uses.bytes and not uses.read_narrowly(item, value):
                    replacements[value] = Value(next(ids))
                    instructions.append(Unary("widen", replacements[value], value))
                    changed = True
            return with_operands(item, lambda v: replacements.get(v, v))

        for item in block.instructions:
            instructions.append(widened(item))
        terminator = widened(block.terminator)
        blocks.append(replace(block, instructions=tuple(instructions), terminator=terminator))
    return replace(function, blocks=tuple(blocks)) if changed else None


def _move_groups(
    function: Function, immediates: dict[Value, int | str], facts: ByteFacts
) -> list[set[Value]]:
    """Groups of values that should share a register kind to avoid conversions:
    a block parameter with what is passed to it, and a step with its source."""
    group: dict[Value, set[Value]] = {}

    def join(first: Value, second: Value) -> None:
        merged = group.get(first, {first}) | group.get(second, {second})
        for member in merged:
            group[member] = merged

    params = {block.name: block.params for block in function.blocks}
    for block in function.blocks:
        for item in block.instructions:
            if isinstance(item, Binary) and path(item, facts, immediates) == STEP:
                join(item.result, item.left)
        if isinstance(block.terminator, Jump):
            target = params[block.terminator.target]
            for argument, param in zip(block.terminator.arguments, target):
                if argument not in immediates:
                    join(argument, param)
    return list({id(g): g for g in group.values()}.values())


def _fused_byte_tests(
    function: Function, immediates: dict[Value, int | str], facts: ByteFacts
) -> frozenset[Value]:
    """Byte results computed in A only to be tested for zero by the next branch.

    The operation's own zero flag answers the test, so nothing is stored.
    """
    uses = Counter(
        value
        for block in function.blocks
        for item in (*block.instructions, block.terminator)
        for value in operands(item)
    )
    return frozenset(
        last.result
        for block in function.blocks
        if block.instructions
        and isinstance(block.terminator, BranchIfZero)
        and isinstance(last := block.instructions[-1], Binary | Load8)
        and last.result == block.terminator.value
        and uses[last.result] == 1
        and (
            isinstance(last, Load8)
            or (last.result in facts.byte and path(last, facts, immediates) == BYTE)
        )
    )


def _fused_comparisons(function: Function) -> frozenset[Value]:
    """Comparisons whose only reader is the branch right after them."""
    uses = Counter(
        value
        for block in function.blocks
        for item in (*block.instructions, block.terminator)
        for value in operands(item)
    )
    return frozenset(
        block.instructions[-1].result
        for block in function.blocks
        if block.instructions
        and isinstance(block.terminator, BranchIfZero)
        and isinstance(block.instructions[-1], Binary)
        and block.instructions[-1].op in COMPARISONS
        and block.instructions[-1].result == block.terminator.value
        and uses[block.terminator.value] == 1
    )


def byte_counter_steps(
    function: Function,
    immediates: dict[Value, int],
    known_bytes: frozenset[Value] = frozenset(),
) -> dict[Value, tuple[Value, int]]:
    """Finds loop-counter decrements that an 8-bit DEC can do, zero flag included.

    A counter starting at a constant up to 255, or at any value known to fit a
    byte, keeps a zero high byte. One starting at 256 wraps correctly in a
    byte, as DJNZ does, provided nothing but the loop itself reads it.
    """
    steps: dict[Value, tuple[Value, int]] = {}
    for counter, stepped, begins, only_counts in _counted_loops(function, immediates):
        start = immediates.get(begins, BYTE_MAX if begins in known_bytes else None)
        if isinstance(start, int) and (
            1 <= start <= BYTE_MAX or (start == BYTE_MAX + 1 and only_counts)
        ):
            steps[stepped] = (counter, start)
    return steps


def halved_counter_steps(
    function: Function, immediates: dict[Value, int]
) -> dict[Value, Value]:
    """Decrements of longer constant counts that nothing but the loop reads.

    Such a counter can run as two nested 8-bit counts in the halves of one pair.
    """
    return {
        stepped: counter
        for counter, stepped, begins, only_counts in _counted_loops(function, immediates)
        if only_counts
        and isinstance(immediates.get(begins), int)
        and immediates[begins] > BYTE_MAX + 1
    }


def _counted_loops(
    function: Function, immediates: dict[Value, int]
) -> Iterator[tuple[Value, Value, Value, bool]]:
    """Each counter tested at the top of a loop, with its decrement, the value it
    starts from, and whether the loop alone reads it."""
    uses = Counter(
        value
        for block in function.blocks
        for item in (*block.instructions, block.terminator)
        for value in operands(item)
    )
    decrements = {
        i.result: i.left
        for block in function.blocks
        for i in block.instructions
        if isinstance(i, Binary) and i.op == "sub" and immediates.get(i.right) == 1
    }
    for header in function.blocks:
        counter = _tested_param(header)
        if counter is None:
            continue
        incoming = _incoming(function, header, header.params.index(counter))
        stepped = [v for v in incoming if decrements.get(v) == counter]
        starts = [v for v in incoming if decrements.get(v) != counter]
        if len(stepped) == 1 and len(starts) == 1:
            only_counts = uses[counter] == 2 and uses[stepped[0]] == 1
            yield counter, stepped[0], starts[0], only_counts


def _tested_param(block: Block) -> Value | None:
    terminator = block.terminator
    if (
        not block.instructions
        and isinstance(terminator, BranchIfZero)
        and terminator.value in block.params
    ):
        return terminator.value
    return None


def _incoming(function: Function, target: Block, index: int) -> list[Value]:
    return [
        block.terminator.arguments[index]
        for block in function.blocks
        if isinstance(block.terminator, Jump) and block.terminator.target == target.name
    ]


def _with_steps_last(function: Function, steps: frozenset[Value]) -> Function:
    def reordered(block: Block) -> Block:
        if not isinstance(block.terminator, Jump):
            return block
        read_here = {v for i in block.instructions for v in operands(i)}
        last = [
            i
            for i in block.instructions
            if isinstance(i, Binary)
            and i.result in steps
            and i.result not in read_here
        ]
        rest = [i for i in block.instructions if i not in last]
        return replace(block, instructions=(*rest, *last))

    return replace(function, blocks=tuple(map(reordered, function.blocks)))


def _legalised(function: Function) -> tuple[Function, dict[Value, int]]:
    immediates = {
        i.result: i.value
        for block in function.blocks
        for i in block.instructions
        if isinstance(i, Const)
    }
    ids = count(max((v.id for v in defined_values(function)), default=-1) + 1)
    blocks = tuple(_legal_block(block, immediates, ids) for block in function.blocks)
    return replace(function, blocks=blocks), immediates


def _legal_block(block: Block, immediates: dict[Value, int], ids) -> Block:
    instructions: list[Instruction] = []

    def in_register(value: Value) -> Value:
        if value not in immediates:
            return value
        loaded = Value(next(ids))
        instructions.append(Const(loaded, immediates[value]))
        return loaded

    def in_register_unless_number(value: Value) -> Value:
        return value if isinstance(immediates.get(value), int) else in_register(value)

    def borrowing_hl(address: Value) -> Value:
        """A cell is reached through HL. The access gets a copy of its address
        to put there, so the address itself may live in any pair; where it can
        stay in HL the two share it and the copy costs nothing."""
        copy = Value(next(ids))
        instructions.append(Unary("copy", copy, address))
        return copy

    for instruction in block.instructions:
        match instruction:
            case Binary():
                binary = _constant_on_the_right(instruction, immediates)
                if steps_in_place(binary, immediates):
                    instructions.append(binary)
                elif binary.op in ORDERINGS:
                    instructions.append(binary)
                elif binary.op in COMPARISONS + CARRIES:
                    instructions.append(
                        replace(
                            binary,
                            left=in_register_unless_number(binary.left),
                            right=in_register_unless_number(binary.right),
                        )
                    )
                else:
                    instructions.append(
                        replace(
                            binary,
                            left=in_register(binary.left),
                            right=in_register_unless_number(binary.right),
                        )
                    )
            case Unary(_, _, operand):
                instructions.append(replace(instruction, operand=in_register(operand)))
            case Load8():
                instructions.append(instruction)
            case Store8(value):
                instructions.append(
                    replace(instruction, value=in_register_unless_number(value))
                )
            case Load16(result, address) if address in immediates:
                instructions.append(LoadSlot(result, immediates[address]))
            case Store16(value, address) if address in immediates:
                instructions.append(StoreSlot(in_register(value), immediates[address]))
            case Load16(_, address):
                instructions.append(replace(instruction, address=borrowing_hl(address)))
            case Store16(value, address):
                instructions.append(
                    replace(
                        instruction,
                        value=in_register(value),
                        address=borrowing_hl(address),
                    )
                )
            case Call():
                instructions.append(instruction)
    terminator = block.terminator
    if isinstance(terminator, BranchIfZero):
        terminator = replace(terminator, value=in_register(terminator.value))
    ordered = _branch_comparison_last(_steps_sunk(instructions, immediates), terminator)
    return replace(block, instructions=tuple(ordered), terminator=terminator)


def _branch_comparison_last(
    instructions: list[Instruction], terminator: Terminator
) -> list[Instruction]:
    """Puts the comparison a branch tests right before it, so the two can fuse."""
    if not isinstance(terminator, BranchIfZero):
        return instructions
    read_here = {value for i in instructions for value in operands(i)}
    for comparison in instructions:
        if (
            isinstance(comparison, Binary)
            and comparison.result == terminator.value
            and comparison.result not in read_here
        ):
            rest = [i for i in instructions if i is not comparison]
            return [*rest, comparison]
    return instructions


def _constant_on_the_right(binary: Binary, immediates: dict[Value, int]) -> Binary:
    if binary.op in COMMUTATIVE and binary.left in immediates:
        return replace(binary, left=binary.right, right=binary.left)
    return binary


def _steps_sunk(
    instructions: list[Instruction], immediates: dict[Value, int]
) -> list[Instruction]:
    """Moves each in-place step below the other uses of its source, and no further.

    A step can reuse its source's register only once the source is dead.
    """
    ordered = list(instructions)
    for instruction in instructions:
        if isinstance(instruction, Binary) and steps_in_place(instruction, immediates):
            position = ordered.index(instruction)
            if _last_use(ordered, instruction.left, instruction) > position:
                ordered.remove(instruction)
                source_dead = _last_use(ordered, instruction.left, instruction) + 1
                needed = _first_use(ordered, instruction.result)
                ordered.insert(min(source_dead, needed), instruction)
    return ordered


def _first_use(instructions: list[Instruction], value: Value) -> int:
    for index, instruction in enumerate(instructions):
        if value in operands(instruction):
            return index
    return len(instructions)


def _last_use(
    instructions: list[Instruction], value: Value, apart_from: Instruction
) -> int:
    return max(
        (
            index
            for index, instruction in enumerate(instructions)
            if instruction is not apart_from and value in operands(instruction)
        ),
        default=-1,
    )


class _Constraints:
    def __init__(
        self,
        function: Function,
        immediates: dict[Value, int | str],
        facts: ByteFacts,
        fused: frozenset[Value],
        is_entry: bool,
        single: frozenset[Value] = frozenset(),
        copies_share: bool = False,
        routines: Routines = Routines(),
    ) -> None:
        self._routines = routines
        self._facts = facts
        self._copies_share = copies_share
        self.single = single
        self._is_entry = is_entry
        self._unregistered = set(immediates) | facts.in_a | fused
        self.saved: dict[Call, tuple[Value, ...]] = {}
        self.by_convention: set[Value] = set()
        self.values = [
            v for v in defined_values(function) if v not in self._unregistered
        ]
        self.interferes: dict[Value, set[Value]] = defaultdict(set)
        self.forbidden: dict[Value, set[str]] = defaultdict(set)
        self.preferred: dict[Value, list[Value | str]] = defaultdict(list)
        self._immediates = immediates
        self._params = {block.name: block.params for block in function.blocks}
        after_block = live_out(function, self._unregistered)
        for block in function.blocks:
            self._block(block, after_block[block.name])
        self._inputs(function, after_block)

    def _block(self, block: Block, live_after_block: frozenset[Value]) -> None:
        for item, live_after in backwards(block, live_after_block, self._unregistered):
            if isinstance(item, Jump):
                self._jump(item)
                continue
            if isinstance(item, Return) and not self._is_entry:
                self._wish_abi(item.values)
            if isinstance(item, Terminator):
                continue
            for result in results(item):
                if result not in self._unregistered:
                    self._definition(result, live_after - self._sharing_with(item))
            match item:
                case Binary():
                    self._binary(item, live_after)
                case Unary(_, result, operand):
                    self._prefer_same(result, operand)
                case Load8(_, address) | Store8(_, address):
                    self.preferred[address].append(ACCUMULATOR)
                case Load16(_, address):
                    self.forbidden[address].update(OTHER_PAIRS)
                case Store16(value, address):
                    self.forbidden[address].update(OTHER_PAIRS)
                    if value != address:
                        self.forbidden[value].update(OVERLAPS[ACCUMULATOR])
                case Call(callee, returned, passed):
                    self._wish_abi(passed, argument_registers(callee, ABI_REGISTERS))
                    self._wish_abi(returned)
                    held = () if _keeps_everything(item) else live_after - set(returned)
                    self.saved[item] = tuple(sorted(held, key=lambda v: v.id))
                    for value in self.saved[item]:
                        self._hold_through(item, value, value in live_after_block)
        entering = live_before_instructions(block, live_after_block, self._unregistered)
        for param in block.params:
            self._definition(param, entering | set(block.params))

    def _hold_through(self, call: Call, value: Value, outlives_the_block: bool) -> None:
        """A value that outlives its block is in a register through the
        call in any case, and saved round it if need be, so it only wishes
        for a pair the call leaves as it was. One that could have been
        parked was left in a register to be in such a pair."""
        pairs = self._routines.pairs_through(call, value)
        if outlives_the_block:
            self.preferred[value].extend(pairs)
            return
        for pair in REGISTERS:
            if pair not in pairs:
                self.forbidden[value].update(OVERLAPS[pair])

    def _inputs(
        self, function: Function, after_block: dict[str, frozenset[Value]]
    ) -> None:
        entry = function.blocks[0]
        entering = live_before_instructions(
            entry, after_block[entry.name], self._unregistered
        )
        for param in function.params:
            self._definition(param, entering | set(function.params))
        self._wish_abi(function.params)

    def _sharing_with(self, item: Instruction) -> frozenset[Value]:
        """A copy holds what its source holds, so the two can share a register."""
        if self._copies_share and isinstance(item, Unary) and item.op == "copy":
            return frozenset(operands(item))
        return frozenset()

    def _wish_abi(
        self, values: tuple[Value, ...], registers: tuple[str, ...] = ABI_REGISTERS
    ) -> None:
        for value, register in zip(values, registers):
            self.preferred[value].insert(0, register)
            self.by_convention.add(value)

    def _definition(self, value: Value, live: frozenset[Value]) -> None:
        for other in live - {value}:
            self.interferes[value].add(other)
            self.interferes[other].add(value)

    def _binary(self, binary: Binary, live_after: frozenset[Value]) -> None:
        if path(binary, self._facts, self._immediates) != THROUGH_HL:
            self._prefer_same(binary.result, binary.left)
            self._prefer_same(binary.result, binary.right)
            return
        self.preferred[binary.result].append(ACCUMULATOR)
        if binary.left not in live_after:
            self.preferred[binary.left].append(ACCUMULATOR)

    def _jump(self, jump: Jump) -> None:
        target = self._params[jump.target]
        for argument, param in zip(jump.arguments, target, strict=True):
            if argument not in self._immediates:
                self._prefer_same(argument, param)

    def _prefer_same(self, first: Value, second: Value) -> None:
        self.preferred[first].append(second)
        self.preferred[second].append(first)


def _coloured(
    constraints: _Constraints,
) -> tuple[dict[Value, str] | None, Value | None]:
    """Colours every value, or reports the first one left without a register.

    A value marked single takes one 8-bit register; the rest take a pair.
    A pair and its two halves exclude one another.
    """
    registers: dict[Value, str] = {}
    for value in reversed(_simplification_order(constraints)):
        taken = set(constraints.forbidden[value])
        for other in constraints.interferes[value]:
            if other in registers:
                taken |= OVERLAPS[registers[other]]
        order = SINGLES if value in constraints.single else DEFAULT_ORDER
        free = [register for register in order if register not in taken]
        if not free:
            return None, value
        registers[value] = _choice(value, free, constraints, registers)
    return registers, None


def _simplification_order(constraints: _Constraints) -> list[Value]:
    """The values, each time taking the one with the fewest neighbours left
    and forbidden registers; the lower id among equals."""
    remaining = set(constraints.values)
    pressure = {
        value: len(constraints.interferes[value] & remaining) + len(constraints.forbidden[value])
        for value in remaining
    }
    counted_by: dict[Value, list[Value]] = defaultdict(list)
    for value in remaining:
        for neighbour in constraints.interferes[value] & remaining:
            counted_by[neighbour].append(value)
    waiting = [(pressure[value], value.id, value) for value in remaining]
    heapify(waiting)
    order = []
    while waiting:
        was, _, easiest = heappop(waiting)
        if easiest not in remaining or was != pressure[easiest]:
            continue
        remaining.remove(easiest)
        order.append(easiest)
        for value in counted_by[easiest]:
            if value in remaining:
                pressure[value] -= 1
                heappush(waiting, (pressure[value], value.id, value))
    return order


def _choice(
    value: Value,
    free: list[str],
    constraints: _Constraints,
    registers: dict[Value, str],
) -> str:
    wishes = constraints.preferred[value]
    partners = [wish for wish in wishes if not isinstance(wish, str)]
    inherited = [
        wish
        for partner in partners
        if partner not in registers
        for wish in constraints.preferred[partner]
        if isinstance(wish, str)
    ]
    single = value in constraints.single
    claimed = set().union(
        *(OVERLAPS[r] for r in _claimed_by_neighbours(value, constraints, registers))
    )
    wanted = [
        _same_kind(wish if isinstance(wish, str) else registers.get(wish), single)
        for wish in (*wishes, *inherited)
    ]
    for candidates in (
        [r for r in wanted if r not in claimed],
        [r for r in free if r not in claimed],
        wanted,
    ):
        for register in candidates:
            if register in free:
                return register
    return free[0]


def _same_kind(register: str | None, single: bool) -> str | None:
    """The pair or single register corresponding to a wished-for register."""
    if register is None:
        return None
    if single:
        return LOW_OF.get(register, register)
    return PAIR_OF.get(register, register)


def _claimed_by_neighbours(
    value: Value, constraints: _Constraints, registers: dict[Value, str]
) -> set[str]:
    """Registers that a competing, still uncoloured value needs by convention.

    Losing such a register costs that value a copy; a value with a looser wish
    gives way.
    """
    if value in constraints.by_convention:
        return set()
    return {
        constraints.preferred[other][0]
        for other in constraints.interferes[value]
        if other not in registers
        and constraints.preferred[other]
        and isinstance(constraints.preferred[other][0], str)
        and constraints.preferred[other][0] in ABI_REGISTERS
        and other in constraints.by_convention
    }
