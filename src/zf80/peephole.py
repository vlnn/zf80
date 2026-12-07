"""Clean-up of one word's machine code, from what its instructions do to registers."""

from collections.abc import Callable, Sequence
from itertools import islice, takewhile

from zf80.effects import ALL, effect
from zf80.instructions import Instruction, Item, Label, instruction
from zf80.labels import FRAME_COUNTER, is_timing

SINGLES = "ABCDEHL"
PAIRS = ("BC", "DE", "HL")
COPIES = {
    f"LD {to},{source}": (to, source)
    for to in SINGLES
    for source in SINGLES
    if to != source
}
PLAIN_LOADS = (
    frozenset(COPIES)
    | {f"LD {register},n" for register in SINGLES}
    | {f"LD {pair},nn" for pair in PAIRS}
)
JUMP = "JP nn"
JUMPS = "JP"
CALL = "CALL nn"
RETURN = "RET"
ENDS = (RETURN, "HALT")
ON_ZERO = ("JP Z,nn", "JP NZ,nn")
COMPARE, MASK, TEST_A = "CP n", "AND n", "OR A"
BYTE_MASK = 0xFF
BYTE_BITS = 8
HIGH = {pair: pair[0] for pair in PAIRS}
LOW = {pair: pair[1] for pair in PAIRS}
PAIR_OF = {single: pair for pair in PAIRS for single in pair}

# Arithmetic with these operands leaves A as it was and only sets flags.
IDLE = {("XOR n", 0), ("OR n", 0), ("AND n", BYTE_MASK), ("ADD A,n", 0), ("SUB n", 0)}
SETS_FLAGS_AS_OR_A = ("XOR n", "OR n", "AND n")
SETS_EVERY_FLAG = ("ADD A,", "SUB ", "AND ", "OR ", "XOR ", "CP ", "SLA ", "SRL ", "CALL")
READS_A_FLAG = ("ADC ", "SBC ", "RLA", "RL ", "RR ")
READS_CARRY_ALONE = (*READS_A_FLAG, "JP C,", "JP NC,")
STEPS_OF_ONE_REGISTER = tuple(f"{step} {register}" for step in ("INC", "DEC") for register in SINGLES)
SETS_ZERO_FOR_HL = ("SBC HL,", "ADC HL,")
STORES = ("LD (", "EX (SP)")
CELL_LOADS = {f"LD {pair},(nn)": pair for pair in PAIRS}
CELL_STORES = {f"LD (nn),{pair}": pair for pair in PAIRS}
CONSTANT_LOADS = {f"LD {pair},nn": pair for pair in PAIRS}
READ_AFRESH = (FRAME_COUNTER,)
PUSH, POP = "PUSH ", "POP "
SAVE_FLAGS, RESTORE_FLAGS = "PUSH AF", "POP AF"
EXCHANGE_WITH_THE_STACK = "EX (SP)"
NOTHING_PARKED: tuple[tuple[object, ...], tuple[object, ...]] = ((), ())

Equal = frozenset[frozenset[str]]
NOTHING_KNOWN: Equal = frozenset()


def tidy(items: Sequence[Item], returned: frozenset[str]) -> list[Item]:
    """Drops jumps to the next instruction, copies between registers already
    equal, and loads into registers nothing reads. The first item is the only
    way in from outside, and `returned` are the registers a caller reads after
    a return."""
    items = list(items)
    while True:
        improved = items
        for step in STEPS:
            improved = step(improved)
        for step in STEPS_BY_WHAT_IS_READ_LATER:
            improved = step(improved, returned)
        if improved == items:
            return _with_tail_calls(items)
        items = improved


def _mnemonic(item: Item) -> str | None:
    return item.opcode.mnemonic if isinstance(item, Instruction) else None


def _without_jumps_to_what_follows(items: list[Item]) -> list[Item]:
    return [
        item
        for index, item in enumerate(items)
        if not _jumps_to_what_follows(items, index)
    ]


