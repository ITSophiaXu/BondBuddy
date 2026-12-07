"""Authoritative default modes for actions that can change a deliverable."""
import os


MODES = {
    "F1": "write", "F2": "write", "F3": "shadow", "F4": "shadow", "F5": "shadow",
    "F6": "shadow", "F7-glossary": "write", "F7-caption": "write",
    "B0": "write", "B1": "write", "B2": "write", "B3-revert": "write",
    "B3-fill": "write", "B4-period": "write", "B4-amount": "shadow",
    "C7": "shadow", "C8": "shadow", "C9": "shadow",
}


def assert_registered(action):
    if action not in MODES:
        raise ValueError("HOST_ACTION_UNREGISTERED")


def mode(action):
    assert_registered(action)
    names = {action, action.split("-")[0]}
    for env_key, state in (("BB_FINANCE_RULES_DISABLED", "disabled"), ("BB_FINANCE_RULES_SHADOW", "shadow")):
        if names.intersection(v.strip() for v in os.environ.get(env_key, "").split(",")):
            return state
    return MODES[action]
