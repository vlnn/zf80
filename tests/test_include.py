import pytest

from zf80 import parser
from zf80.cli import main
from zf80.compiler import compile_source
from zf80.errors import CompileError
from zf80.harness import run_image
from zf80.lower import lower
from zf80.parser import parse

TWICE = ": twice ( n -- k ) 2* ;"


@pytest.fixture
def library(tmp_path, monkeypatch):
    shipped = tmp_path / "shipped"
    shipped.mkdir()
    monkeypatch.setattr(parser, "LIBRARY", shipped)
    return shipped


@pytest.fixture
def project(tmp_path):
    def write(files):
        for name, text in files.items():
            path = tmp_path / "project" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        return tmp_path / "project" / next(iter(files))

    return write


def left_by_main(path):
    source = path.read_text()
    assembly = compile_source(source, path=path)
    run = run_image(assembly.image, assembly.org)
    count = lower(parse(source, path)).functions["main"].result_count
    return tuple(run.word(assembly.symbols[f"slot:main.r{k}"]) for k in range(count))


def error_for(path):
    with pytest.raises(CompileError) as raised:
        compile_source(path.read_text(), path=path)
    return raised.value


@pytest.mark.parametrize(
    ("files", "left", "why"),
    [
        (
            {"main.zf": "include lib.zf : main ( -- n ) 5 twice ;", "lib.zf": TWICE},
            (10,),
            "INCLUDE should bring in the words of a file beside the one that names it",
        ),
        (
            {"main.zf": ": main ( -- n ) 5 twice ; include lib.zf", "lib.zf": TWICE},
            (10,),
            "a word should be usable above the INCLUDE that brings it",
        ),
        (
            {
                "main.zf": "include sub/a.zf : main ( -- n ) 5 thrice ;",
                "sub/a.zf": "include b.zf : thrice ( n -- k ) dup twice + ;",
                "sub/b.zf": TWICE,
            },
            (15,),
            "a file should find what it includes beside itself, not beside the main file",
        ),
        (
            {
                "main.zf": "include a.zf include b.zf : main ( -- n ) 1 a b ;",
                "a.zf": "include common.zf : a ( n -- k ) twice ;",
                "b.zf": "include common.zf : b ( n -- k ) twice 1+ ;",
                "common.zf": TWICE,
            },
            (5,),
            "a file named by two others should be read once",
        ),
        (
            {
                "main.zf": "include a.zf : main ( -- n ) 1 a ;",
                "a.zf": "include b.zf : a ( n -- k ) b 1+ ;",
                "b.zf": "include a.zf include ./b.zf : b ( n -- k ) 2* ;",
            },
            (3,),
            "files that include each other, or themselves, should each be read once",
        ),
        (
            {"main.zf": "include main.zf : main ( -- n ) 7 ;"},
            (7,),
            "the main file should count as read already",
        ),
        (
            {"main.zf": "include consts.zf bytes: t three three ; : main ( -- n ) t 1+ c@ three + ;", "consts.zf": "3 constant three"},
            (6,),
            "a constant from an included file should fill data after the INCLUDE",
        ),
        (
            {"main.zf": "include text.zf : main ( -- n ) text.rows ;", "text.zf": "module text 24 constant rows end"},
            (24,),
            "an included file should be able to hold a module",
        ),
    ],
)
def test_include_reads_another_file_into_the_program(project, files, left, why):
    assert left_by_main(project(files)) == left, why


def test_include_finds_a_file_in_the_library_when_none_is_beside_the_source(project, library):
    (library / "lib.zf").write_text(TWICE)
    path = project({"main.zf": "include lib.zf : main ( -- n ) 5 twice ;"})
    assert left_by_main(path) == (10,), "a file not beside the source should be taken from the library"


def test_include_prefers_the_file_beside_the_source_to_the_library(project, library):
    (library / "lib.zf").write_text(": twice ( n -- k ) 3 * ;")
    path = project({"main.zf": "include lib.zf : main ( -- n ) 5 twice ;", "lib.zf": TWICE})
    assert left_by_main(path) == (10,), "the file beside the source should hide the library's"


