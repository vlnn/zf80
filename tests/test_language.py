import re
from pathlib import Path

import pytest

from zf80.compiler import compile_source
from zf80.errors import CompileError
from zf80.harness import run_image
from zf80.lower import (
    BINARY_WORDS,
    DOUBLE_WORDS,
    FETCHES,
    LOOP_INDEX,
    PAIRED_WORDS,
    STACK_WORDS,
    STORES,
    UNARY_WORDS,
    _prelude,
    lower,
)
from zf80.parser import RESERVED, parse

LANGUAGE = (Path(__file__).parent.parent / "LANGUAGE.md").read_text()
CELL = 0x10000
EXAMPLE = re.compile(r"```forth\n(.*?)```", re.DOTALL)
LEAVES = re.compile(r"^\\ main leaves (.+)$", re.MULTILINE)
REJECTED = re.compile(r"^\| `(.+?)` \| (.+?) \|$", re.MULTILINE)
REJECTIONS = LANGUAGE.partition("## What the compiler rejects")[2]
CORE_WORDS = {
    *STACK_WORDS,
    *BINARY_WORDS,
    *UNARY_WORDS,
    *FETCHES,
    *STORES,
    *PAIRED_WORDS,
    *DOUBLE_WORDS,
    *RESERVED,
    LOOP_INDEX,
    "exit",
    'z"',
    "\\",
}
PRELUDE_WORDS = {definition.name for definition in _prelude().definitions}
PROSE = EXAMPLE.sub("", LANGUAGE)
DOCUMENTED = {
    word.lower() for span in re.findall(r"`([^`]+)`", PROSE) for word in span.split()
}


def left_by_main(source):
    assembly = compile_source(source)
    run = run_image(assembly.image, assembly.org)
    count = lower(parse(source)).functions["main"].result_count
    return tuple(run.word(assembly.symbols[f"slot:main.r{k}"]) for k in range(count))


def promised(example):
    return tuple(int(number) % CELL for number in LEAVES.search(example).group(1).split())


EXAMPLES = EXAMPLE.findall(LANGUAGE)


@pytest.mark.parametrize("example", EXAMPLES, ids=range(len(EXAMPLES)))
def test_every_example_says_what_main_leaves(example):
    assert LEAVES.search(example), (
        "an example in LANGUAGE.md should end with a line '\\ main leaves …'"
    )


@pytest.mark.parametrize("example", EXAMPLES, ids=range(len(EXAMPLES)))
def test_every_example_runs_as_documented(example):
    assert left_by_main(example) == promised(example), (
        "an example in LANGUAGE.md should leave what its last line says"
    )


@pytest.mark.parametrize("word", sorted(CORE_WORDS | PRELUDE_WORDS))
def test_every_word_the_compiler_knows_is_documented(word):
    assert word in DOCUMENTED, f"LANGUAGE.md should mention `{word.upper()}`"


@pytest.mark.parametrize(
    ("source", "message"),
    [pytest.param(*row, id=row[1]) for row in REJECTED.findall(REJECTIONS)],
)
def test_every_listed_rejection_gives_the_listed_message(source, message):
    with pytest.raises(CompileError) as raised:
        compile_source(source)

    assert raised.value.message == message, (
        "LANGUAGE.md should quote the compiler's error text exactly"
    )


def test_language_document_lists_examples_and_rejections():
    assert (len(EXAMPLES) >= 8, len(REJECTED.findall(REJECTIONS)) >= 10) == (True, True), (
        "LANGUAGE.md should carry tested examples and a list of rejections"
    )
