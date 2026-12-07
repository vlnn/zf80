import json

import pytest

from zf80 import cli
from zf80.banking import stack_room
from zf80.cli import main
from zf80.compiler import compile_source, measured_block_counts
from zf80.levels import DEFAULT, FAST, LEVELS, SMALL
from zf80.machines import MACHINES
from zf80.snapshot import sna_snapshot, z80_snapshot

SOURCE = ": main 0 200 times i 1+ + next ;"
PRODUCT = "create b 2 allot : main b c@ b 1+ c@ * ;"


def expected_snapshot(source, org=0x8000):
    assembly = compile_source(source, org=org)
    return z80_snapshot(
        assembly.image, org=org, start=assembly.symbols["start"], stack_top=0
    )


@pytest.fixture
def source_file(tmp_path):
    path = tmp_path / "total.zf"
    path.write_text(SOURCE)
    return path


def test_cli_writes_a_snapshot_next_to_the_source(source_file):
    status = main([str(source_file)])

    assert (status, source_file.with_suffix(".z80").read_bytes()) == (
        0,
        expected_snapshot(SOURCE),
    ), "zf80 FILE.zf should write FILE.z80 holding the compiled program"


def test_cli_honours_the_output_option(source_file, tmp_path):
    output = tmp_path / "elsewhere" / "game.z80"
    output.parent.mkdir()

    status = main([str(source_file), "-o", str(output)])

    assert (status, output.read_bytes()) == (0, expected_snapshot(SOURCE)), (
        "-o should choose where the snapshot is written"
    )


@pytest.mark.parametrize(
    ("argument", "org"),
    [
        pytest.param("0x6000", 0x6000, id="hex"),
        pytest.param("49152", 0xC000, id="decimal"),
    ],
)
def test_cli_honours_the_org_option(source_file, argument, org):
    main([str(source_file), "--org", argument])

    assert source_file.with_suffix(".z80").read_bytes() == expected_snapshot(
        SOURCE, org
    ), "--org should move the image"


def test_cli_reports_compile_errors_with_file_and_position(tmp_path, capsys):
    path = tmp_path / "broken.zf"
    path.write_text(": main\n  nosuch ;")

    status = main([str(path)])

    assert (status, capsys.readouterr().err.strip()) == (
        1,
        f"{path}:2:3: unknown word 'nosuch'",
    ), "a compile error should print as file:line:column: message and exit 1"


def test_cli_writes_nothing_when_compilation_fails(tmp_path):
    path = tmp_path / "broken.zf"
    path.write_text(": main nosuch ;")

    main([str(path)])

    assert not path.with_suffix(".z80").exists(), (
        "a failed compilation should not leave a snapshot behind"
    )


def test_cli_reports_a_missing_source_file(tmp_path, capsys):
    status = main([str(tmp_path / "absent.zf")])

    assert (status, "absent.zf" in capsys.readouterr().err) == (1, True), (
        "a missing source file should be reported on stderr with exit status 1"
    )


@pytest.mark.parametrize(
    ("source", "options", "message"),
    [
        pytest.param(": helper ;", [], "program has no 'main' word", id="no-main"),
        pytest.param(
            SOURCE,
            ["--org", "0x1000"],
            "image at 0x1000 starts below RAM",
            id="org-in-rom",
        ),
    ],
)
def test_cli_reports_errors_without_a_position(
    tmp_path, capsys, source, options, message
):
    path = tmp_path / "program.zf"
    path.write_text(source)

    status = main([str(path), *options])

    assert (status, capsys.readouterr().err.strip()) == (1, f"{path}: {message}"), (
        "errors without a source position should print as file: message"
    )


@pytest.mark.parametrize(
    ("flag", "level"),
    [
        pytest.param("-Os", SMALL, id="small"),
        pytest.param("-O2", DEFAULT, id="default"),
        pytest.param("-O3", FAST, id="fast"),
    ],
)
def test_cli_compiles_at_the_level_its_flag_names(tmp_path, flag, level):
    path = tmp_path / "product.zf"
    path.write_text(PRODUCT)
    assembly = compile_source(PRODUCT, level=level)
    expected = z80_snapshot(
        assembly.image, org=assembly.org, start=assembly.symbols["start"], stack_top=0
    )

    main([str(path), flag])

    assert path.with_suffix(".z80").read_bytes() == expected, (
        f"zf80 {flag} should compile with the limits of that level"
    )


