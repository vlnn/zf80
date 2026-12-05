from zf80.codegen import generate
from zf80.instructions import Assembly, assemble
from zf80.lower import lower
from zf80.optimize import optimize
from zf80.parser import parse

DEFAULT_ORG = 0x8000


def compile_source(source: str, org: int = DEFAULT_ORG) -> Assembly:
    return assemble(generate(optimize(lower(parse(source)))), org)