def _jumps_to_what_follows(items: list[Item], index: int) -> bool:
    item = items[index]
    if not (_mnemonic(item) or "").startswith(JUMPS) or is_timing(item.operand):
        return False
    following = islice(items, index + 1, None)
    labels = takewhile(lambda later: isinstance(later, Label), following)
    return item.operand in {label.name for label in labels}


def _positions(items: list[Item]) -> dict[str, int]:
    return {item.name: index for index, item in enumerate(items) if isinstance(item, Label)}


def _successors(items: list[Item]) -> list[tuple[int, ...] | None]:
    """Where control goes after each item; None where it may leave the word."""
    positions = _positions(items)

    def after(index: int, item: Item) -> tuple[int, ...] | None:
        mnemonic = _mnemonic(item) or ""
        falls_through = (index + 1,) if index + 1 < len(items) else None
        if mnemonic in ENDS:
            return ()
        if not mnemonic.startswith(JUMPS):
            return falls_through
        if item.operand not in positions or falls_through is None:
            return None
        target = (positions[item.operand],)
        return target if mnemonic == JUMP else target + falls_through

    return [after(index, item) for index, item in enumerate(items)]


def _without_repeated_loads(items: list[Item]) -> list[Item]:
    known = _equal_before(items)
    return [
        item
        for item, equal in zip(items, known)
        if not _copies_equals(item, equal)
    ]


def _copies_equals(item: Item, equal: Equal | None) -> bool:
    copy = COPIES.get(_mnemonic(item))
    return copy is not None and equal is not None and frozenset(copy) in equal


def _equal_before(items: list[Item]) -> list[Equal | None]:
    """Pairs of registers holding the same byte on every path to each item;
    None for an item nothing reaches."""
    successors = _successors(items)
    before: list[Equal | None] = [None] * len(items)
    before[0] = NOTHING_KNOWN
    pending = [0]
    while pending:
        index = pending.pop()
        after = _equal_after(before[index], _mnemonic(items[index]))
        for successor in successors[index] or ():
            known = before[successor]
            merged = after if known is None else known & after
            if merged != known:
                before[successor] = merged
                pending.append(successor)
    return before


def _equal_after(equal: Equal, mnemonic: str | None) -> Equal:
    if mnemonic is None:
        return equal
    written = effect(mnemonic).writes
    kept = frozenset(pair for pair in equal if not pair & written)
    if mnemonic not in COPIES:
        return kept
    to, source = COPIES[mnemonic]
    same = {source} | {other for pair in kept if source in pair for other in pair}
    return kept | {frozenset((to, other)) for other in same}


def _without_dead_loads(items: list[Item], returned: frozenset[str]) -> list[Item]:
    live = _live_after(items, returned)
    return [
        item
        for item, read_later in zip(items, live)
        if not _loads_unread(item, read_later)
    ]


def _loads_unread(item: Item, read_later: frozenset[str]) -> bool:
    mnemonic = _mnemonic(item)
    return mnemonic in PLAIN_LOADS and not effect(mnemonic).writes & read_later


def _live_after(items: list[Item], returned: frozenset[str]) -> list[frozenset[str]]:
    """Registers that may be read after each item before being overwritten."""
    successors = _successors(items)
    before: list[frozenset[str]] = [frozenset()] * len(items)
    after: list[frozenset[str]] = [frozenset()] * len(items)
    changed = True
    while changed:
        changed = False
        for index in reversed(range(len(items))):
            leaving = successors[index]
            after[index] = (
                ALL
                if leaving is None
                else frozenset().union(*(before[later] for later in leaving))
            )
            live = _live_before(after[index], _mnemonic(items[index]), returned)
            if live != before[index]:
                before[index], changed = live, True
    return after


def _live_before(
    after: frozenset[str], mnemonic: str | None, returned: frozenset[str]
) -> frozenset[str]:
    if mnemonic is None:
        return after
    if mnemonic == RETURN:
        return returned
    reads, writes = effect(mnemonic)
    return after - writes | reads


def _instruction_after(items: list[Item], index: int) -> Instruction | None:
    """The instruction that runs next when nothing jumps: labels take no time."""
    return next((item for item in islice(items, index + 1, None) if isinstance(item, Instruction)), None)


