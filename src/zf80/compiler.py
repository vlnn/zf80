from zf80.codegen import generate
from zf80.instructions import Assembly, assemble
from zf80.lower import lower
from zf80.optimize import optimize
from zf80.parser import parse
from zf80.tuning import tuned

DEFAULT_ORG = 0x8000


def compile_source(source: str, org: int = DEFAULT_ORG) -> Assembly:
    return assemble(generate(tuned(optimize(lower(parse(source))))), org)