def test_cli_compiles_at_the_default_level_without_a_flag(tmp_path):
    path = tmp_path / "product.zf"
    path.write_text(PRODUCT)
    main([str(path)])
    plain = path.with_suffix(".z80").read_bytes()
    main([str(path), "-O2"])

    assert plain == path.with_suffix(".z80").read_bytes(), (
        "zf80 without a level flag should compile as -O2 does"
    )


def test_cli_levels_differ_where_a_limit_bites(tmp_path):
    path = tmp_path / "product.zf"
    path.write_text(PRODUCT)
    sizes = []
    for flag in ("-Os", "-O2"):
        main([str(path), flag, "-o", str(tmp_path / f"{flag}.z80")])
        sizes.append(len(compile_source(PRODUCT, level=LEVELS[flag[2:]]).image))

    assert sizes[0] < sizes[1], "-Os should produce a shorter image than -O2 for a multiplication"


def sna_of(source):
    assembly = compile_source(source)
    return sna_snapshot(
        assembly.image, org=assembly.org, start=assembly.symbols["start"], stack_top=0
    )


@pytest.mark.parametrize(
    ("options", "written"),
    [
        pytest.param(["--format", "sna"], "total.sna", id="format-names-the-file"),
        pytest.param(["-o", "out.sna"], "out.sna", id="output-suffix-chooses-the-format"),
        pytest.param(["--format", "sna", "-o", "image.bin"], "image.bin", id="format-wins-over-the-suffix"),
    ],
)
def test_cli_writes_a_sna_file_when_asked(source_file, options, written):
    options = [o if not o.endswith((".sna", ".bin")) else str(source_file.parent / o) for o in options]

    main([str(source_file), *options])

    assert (source_file.parent / written).read_bytes() == sna_of(SOURCE), (
        "zf80 should write a .sna file for --format sna or an output named *.sna"
    )


LOOPING = "create b 1 allot : main 200 b c! 0 b c@ times 1+ next ;"


def test_cli_writes_a_symbol_map_sorted_by_address(source_file, tmp_path):
    map_file = tmp_path / "total.map"
    main([str(source_file), "--map", str(map_file)])
    symbols = compile_source(SOURCE).symbols
    lines = map_file.read_text().splitlines()

    assert lines == [
        f"{address:04X} {name}" for name, address in sorted(symbols.items(), key=lambda s: (s[1], s[0]))
    ], "--map should list every symbol with its address, lowest first"


def test_cli_prints_a_profile_of_the_compiled_program(source_file, capsys):
    main([str(source_file), "--profile"])
    lines = capsys.readouterr().out.splitlines()

    assert (lines[0].split(), lines[1].split()[0]) == (
        ["word", "calls", "T-states", "share"],
        "main",
    ), "--profile should run the program and print where its T-states went"


def test_cli_tuning_measures_once_and_keeps_the_counts_in_a_file(tmp_path):
    path = tmp_path / "loop.zf"
    path.write_text(LOOPING)
    counts_file = tmp_path / "loop.counts"

    main([str(path), "--tune", str(counts_file)])

    assert json.loads(counts_file.read_text()) == measured_block_counts(LOOPING), (
        "--tune FILE should run the program, count its blocks and write the counts to FILE"
    )


def test_cli_tuning_reuses_the_counts_already_in_the_file(tmp_path, mocker):
    path = tmp_path / "loop.zf"
    path.write_text(LOOPING)
    counts_file = tmp_path / "loop.counts"
    counts = measured_block_counts(LOOPING)
    counts_file.write_text(json.dumps(counts))
    measuring = mocker.patch("zf80.cli.measured_block_counts")
    compiling = mocker.spy(cli, "compile_source")

    main([str(path), "--tune", str(counts_file)])

    assert (measuring.called, compiling.call_args.kwargs["measured"]) == (False, counts), (
        "--tune FILE should compile with the counts in FILE when it exists, so "
        "that a build can be repeated without running the program again"
    )


BANKED = ": far ( a b -- c ) + ; bank 1 : main 3 4 far ;"
PAGED_STACK_TOP = 0xC000


@pytest.fixture
def banked_file(tmp_path):
    path = tmp_path / "banked.zf"
    path.write_text(BANKED)
    return path


def paged_snapshot(writer, machine):
    assembly = compile_source(BANKED, machine=machine)
    return writer(
        assembly.image,
        org=assembly.org,
        start=assembly.symbols["start"],
        stack_top=PAGED_STACK_TOP,
        machine=machine,
        banks=assembly.banks,
    )


