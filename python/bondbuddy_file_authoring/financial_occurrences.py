"""Compatibility facade for the frozen financial occurrence checker."""
try:
    from .financial.primitives import *
    from .financial.parsing import *
    from .financial.identity import *
    from .financial.plan import *
    from .financial.auditing import *
    from .financial.repair import *
except ImportError:  # standalone model workspace
    from financial.primitives import *
    from financial.parsing import *
    from financial.identity import *
    from financial.plan import *
    from financial.auditing import *
    from financial.repair import *
