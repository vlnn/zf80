"""A level for tests of what one pass of a loop costs."""

from dataclasses import replace

from zf80.levels import DEFAULT

ONE_BODY_PER_TEST = replace(DEFAULT, unroll_limit=0)
