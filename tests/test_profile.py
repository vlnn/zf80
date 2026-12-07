import pytest

from pathlib import Path

from plain_loops import ONE_BODY_PER_TEST

from zf80.compiler import compile_source, measured_block_counts
from zf80.harness import executed, run_image
from zf80.instructions import Label, assemble, instruction
from zf80.labels import word_written_in
from zf80.levels import DEFAULT, LEVELS
from zf80.lower import lower
from zf80.optimize import optimize
from zf80.parser import parse
from zf80.profile import block_counts, report, word_costs
from zf80.tuning import tuned
from zf80.x80cc_reference import KERNEL_FIGURES

KERNELS = sorted((Path(__file__).parent.parent / "kernels").glob("k_*.zf"))
CHECKSUMS = {figure.name: figure.checksum for figure in KERNEL_FIGURES}

ORG = 0x8000
FIB = ": fib ( n -- f ) dup 2 < if exit then dup 1- fib swap 2 - fib + ; : main 5 fib ;"
FIB_CALLS = 15
SCAN = (
    'create text z" abcabc" '
    ": length ( s -- n ) dup begin dup c@ while 1+ repeat swap - ; "
    ": main text length ;"
)


def counted_loop():
    return assemble(
        [
            instruction("LD B,n", 3),
            Label("again"),
            instruction("DEC B"),
            instruction("JP NZ,nn", "again"),
            instruction("RET"),
        ],
        ORG,
    )


def test_executed_counts_how_often_each_instruction_ran():
    assembly = counted_loop()

    assert executed(assembly.image, ORG) == {ORG: 1, ORG + 2: 3, ORG + 3: 3, ORG + 6: 1}, (
        "executed should map each instruction's address to the times it ran"
    )


def test_executed_keeps_the_t_states_spent_at_each_instruction():
    assembly = assemble(
        [
            instruction("LD B,n", 3),
            Label("again"),
            instruction("DJNZ e", "again"),
            instruction("RET"),
        ],
        ORG,
    )

    assert executed(assembly.image, ORG).ticks == {ORG: 7, ORG + 2: 13 + 13 + 8, ORG + 4: 10}, (
        "an instruction that takes one time when it jumps and another when it "
        "does not should be charged what each of its runs really took"
    )


def test_assembly_records_what_each_instruction_costs():
    assembly = counted_loop()

    assert assembly.timing == {ORG: 7, ORG + 2: 4, ORG + 3: 10, ORG + 6: 10}, (
        "an Assembly should know the T-states of the instruction at each address"
    )


@pytest.mark.parametrize("level", sorted(LEVELS))
@pytest.mark.parametrize("source", [FIB, SCAN, ": main 0 20 times i + next ;"])
def test_word_costs_account_for_every_t_state_of_the_run(source, level):
    assembly = compile_source(source, level=LEVELS[level])
    costs = word_costs(assembly, executed(assembly.image, assembly.org))

    assert sum(cost.ticks for cost in costs) == run_image(assembly.image, assembly.org).ticks, (
        "the words of a profile should share out exactly the T-states the run took"
    )


def test_word_costs_count_the_calls_of_a_word_that_is_called():
    assembly = compile_source(FIB)
    costs = {cost.name: cost for cost in word_costs(assembly, executed(assembly.image, assembly.org))}

    assert (costs["fib"].calls, costs["main"].calls) == (FIB_CALLS, 1), (
        "a word that stays a call should report how often it was entered"
    )


def test_word_costs_credit_inlined_code_to_the_word_it_came_from():
    assembly = compile_source(SCAN)
    costs = {cost.name: cost for cost in word_costs(assembly, executed(assembly.image, assembly.org))}

    assert (costs["length"].calls, costs["length"].ticks > costs["main"].ticks) == (None, True), (
        "the loop of an inlined word should be charged to that word, which has "
        "no call count because nothing calls it any more"
    )


def test_word_costs_list_the_dearest_word_first():
    assembly = compile_source(SCAN)
    ticks = [cost.ticks for cost in word_costs(assembly, executed(assembly.image, assembly.org))]

    assert ticks == sorted(ticks, reverse=True), "a profile should start with the hottest word"


def test_block_counts_say_how_often_each_block_was_entered():
    assembly = compile_source(": main 0 20 times i + next ;", level=ONE_BODY_PER_TEST)
    counts = block_counts(assembly, executed(assembly.image, assembly.org))
    body = next(count for name, count in counts.items() if name.endswith("times0.body"))

    assert (body, counts["block:main/entry"]) == (20, 1), (
        "block_counts should give each block label the times its first instruction ran"
    )