def _run(items: list[Item], start: int, length: int) -> list[Instruction] | None:
    """`length` instructions from `start` that nothing can jump into the middle of."""
    found = items[start : start + length]
    if len(found) < length or not all(isinstance(item, Instruction) for item in found):
        return None
    return found


def _reads_a_flag(mnemonic: str) -> bool:
    return mnemonic.startswith(READS_A_FLAG) or (mnemonic.startswith(JUMPS) and mnemonic != JUMP)


def _flags_go_unread(
    items: list[Item],
    successors: list[tuple[int, ...] | None],
    starts: tuple[int, ...] | None,
    but_carry: bool = False,
) -> bool:
    """Whether on every path from `starts` the flags are set again, or the
    word returns, before any of them is read. A word reads no flag it is
    entered with and hands none back. `but_carry` asks it of every flag but
    the carry, which a step of one register leaves alone and sets the rest."""
    if starts is None:
        return False
    seen: set[int] = set()
    pending = list(starts)
    while pending:
        index = pending.pop()
        if index in seen:
            continue
        seen.add(index)
        mnemonic = _mnemonic(items[index]) or ""
        if mnemonic == SAVE_FLAGS:
            restored = _where_flags_come_back(items, index)
            if restored is None:
                return False
            index = restored
        elif _reads_a_flag(mnemonic) and not (but_carry and mnemonic.startswith(READS_CARRY_ALONE)):
            return False
        if mnemonic.startswith(SETS_EVERY_FLAG) or (but_carry and mnemonic in STEPS_OF_ONE_REGISTER):
            continue
        if successors[index] is None:
            return False
        pending += successors[index]
    return True


def flags_go_unread_after(items: list[Item], index: int, but_carry: bool = False) -> bool:
    """Whether no flag the instruction at `index` leaves is read before it
    is set again or the word returns; with `but_carry`, no flag but the carry."""
    successors = _successors(items)
    return _flags_go_unread(items, successors, successors[index], but_carry)


def _where_flags_come_back(items: list[Item], saved: int) -> int | None:
    """The POP AF that ends the stretch a PUSH AF begins. Only a pause saves
    the flags, and it hands them on as it found them."""
    later = range(saved + 1, len(items))
    return next((index for index in later if _mnemonic(items[index]) == RESTORE_FLAGS), None)


def _with_zero_tested_by_or(items: list[Item]) -> list[Item]:
    """CP 0 before a jump on zero becomes OR A. Nothing else is touched: a
    pause is padded with CP 0 for the 7 T-states it takes."""
    return [
        instruction(TEST_A) if _compares_with_zero_to_jump(items, index) else item
        for index, item in enumerate(items)
    ]


def _compares_with_zero_to_jump(items: list[Item], index: int) -> bool:
    following = items[index + 1] if index + 1 < len(items) else None
    return _operation(items[index]) == (COMPARE, 0) and _mnemonic(following) in ON_ZERO


def _is_idle(item: Item) -> bool:
    return _operation(item) in IDLE


def _without_idle_arithmetic(items: list[Item]) -> list[Item]:
    """Arithmetic that leaves A as it was goes when its flags go unread,
    and is OR A when it is logic kept for the flags."""
    if not any(map(_is_idle, items)):
        return items
    successors = _successors(items)
    kept: list[Item] = []
    for index, item in enumerate(items):
        if not _is_idle(item):
            kept.append(item)
        elif not _flags_go_unread(items, successors, successors[index]):
            logic = item.opcode.mnemonic in SETS_FLAGS_AS_OR_A
            kept.append(instruction(TEST_A) if logic else item)
    return kept


def _with_masks_joined(items: list[Item]) -> list[Item]:
    joined: list[Item] = []
    for item in items:
        if joined and _is_mask(item) and _is_mask(joined[-1]):
            joined[-1] = instruction(MASK, joined[-1].operand & item.operand)
        else:
            joined.append(item)
    return joined


