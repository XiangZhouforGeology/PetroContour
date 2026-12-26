"""Cooperative progress notifications shared by headless and desktop pipelines."""

from contextlib import contextmanager
from contextvars import ContextVar

_listener = ContextVar("analysis_progress", default=None)


class Cancelled(Exception):
    """A caller discarded the in-flight snapshot before it was applied."""


@contextmanager
def listening(callback):
    token = _listener.set(callback)
    try:
        yield
    finally:
        _listener.reset(token)


def report(stage, done=0, total=0):
    listener = _listener.get()
    if listener is not None:
        listener(stage, done, total)
