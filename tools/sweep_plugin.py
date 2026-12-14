"""The pytest plugin each run of the mutation sweep loads, as `tools/mutation.py` names it.

A mutant that loops while it allocates would fill the sweep's data limit, and with no data left
whatever runs next fails as well: pytest reading the test's output and writing its traceback, and
pluggy handing the failure from one hook to the next. The failures pytest cannot report end its
session in an exception out of `pytest.main`, which mutmut counts as no verdict. So a test stops
short of the limit: while it runs, a timer on the process's CPU time reads the data it holds each
`INTERVAL` seconds, and past the limit less `HEADROOM` fails the test with `pytest.fail`, as
pytest-timeout's signal method fails a test past its time. The exception `pytest.fail` raises is
no `Exception`, so code the test runs that catches every error, or `MemoryError`, does not hold it
back, and pytest reports the failure with `HEADROOM` left.

A run with no data limit, the suite's own, starts no timer.
"""

from __future__ import annotations

import os
import resource
import signal
from collections.abc import Generator
from types import FrameType

import pytest

#: What a test leaves of the data limit: one holding more than the limit less this is stopped.
#: A loop writes what it allocates, and writing 512 MiB takes 30 ms of CPU or more, so the timer
#: reads it several times before it would cross this.
HEADROOM = 1 << 29
#: The CPU seconds between two readings of the data a test holds.
INTERVAL = 0.01
#: The bytes of a page, the unit `/proc/self/statm` counts in.
_PAGE = os.sysconf("SC_PAGE_SIZE")


def _data(statm: int) -> int:
    """Return the data the process holds, in bytes: its `/proc/self/statm`'s sixth field."""
    return int(os.pread(statm, 256, 0).split()[5]) * _PAGE


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call() -> Generator[None, object, object]:
    """Fail a test, while it runs, once it holds more than the data limit less `HEADROOM`."""
    limit, _ = resource.getrlimit(resource.RLIMIT_DATA)
    if limit == resource.RLIM_INFINITY:
        return (yield)
    bound = limit - HEADROOM
    statm = os.open("/proc/self/statm", os.O_RDONLY)

    def stop(_signal: int, _frame: FrameType | None) -> None:
        if _data(statm) > bound:
            signal.setitimer(signal.ITIMER_PROF, 0)
            pytest.fail(f"the test holds more than the sweep's {bound} bytes of data")

    previous = signal.signal(signal.SIGPROF, stop)
    signal.setitimer(signal.ITIMER_PROF, INTERVAL, INTERVAL)
    try:
        return (yield)
    finally:
        signal.setitimer(signal.ITIMER_PROF, 0)
        signal.signal(signal.SIGPROF, previous)
        os.close(statm)