def _is_mask(item: Item) -> bool:
    return _mnemonic(item) == MASK and isinstance(item.operand, int)


class _Held:
    """What the pairs are known to hold while control runs straight on: the
    cell a pair was loaded from or stored to, and the constant it was
    given. What is pushed is remembered for the pair that pops it."""

    def __init__(self) -> None:
        self._cells: dict[object, str] = {}
        self._constants: dict[str, object] = {}
        self._parked: list[tuple[tuple[object, ...], tuple[object, ...]]] = []

    def forget(self) -> None:
        self._cells.clear()
        self._constants.clear()
        self._parked.clear()

    def instead_of(self, item: Instruction) -> list[Item]:
        """What to run in place of `item`, which is the item itself unless
        it loads what a pair still holds."""
        mnemonic = item.opcode.mnemonic
        if mnemonic in CELL_LOADS and item.operand not in READ_AFRESH:
            return self._cell_loaded(item, CELL_LOADS[mnemonic])
        if mnemonic in CELL_STORES:
            self._stored_somewhere()
            self._cells[item.operand] = CELL_STORES[mnemonic]
            return [item]
        if mnemonic in CONSTANT_LOADS:
            return self._constant_loaded(item, CONSTANT_LOADS[mnemonic])
        if mnemonic.startswith(PUSH):
            self._park(mnemonic.removeprefix(PUSH))
            return [item]
        written = effect(mnemonic).writes
        self._changed(written)
        if mnemonic.startswith(STORES) or written == ALL:
            self._stored_somewhere()
        if mnemonic.startswith(EXCHANGE_WITH_THE_STACK) and self._parked:
            self._parked[-1] = NOTHING_PARKED
        if mnemonic.startswith(POP):
            self._unpark(mnemonic.removeprefix(POP))
        return [item]

    def _park(self, register: str) -> None:
        cells = tuple(cell for cell, pair in self._cells.items() if pair == register)
        constant = (self._constants[register],) if register in self._constants else ()
        self._parked.append((cells, constant))

    def _unpark(self, register: str) -> None:
        if not self._parked:
            return
        cells, constant = self._parked.pop()
        if register not in PAIRS:
            return
        for cell in cells:
            self._cells.setdefault(cell, register)
        for number in constant:
            self._constants[register] = number

    def _stored_somewhere(self) -> None:
        """A store may be to any cell, also to one a pushed pair was holding."""
        self._cells.clear()
        self._parked = [((), constant) for _, constant in self._parked]

    def _cell_loaded(self, item: Instruction, pair: str) -> list[Item]:
        holder = self._cells.get(item.operand)
        if holder == pair:
            return []
        self._changed(frozenset(pair))
        if holder is None:
            self._cells[item.operand] = pair
            return [item]
        return [
            instruction(f"LD {HIGH[pair]},{HIGH[holder]}"),
            instruction(f"LD {LOW[pair]},{LOW[holder]}"),
        ]

    def _constant_loaded(self, item: Instruction, pair: str) -> list[Item]:
        if pair in self._constants and self._constants[pair] == item.operand:
            return []
        self._changed(frozenset(pair))
        self._constants[pair] = item.operand
        return [item]

    def _changed(self, registers: frozenset[str]) -> None:
        changed = {pair for pair in PAIRS if registers.intersection(pair)}
        self._cells = {cell: pair for cell, pair in self._cells.items() if pair not in changed}
        self._constants = {
            pair: constant for pair, constant in self._constants.items() if pair not in changed
        }


def _without_reloads(items: list[Item]) -> list[Item]:
    """Drops the load of a cell or a constant that a pair still holds, and
    copies the pair where the cell is wanted in another. A label ends what
    is known, since control may arrive there from elsewhere; so does a
    store through a pointer for the cells, since it may be to any of them.
    The frame counter is the interrupt's to change and is always read."""
    held = _Held()
    kept: list[Item] = []
    for item in items:
        if isinstance(item, Instruction):
            kept += held.instead_of(item)
            continue
        if not _is_inside_a_pause(item):
            held.forget()
        kept.append(item)
    return kept