def test_report_has_a_line_per_word_with_calls_t_states_and_share():
    assembly = compile_source(FIB)
    lines = report(word_costs(assembly, executed(assembly.image, assembly.org))).splitlines()
    fib = next(line.split() for line in lines if line.startswith("fib"))

    assert (lines[0].split(), fib[1], fib[3].endswith("%")) == (
        ["word", "calls", "T-states", "share"],
        str(FIB_CALLS),
        True,
    ), "the report should head its columns and give calls, T-states and share per word"


BYTE_COUNTED = "create b 1 allot : main 200 b c! 0 b c@ times 1+ next ;"


def test_measured_block_counts_come_from_running_the_program_untuned():
    counts = measured_block_counts(BYTE_COUNTED)

    assert (counts["block:main/times0.head"], counts["block:main/times0.after"]) == (201, 1), (
        "measured_block_counts should run the program and report how often each "
        "block was really entered: the loop's test once more than its 200 passes"
    )


def test_measured_block_counts_cover_every_block_tuning_will_see():
    module = optimize(lower(parse(BYTE_COUNTED)))
    labels = {
        f"block:{name}/{block.name}"
        for name, function in module.functions.items()
        for block in function.blocks
    }

    assert labels <= set(measured_block_counts(BYTE_COUNTED)), (
        "every block of the optimised program should have a measured count, "
        "including those the generated code would normally fold into a jump"
    )


def test_tuned_weighs_blocks_by_measured_counts_when_given_them():
    module = optimize(lower(parse(BYTE_COUNTED)))
    counts = measured_block_counts(BYTE_COUNTED)
    main = tuned(module, DEFAULT, counts).functions["main"]

    assert main.passes == {
        block.name: counts[f"block:main/{block.name}"] for block in module.functions["main"].blocks
    }, "tuned should weigh each block by how often it was measured to run"


def test_tuned_estimates_pass_counts_when_nothing_was_measured():
    module = optimize(lower(parse(BYTE_COUNTED)))
    main = tuned(module, DEFAULT).functions["main"]

    assert set(main.passes.values()) == {1, 8}, (
        "without measurements a loop of unknown length should weigh eight"
    )


@pytest.mark.parametrize("path", KERNELS, ids=lambda path: path.stem)
def test_kernels_tuned_with_their_own_measurements_still_return_their_checksums(path):
    source = path.read_text()
    assembly = compile_source(source, measured=measured_block_counts(source))

    assert run_image(assembly.image, assembly.org).registers.hl == CHECKSUMS[path.stem], (
        f"{path.stem} should compute the same checksum when tuned with measured counts"
    )


def test_word_costs_credit_prelude_words_to_the_word_that_uses_them():
    assembly = compile_source(SCAN)
    names = {cost.name for cost in word_costs(assembly, executed(assembly.image, assembly.org))}

    assert names == {"length", "main", "(startup)"}, (
        "code inlined from the prelude, such as 1+, should count for the word "
        "written by the programmer that uses it"
    )


@pytest.mark.parametrize(
    ("block", "expected"),
    [
        pytest.param("entry", "main", id="the-function-itself"),
        pytest.param("k#1.times0.body", "k", id="inlined-word"),
        pytest.param("k#1.length#4.begin0.after", "length", id="innermost-of-two"),
        pytest.param("k#1.length#4.1+#7.entry", "length", id="prelude-word-skipped"),
        pytest.param("1+#7.entry", "main", id="only-a-prelude-word"),
        pytest.param("k#1..y#5.entry", ".y", id="word-with-a-dot-in-its-name"),
        pytest.param("k#1.times0.body.pass3", "k", id="pass-of-an-unrolled-loop"),
    ],
)
def test_word_written_in_names_the_innermost_word_of_the_program(block, expected):
    assert word_written_in("main", block, frozenset({"1+"})) == expected, (
        "a block should be credited to the innermost inlined word that the "
        "programmer wrote, or to the function when there is none"
    )


VECTORED = "vector shape ( -- n ) : five ( -- n ) 5 ; : main five is shape shape shape + ;"


def test_label_can_name_an_address_inside_the_instruction_that_follows():
    assembly = assemble(
        [Label("stub"), Label("operand", ahead=1), instruction("JP nn", "stub")], 0x8000
    )

    assert assembly.symbols == {"stub": 0x8000, "operand": 0x8001}, (
        "a label one byte ahead should name the operand of the jump after it"
    )


def test_profile_counts_calls_through_a_vector_and_what_its_jump_costs():
    assembly = compile_source(VECTORED)
    counts = executed(assembly.image, assembly.org)
    costs = {cost.name: (cost.calls, cost.ticks) for cost in word_costs(assembly, counts)}
    outcome = run_image(assembly.image, assembly.org)

    assert (costs["shape"], sum(ticks for _, ticks in costs.values())) == ((2, 20), outcome.ticks), (
        "a vector is a jump of 10 T-states taken once per call through it, "
        "and with it counted the profile should add up to the run"
    )
