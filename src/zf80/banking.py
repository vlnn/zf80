"""Which words go to RAM pages when resident memory is too small, and where."""

from collections import Counter
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from typing import TypeVar

from zf80.instructions import ImageTooLarge
from zf80.ir import Call, Function, Module
from zf80.labels import word_label
from zf80.lower import ENTRY, MOST_VALUES_IN_A_CALL, prelude_words, words_referred_to
from zf80.placement import block_weights
from zf80.runtime import is_routine

STACK_ROOM = 256
STACK_MARGIN = 8
WORTH_A_PAGE = 24
MOST_PUT_BACK_TRIES = 8

Build = TypeVar("Build")


def stack_room(need: int | None) -> int:
    """The bytes left to the stack below the paged window: what the call
    graph says the stack needs and a margin for whoever loads the
    program, or the old fixed guess where nothing bounds the need."""
    return STACK_ROOM if need is None else need + STACK_MARGIN


class PagesFull(ValueError):
    """The words to be placed in pages do not fit in them."""


def coldest_first(module: Module, measured: Mapping[str, int] | None = None) -> tuple[str, ...]:
    """The words that may move to a page, least often called first. Among
    words called alike, the larger moves first. `measured` gives real call
    counts under each word's label and is used for the words it knows."""
    calls = estimated_calls(module) | _measured_calls(module, measured or {})
    sizes = _sizes_when_inlined(module)
    movable = [
        name
        for name, function in module.functions.items()
        if _may_move(function, module) and sizes[name] >= WORTH_A_PAGE
    ]
    return tuple(sorted(movable, key=lambda name: (calls[name], -sizes[name], name)))


def estimated_calls(module: Module) -> Counter[str]:
    """How often each word is entered in one run of the program, going by
    the pass counts of the loops its calls sit in."""
    calls: Counter[str] = Counter({ENTRY: 1})
    behind_vectors = _words_behind_vectors(module)
    for name in _callers_first(module):
        for callee, weight in _call_sites(module.functions[name]):
            entered = [callee] if callee in module.functions else behind_vectors
            for word in entered:
                calls[word] += calls[name] * weight
    return calls


def _measured_calls(module: Module, measured: Mapping[str, int]) -> Counter[str]:
    return Counter(
        {name: measured[word_label(name)] for name in module.functions if word_label(name) in measured}
    )


def fitted(
    candidates: Sequence[str],
    build: Callable[[tuple[str, ...]], Build],
    fits: Callable[[Build], bool],
) -> Build:
    """The build that fits with the shortest run of `candidates` moved to
    pages, less the hottest words in that run it turns out to fit without.
    Moving more is taken to leave less behind."""
    whole, _ = _attempted(build, fits, ())
    if whole is not None:
        return whole
    fewest, most, moved = 1, len(candidates), None
    while fewest <= most:
        count = (fewest + most) // 2
        attempt, move_more = _attempted(build, fits, tuple(candidates[:count]))
        if attempt is not None:
            moved, best = tuple(candidates[:count]), attempt
        fewest, most = (count + 1, most) if move_more else (fewest, count - 1)
    if moved is None:
        raise ValueError(
            "the program does not fit below the paged window, even with every "
            "word that can move placed in a RAM page"
        )
    return _with_no_hot_word_moved_in_vain(moved, best, build, fits)


def _attempted(
    build: Callable[[tuple[str, ...]], Build],
    fits: Callable[[Build], bool],
    floating: tuple[str, ...],
) -> tuple[Build | None, bool]:
    """The build with these words moved, if it fits; and whether more words
    have to move, which is not so when it fits or the pages are full."""
    try:
        attempt = build(floating)
    except PagesFull:
        return None, False
    except ImageTooLarge:
        return None, True
    return (attempt, False) if fits(attempt) else (None, True)