def _is_inside_a_pause(item: Item) -> bool:
    """A label only the pause around it jumps to. A pause loads nothing
    and restores what it changes, so what is known holds through it."""
    return isinstance(item, Label) and is_timing(item.name)


def _reading_zero_from_the_subtraction(items: list[Item], returned: frozenset[str]) -> list[Item]:
    """SBC HL and ADC HL set the zero flag for the whole pair, so LD A,H and
    OR L before a jump on zero go when neither A nor another flag of
    theirs is read afterwards."""
    candidates = [index for index in range(len(items)) if _tests_hl_again(items, index)]
    if not candidates:
        return items
    successors, live = _successors(items), _live_after(items, returned)
    dropped: set[int] = set()
    for index in candidates:
        test, jump = index + 2, index + 3
        if "A" not in live[test] and _flags_go_unread(items, successors, successors[jump]):
            dropped.update((index + 1, test))
    return [item for index, item in enumerate(items) if index not in dropped]


def _tests_hl_again(items: list[Item], index: int) -> bool:
    found = _run(items, index, 4)
    if found is None:
        return False
    first, copy, test, jump = (item.opcode.mnemonic for item in found)
    return (
        first.startswith(SETS_ZERO_FOR_HL)
        and (copy, test) == ("LD A,H", "OR L")
        and jump in ON_ZERO
    )


Shifted = tuple[int, list[Item]]


def _with_bytes_moved(items: list[Item], returned: frozenset[str]) -> list[Item]:
    """A pair shifted by eight places or more has one byte moved into the
    other, and only what is left over is shifted."""
    moved: list[Item] = []
    index = 0
    successors: list[tuple[int, ...] | None] | None = None
    while index < len(items):
        found = _shift_by_a_byte(items, index, returned)
        if found is not None:
            successors = successors or _successors(items)
            length, instead = found
            if _flags_go_unread(items, successors, successors[index + length - 1]):
                moved += instead
                index += length
                continue
        moved.append(items[index])
        index += 1
    return moved


def _shift_by_a_byte(items: list[Item], index: int, returned: frozenset[str]) -> Shifted | None:
    for found in (_right_by_a_byte, _left_by_a_byte):
        shifted = found(items, index)
        if shifted is not None:
            return shifted
    return _left_by_a_byte_from_a(items, index, returned)


def _repeats(items: list[Item], index: int, mnemonics: tuple[str, ...]) -> int:
    """How often the instructions repeat from `index` on with no label among them."""
    count, size = 0, len(mnemonics)
    while tuple(map(_mnemonic, items[index + count * size : index + (count + 1) * size])) == mnemonics:
        count += 1
    return count


def _right_by_a_byte(items: list[Item], index: int) -> Shifted | None:
    for pair in PAIRS:
        high, low = HIGH[pair], LOW[pair]
        places = _repeats(items, index, (f"SRL {high}", f"RR {low}"))
        if places >= BYTE_BITS:
            rest = [instruction(f"SRL {low}")] * (places - BYTE_BITS)
            return 2 * places, [instruction(f"LD {low},{high}"), instruction(f"LD {high},n", 0), *rest]
    return None


def _left_by_a_byte(items: list[Item], index: int) -> Shifted | None:
    places = _repeats(items, index, ("ADD HL,HL",))
    if places < BYTE_BITS:
        return None
    rest = [instruction("SLA H")] * (places - BYTE_BITS)
    return places, [instruction("LD H,L"), instruction("LD L,n", 0), *rest]


