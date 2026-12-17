"""The one pytest helper the ported DocIR cases use, so the suite runs under plain unittest."""
from contextlib import contextmanager


@contextmanager
def raises(kind):
    try:
        yield
    except kind:
        return
    raise AssertionError(f"{kind.__name__} not raised")
