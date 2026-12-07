"""Real fault injection for the recovery demo. An injected agent raises a genuine
exception on every attempt until the fault is cleared (e.g. on resume)."""
import threading
from .. import config

_lock = threading.Lock()
_active: set[str] = set(filter(None, (s.strip() for s in config.FAIL_AGENT.split(","))))


class InjectedFault(RuntimeError):
    pass


def inject(name: str):
    with _lock:
        _active.add(name)


def clear(name: str | None = None):
    with _lock:
        _active.discard(name) if name else _active.clear()


def active() -> list[str]:
    return sorted(_active)


def check(name: str):
    with _lock:
        hit = name in _active
    if hit:
        raise InjectedFault(f"Injected fault in agent '{name}'")