def _left_by_a_byte_from_a(
    items: list[Item], index: int, returned: frozenset[str]
) -> Shifted | None:
    """A shifted left in A, widened into HL and shifted on. The shifts in A
    drop its top bits, so those are masked off unless a mask just before
    shows them clear. A itself must not be read as the shifts leave it."""
    in_a = _repeats(items, index, ("ADD A,A",))
    widening = items[index + in_a : index + in_a + 2]
    if not in_a or tuple(map(_operation, widening)) != (("LD L,A", None), ("LD H,n", 0)):
        return None
    in_hl = _repeats(items, index + in_a + 2, ("ADD HL,HL",))
    left_over = in_a + in_hl - BYTE_BITS
    length = in_a + 2 + in_hl
    if not 0 < in_hl < BYTE_BITS or left_over < 0:
        return None
    if "A" in _live_after(items, returned)[index + length - 1]:
        return None
    return length, [
        *[instruction("ADD A,A")] * left_over,
        *_mask_for_bits_dropped(items[index - 1] if index else None, left_over, in_hl),
        instruction("LD H,A"),
        instruction("LD L,n", 0),
    ]


def _mask_for_bits_dropped(before: Item | None, shifted_in_a: int, kept_bits: int) -> list[Item]:
    """The mask that keeps the low `kept_bits` of A once it has been
    shifted `shifted_in_a` places, or nothing where the mask before the
    shifts already leaves no other bit."""
    kept = (1 << kept_bits) - 1
    may_be_set = before.operand << shifted_in_a & BYTE_MASK if _is_mask(before) else BYTE_MASK
    return [] if may_be_set & ~kept == 0 else [instruction(MASK, kept)]


def _operation(item: Item) -> tuple[str | None, object]:
    return (item.opcode.mnemonic, item.operand) if isinstance(item, Instruction) else (None, None)


def _with_constants_where_wanted(items: list[Item], returned: frozenset[str]) -> list[Item]:
    """A copy out of a pair that holds a number becomes a load of the byte,
    when that leaves the pair's own load with nothing to do."""
    candidates = [
        (index, byte)
        for index in range(len(items))
        if (byte := _constant_copied(items, index)) is not None
    ]
    if not candidates:
        return items
    live = _live_after(items, returned)
    changed = list(items)
    for index, byte in candidates:
        to, source = COPIES[_mnemonic(items[index])]
        if not live[index].intersection(PAIR_OF[source]):
            changed[index] = instruction(f"LD {to},n", byte)
    return changed


def _constant_copied(items: list[Item], index: int) -> int | None:
    """The byte a copy moves, when it comes straight from a number loaded
    into the source's pair that nothing has read in between."""
    copy = COPIES.get(_mnemonic(items[index]))
    if copy is None or copy[1] not in PAIR_OF or copy[0] in PAIR_OF[copy[1]]:
        return None
    to, source = copy
    pair = PAIR_OF[source]
    for earlier in reversed(items[:index]):
        mnemonic = _mnemonic(earlier)
        if mnemonic is None:
            return None
        if mnemonic == f"LD {pair},nn":
            return _byte_of(earlier.operand, source == HIGH[pair])
        reads, writes = effect(mnemonic)
        if (reads | writes).intersection(pair):
            return None
    return None


def _byte_of(number: object, high: bool) -> int | None:
    if not isinstance(number, int):
        return None
    return number >> BYTE_BITS if high else number & BYTE_MASK


def _with_tail_calls(items: list[Item]) -> list[Item]:
    """A call followed by RET becomes a jump: the callee's return serves
    for both. The RET goes too unless a label lets something else reach it."""
    last = {index for index in range(len(items)) if _is_last_thing_done(items, index)}
    return [
        instruction(JUMP, item.operand) if index in last else item
        for index, item in enumerate(items)
        if not (index - 1 in last and _mnemonic(item) == RETURN)
    ]


def _is_last_thing_done(items: list[Item], index: int) -> bool:
    return (
        _mnemonic(items[index]) == CALL
        and _mnemonic(_instruction_after(items, index)) == RETURN
    )


Step = Callable[[list[Item]], list[Item]]
STEPS: tuple[Step, ...] = (
    _without_jumps_to_what_follows,
    _without_repeated_loads,
    _with_zero_tested_by_or,
    _without_idle_arithmetic,
    _with_masks_joined,
    _without_reloads,
)
STEPS_BY_WHAT_IS_READ_LATER = (
    _reading_zero_from_the_subtraction,
    _with_bytes_moved,
    _with_constants_where_wanted,
    _without_dead_loads,
)
