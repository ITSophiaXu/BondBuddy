"""[Phase 3/4] DocIR host package: unit cases ported from the DocIR POC, run under unittest.

The POC cases are plain `test_*` functions (pytest style). Each becomes one unittest method here; a
`tmp_path` parameter receives a fresh temporary directory.
"""
import importlib
import inspect
import tempfile
import unittest
from pathlib import Path

MODULES = ["context_cases", "lint_cases", "exporter_cases", "prompts_cases"]


def _wrap(fn):
    params = inspect.signature(fn).parameters

    def method(self):
        if "tmp_path" in params:
            with tempfile.TemporaryDirectory() as d:
                fn(tmp_path=Path(d))
        else:
            fn()
    method.__doc__ = fn.__doc__
    return method


for name in MODULES:
    module = importlib.import_module(f"docir_cases.{name}")
    cases = {f"test_{n[5:]}": _wrap(f) for n, f in vars(module).items() if n.startswith("test_") and callable(f)}
    globals()[f"DocIR{name.split('_')[0].title()}Test"] = type(f"DocIR{name.split('_')[0].title()}Test", (unittest.TestCase,), cases)

if __name__ == "__main__":
    unittest.main()