@pytest.mark.parametrize(
    ("name", "format", "writer"),
    [
        pytest.param("128k", "z80", z80_snapshot, id="128k-z80"),
        pytest.param("128k", "sna", sna_snapshot, id="128k-sna"),
        pytest.param("scorpion", "z80", z80_snapshot, id="scorpion-z80"),
    ],
)
def test_cli_builds_for_the_machine_asked_for(banked_file, name, format, writer):
    status = main([str(banked_file), "--machine", name, "--format", format])

    assert (status, banked_file.with_suffix(f".{format}").read_bytes()) == (
        0,
        paged_snapshot(writer, MACHINES[name]),
    ), (
        "--machine should compile for that machine and write its snapshot, "
        "with the stack below the paged window"
    )


@pytest.mark.parametrize(
    ("options", "message"),
    [
        pytest.param([], "'far' is placed in RAM page 1, but the 48k has no paged memory", id="48k-has-no-pages"),
        pytest.param(
            ["--machine", "scorpion", "--format", "sna"],
            "a .sna file cannot describe the scorpion",
            id="scorpion-sna",
        ),
    ],
)
def test_cli_refuses_what_a_machine_cannot_do(banked_file, capsys, options, message):
    status = main([str(banked_file), *options])

    assert (status, message in capsys.readouterr().err, banked_file.with_suffix(".z80").exists()) == (
        1,
        True,
        False,
    ), f"zf80 {' '.join(options)} should fail saying '{message}' and write nothing"


def test_cli_profiles_a_program_with_words_in_pages(banked_file, capsys):
    status = main([str(banked_file), "--machine", "128k", "--profile"])
    rows = {line.split()[0]: line.split()[1] for line in capsys.readouterr().out.splitlines()}

    assert (status, rows.get("far"), "(paging)" in rows) == (0, "1", True), (
        "--profile should follow a banked program into its pages: one call "
        "of 'far', and a row for what changing pages cost"
    )


def test_cli_tunes_a_program_with_words_in_pages(banked_file, tmp_path):
    counts_file = tmp_path / "counts.json"
    status = main([str(banked_file), "--machine", "128k", "--tune", str(counts_file)])

    assert (status, json.loads(counts_file.read_text()).get("block:far/entry")) == (0, 1), (
        "--tune should measure a banked program and record that far's entry ran once"
    )


def test_cli_map_names_the_page_of_symbols_in_pages(banked_file, tmp_path):
    map_file = tmp_path / "banked.map"
    main([str(banked_file), "--machine", "128k", "--map", str(map_file)])
    lines = map_file.read_text().splitlines()

    assert (lines[0], lines[-2:]) == (
        "8000 entry",
        ["01:C000 block:far/entry", "01:C000 word:far"],
    ), (
        "--map should list resident symbols by address and those in a page "
        "after them, with the page before the address"
    )


LONG = "3 * 7 + dup 5 * xor " * 6
OVERFLOWING = (
    "variable seed "
    f": setup ( n -- m ) {LONG} ; "
    f": step ( n -- m ) {LONG} 1+ ; "
    ": main seed @ setup 100 times step next ;"
)


def org_leaving_room_for_all_but(source, bytes_too_many):
    whole = compile_source(source)
    return 0xC000 - stack_room(whole.stack_need) - len(whole.image) + bytes_too_many


@pytest.fixture
def overflowing_file(tmp_path):
    path = tmp_path / "long.zf"
    path.write_text(OVERFLOWING)
    return path


def test_cli_says_which_words_it_moved_to_pages(overflowing_file, capsys):
    org = org_leaving_room_for_all_but(OVERFLOWING, 1)
    status = main([str(overflowing_file), "--machine", "128k", "--org", hex(org)])

    assert (status, capsys.readouterr().err) == (
        0,
        f"{overflowing_file}: moved to RAM pages to fit: setup (page 0)\n",
    ), "a word the compiler moved by itself should be named, with its page, on stderr"


@pytest.mark.parametrize(
    "options",
    [
        pytest.param([], id="48k"),
        pytest.param(["--machine", "128k"], id="128k-with-room"),
    ],
)
def test_cli_stays_quiet_when_nothing_moved(overflowing_file, capsys, options):
    status = main([str(overflowing_file), *options])

    assert (status, capsys.readouterr().err) == (0, ""), (
        "a build that fits should print nothing"
    )
