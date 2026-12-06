"""The short forms of jumps, chosen when a word's code is otherwise final.

DJNZ is DEC B and JP NZ in two bytes for four, and never slower. A jump
that only leads to RET is the return itself, on its condition if it has
one. JR is a byte shorter than JP and takes 12 T-states where JP takes 10
when it jumps, 7 when it does not. So it is taken for a forward jump on a
condition, which goes either way about as often. A forward jump that is
nearly always taken is relative only while the level allows what that is
estimated to lose, and a jump back, which closes a loop, only where size
is all that counts.

All of this comes after the tuner has weighed the word, which therefore
sees every jump as the JP it was. A relative jump reaches 128 bytes back
and 127 on, and how far a label is depends on which other jumps are short,
so all that want to be are taken as short and those that do not reach are
given up until the rest fit.
"""

from collections.abc import Iterator

from zf80.instructions import REACH, Instruction, Item, Label, instruction, size_of
from zf80.labels import is_seldom, is_timing
from zf80.levels import Level
from zf80.peephole import flags_go_unread_after
from zf80.placement import weight_from

JUMP = "JP nn"
RETURN = "RET"
COUNT_DOWN, WHILE_NOT_ZERO, COUNTED = "DEC B", "JP NZ,nn", "DJNZ e"
RELATIVE = {
    JUMP: "JR e",
    "JP Z,nn": "JR Z,e",
    "JP NZ,nn": "JR NZ,e",
    "JP C,nn": "JR C,e",
    "JP NC,nn": "JR NC,e",
}
RETURNS = {JUMP: RETURN} | {
    f"JP {condition},nn": f"RET {condition}"
    for condition in ("Z", "NZ", "C", "NC", "PO", "PE", "P", "M")
}
LOST_BY_A_JUMP_TAKEN = 12 - 10
SHORT_SIZE = 2


def shortened(code: list[Item], weights: dict[str, int], level: Level) -> list[Item]:
    """`weights` says how often the code under a label runs for one run of
    the word; a label it does not name runs as often as what is before it."""
    counts = _counts_in_b(code)
    code = _returning_where_a_jump_only_leads_to_a_return(code)
    counts = {index for index in counts if _mnemonic(code[index + 1]) == WHILE_NOT_ZERO}
    wanted = _wanting_to_be_relative(code, weights, level) - {count + 1 for count in counts}
    short = _within_reach(code, counts | wanted)
    return list(_written(code, short))


def _mnemonic(item: Item) -> str | None:
    return item.opcode.mnemonic if isinstance(item, Instruction) else None


def _positions(code: list[Item]) -> dict[str, int]:
    return {item.name: index for index, item in enumerate(code) if isinstance(item, Label)}


def _is_jump_inside(item: Item, positions: dict[str, int], forms: dict[str, str]) -> bool:
    """A jump with one of these forms to a label of this word that is not
    there to take time."""
    return (
        _mnemonic(item) in forms
        and item.operand in positions
        and not is_timing(item.operand)
    )


def _instruction_at(code: list[Item], index: int) -> str | None:
    """The first instruction at or after `index`: labels take no room."""
    return next((_mnemonic(item) for item in code[index:] if isinstance(item, Instruction)), None)


def _returning_where_a_jump_only_leads_to_a_return(code: list[Item]) -> list[Item]:
    positions = _positions(code)
    return [
        instruction(RETURNS[item.opcode.mnemonic])
        if _is_jump_inside(item, positions, RETURNS)
        and _instruction_at(code, positions[item.operand]) == RETURN
        else item
        for item in code
    ]


def _counts_in_b(code: list[Item]) -> set[int]:
    """Where DEC B stands right before a JP NZ that DJNZ can replace. DJNZ
    sets no flag, so none of the decrement's may be read afterwards; the
    carry it leaves alone as the decrement does."""
    positions = _positions(code)
    return {
        index
        for index, (first, second) in enumerate(zip(code, code[1:]))
        if _mnemonic(first) == COUNT_DOWN
        and _mnemonic(second) == WHILE_NOT_ZERO
        and _is_jump_inside(second, positions, RELATIVE)
        and flags_go_unread_after(code, index + 1, but_carry=True)
    }


def _wanting_to_be_relative(code: list[Item], weights: dict[str, int], level: Level) -> set[int]:
    positions = _positions(code)
    wanting: set[int] = set()
    weight = 1
    for index, item in enumerate(code):
        if isinstance(item, Label):
            weight = weight_from(item.name, weights, weight)
        elif _is_jump_inside(item, positions, RELATIVE) and _pays(code, index, weight, level):
            wanting.add(index)
    return wanting


def _pays(code: list[Item], index: int, weight: int, level: Level) -> bool:
    """Whether the jump at `index`, in code that runs `weight` times, is to
    be relative at this level. A loop runs more often than its weight can
    say, so a jump back is never weighed."""
    if level.short_jump_loss is None:
        return True
    if _positions(code)[code[index].operand] < index:
        return False
    return (
        not _is_nearly_always_taken(code, index)
        or LOST_BY_A_JUMP_TAKEN * weight <= level.short_jump_loss
    )


def _is_nearly_always_taken(code: list[Item], index: int) -> bool:
    """A jump with no condition, and a jump past code marked as seldom reached."""
    following = code[index + 1] if index + 1 < len(code) else None
    return code[index].opcode.mnemonic == JUMP or (
        isinstance(following, Label) and is_seldom(following.name)
    )


def _within_reach(code: list[Item], short: set[int]) -> set[int]:
    """Those of `short` that reach their labels when all of them are
    short. One that does not is given up, which can only move the others'
    labels further off, so this is repeated until none is given up."""
    while True:
        offsets = _offsets(code, short)
        too_far = {index for index in short if _distance(code, index, offsets) not in REACH}
        if not too_far:
            return short
        short = short - too_far


def _offsets(code: list[Item], short: set[int]) -> list[int]:
    """Where each item starts, from the start of the word."""
    offsets, offset = [], 0
    for index, item in enumerate(code):
        offsets.append(offset)
        offset += _size(code, index, short)
    return offsets


def _size(code: list[Item], index: int, short: set[int]) -> int:
    """A count that becomes DJNZ takes the room of DJNZ, and the jump after
    it none."""
    if index in short:
        return SHORT_SIZE
    if index - 1 in short and _mnemonic(code[index - 1]) == COUNT_DOWN:
        return 0
    return size_of([code[index]])


def _distance(code: list[Item], index: int, offsets: list[int]) -> int:
    label = (code[index + 1] if _mnemonic(code[index]) == COUNT_DOWN else code[index]).operand
    target = offsets[_positions(code)[label]]
    return target - (offsets[index] + SHORT_SIZE)


def _written(code: list[Item], short: set[int]) -> Iterator[Item]:
    for index, item in enumerate(code):
        if index - 1 in short and _mnemonic(code[index - 1]) == COUNT_DOWN:
            continue
        if index not in short:
            yield item
        elif _mnemonic(item) == COUNT_DOWN:
            yield instruction(COUNTED, code[index + 1].operand)
        else:
            yield instruction(RELATIVE[item.opcode.mnemonic], item.operand)