def _with_no_hot_word_moved_in_vain(
    moved: tuple[str, ...],
    best: Build,
    build: Callable[[tuple[str, ...]], Build],
    fits: Callable[[Build], bool],
) -> Build:
    """Puts back each of the hottest moved words the build fits without.
    Every try is a whole build, so only the last few words are tried."""
    for word in moved[: -MOST_PUT_BACK_TRIES - 1 : -1]:
        fewer = tuple(other for other in moved if other != word)
        attempt, _ = _attempted(build, fits, fewer)
        if attempt is not None:
            moved, best = fewer, attempt
    return best


def packed(
    words: Sequence[str],
    sizes: Mapping[str, int],
    calls: Mapping[str, Collection[str]],
    placed: Mapping[str, int],
    *,
    pages: Sequence[int],
    capacity: int,
) -> dict[str, int]:
    """A page for each of `words`, taken in order: the one with room that
    holds most of the words it calls or is called by, else the first with
    room. `placed` are the words whose page is already decided."""
    homes = dict(placed)
    used = Counter({page: 0 for page in pages})
    for word, page in placed.items():
        used[page] += sizes[word]
    _check_pages_placed_by_hand(used, capacity)
    for word in words:
        fitting = [page for page in pages if used[page] + sizes[word] <= capacity]
        if not fitting:
            raise PagesFull(f"'{word}' ({sizes[word]} bytes) fits in no RAM page")
        home = max(fitting, key=lambda page: _related(word, page, homes, calls))
        homes[word] = home
        used[home] += sizes[word]
    return {word: homes[word] for word in words}


def _check_pages_placed_by_hand(used: Mapping[int, int], capacity: int) -> None:
    for page, size in used.items():
        if size > capacity:
            raise ValueError(
                f"RAM page {page} is given {size} bytes of words and holds {capacity}"
            )


def _related(
    word: str, page: int, homes: Mapping[str, int], calls: Mapping[str, Collection[str]]
) -> int:
    """How many words in the page call `word` or are called by it."""
    there = [other for other, home in homes.items() if home == page]
    return sum(
        (other in calls.get(word, ())) + (word in calls.get(other, ())) for other in there
    )


def _may_move(function: Function, module: Module) -> bool:
    name = function.name
    placed = name in module.resident or name in module.banks or name in module.windows
    stays = name == ENTRY or placed or name in module.always_inlined
    values = max(len(function.params), function.result_count)
    return not stays and name not in prelude_words() and values <= MOST_VALUES_IN_A_CALL


def _call_sites(function: Function) -> Iterator[tuple[str, int]]:
    """Each call in the word, with how often its block runs per run of the word."""
    weights = block_weights(function)
    for block in function.blocks:
        for item in block.instructions:
            if isinstance(item, Call) and not is_routine(item.callee):
                yield item.callee, weights[block.name]


def _words_behind_vectors(module: Module) -> list[str]:
    """Every word some vector may lead to. Which vector leads where is not
    followed, so each is taken to be as hot as all vector calls together."""
    referred = {
        word for function in module.functions.values() for word in words_referred_to(function)
    }
    return sorted(referred.intersection(module.functions))


def _callers_first(module: Module) -> list[str]:
    """The words in an order that has each after its callers, as far as
    recursion allows."""
    behind_vectors = _words_behind_vectors(module)
    finished: list[str] = []
    seen: set[str] = set()

    def visit(name: str) -> None:
        if name in seen:
            return
        seen.add(name)
        for callee, _ in _call_sites(module.functions[name]):
            for word in [callee] if callee in module.functions else behind_vectors:
                visit(word)
        finished.append(name)

    visit(ENTRY)
    return finished[::-1]


def _sizes_when_inlined(module: Module) -> dict[str, int]:
    """Instructions in each word with the words it calls written into it."""
    sizes: dict[str, int] = {}

    def size(name: str, callers: frozenset[str]) -> int:
        if name in sizes:
            return sizes[name]
        function = module.functions[name]
        own = sum(len(block.instructions) for block in function.blocks)
        inner = sum(
            size(callee, callers | {name})
            for callee, _ in _call_sites(function)
            if callee in module.functions and callee not in callers and callee != name
        )
        if not callers:
            sizes[name] = own + inner
        return own + inner

    return {name: size(name, frozenset()) for name in module.functions}
