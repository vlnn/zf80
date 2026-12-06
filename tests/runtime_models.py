from zf80 import runtime

CELL = 0x10000


def quotient_and_remainder(dividend, divisor):
    return dividend // divisor, dividend % divisor


EXPECTED = {
    runtime.MULTIPLY: lambda a, b: (a * b % CELL,),
    runtime.MULTIPLY_BYTES: lambda a, b: (a * b,),
    runtime.MULTIPLY_TO_DOUBLE: lambda a, b: (a * b % CELL, a * b // CELL),
    runtime.MULTIPLY_BY_BYTE_TO_DOUBLE: lambda a, b: (a * b % CELL, a * b // CELL),
    runtime.DIVIDE: quotient_and_remainder,
    runtime.DIVIDE_BY_BYTE: quotient_and_remainder,
    runtime.DIVIDE_BY_SMALL: quotient_and_remainder,
    runtime.DIVIDE_BYTES: quotient_and_remainder,
    runtime.DIVIDE_BYTE_BY_SMALL: quotient_and_remainder,
}
DIVISIONS = {name for name, model in EXPECTED.items() if model is quotient_and_remainder}