def test_include_in_a_library_file_finds_its_neighbour_in_the_library(project, library):
    (library / "lib.zf").write_text("include deep.zf : twice ( n -- k ) double ;")
    (library / "deep.zf").write_text(": double ( n -- k ) 2* ;")
    path = project({"main.zf": "include lib.zf : main ( -- n ) 5 twice ;"})
    assert left_by_main(path) == (10,), "a library file should include another library file"


def test_include_in_source_without_a_file_looks_in_the_library_only(library):
    (library / "lib.zf").write_text(TWICE)
    assembly = compile_source("include lib.zf : main ( -- n ) 5 twice ;")
    assert assembly.image, "source given as text should still include from the library"


@pytest.mark.parametrize(
    ("files", "message", "file", "line"),
    [
        ({"main.zf": ": main ( -- ) ;\ninclude"}, "INCLUDE needs a file name", None, 2),
        ({"main.zf": "include nope.zf"}, "cannot find 'nope.zf' to include", None, 1),
        ({"main.zf": ": main ( -- ) include lib.zf ;", "lib.zf": ""}, "'INCLUDE' inside a definition; is a ';' missing?", None, 1),
        ({"main.zf": "module m include lib.zf end", "lib.zf": ""}, "INCLUDE belongs outside a module", None, 1),
        ({"main.zf": "include lib.zf", "lib.zf": "\n: twice ( n -- k ) nosuch ;\n: main ( -- ) ;"}, "unknown word 'nosuch'", "lib.zf", 2),
        ({"main.zf": "include lib.zf", "lib.zf": "include deeper.zf"}, "cannot find 'deeper.zf' to include", "lib.zf", 1),
        ({"main.zf": "include lib.zf\n: twice ( -- ) ; : main ( -- ) ;", "lib.zf": TWICE}, "'twice' is already defined", None, 2),
        ({"main.zf": "include sub", "sub/x.zf": ""}, "cannot find 'sub' to include", None, 1),
    ],
)
def test_include_misused_is_rejected_where_it_went_wrong(project, files, message, file, line):
    path = project(files)
    error = error_for(path)
    named = error.file and str(path.parent / file)
    assert (error.message, error.file, error.line) == (message, named, line), (
        f"{files} should be refused with {message!r} at line {line} of {file or 'the main file'}"
    )


def test_include_without_a_source_file_cannot_find_a_file_beside_nothing(library):
    with pytest.raises(CompileError) as raised:
        compile_source("include lib.zf : main ( -- ) ;")
    assert raised.value.message == "cannot find 'lib.zf' to include", (
        "text with no file has nothing beside it, and the library has no such file"
    )


def test_cli_compiles_a_program_that_includes_a_file(project):
    path = project({"main.zf": "include lib.zf : main ( -- n ) 5 twice ;", "lib.zf": TWICE})
    assert main([str(path)]) == 0, "the command line should find the file beside the source"
    assert path.with_suffix(".z80").exists(), "and write the snapshot"


def test_cli_reports_an_error_in_an_included_file_under_that_file(project, capsys):
    path = project({"main.zf": "include lib.zf : main ( -- ) ;", "lib.zf": "\n  : twice nosuch ;"})
    status = main([str(path)])
    assert (status, capsys.readouterr().err.strip()) == (
        1,
        f"{path.parent / 'lib.zf'}:2:11: unknown word 'nosuch'",
    ), "an error in an included file should print with that file's name and position"


def test_cli_measures_a_program_that_includes_a_file(project, tmp_path):
    path = project({"main.zf": "include lib.zf : main ( -- n ) 5 twice ;", "lib.zf": TWICE})
    counts = tmp_path / "counts.json"
    assert main([str(path), "--tune", str(counts)]) == 0, (
        "measuring for --tune should find the included file as compiling does"
    )
    assert counts.exists(), "and write the counts it measured"
