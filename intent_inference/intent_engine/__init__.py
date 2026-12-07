from .engine import IntentEngine
from .space import IntentSpace

__all__ = ["IntentEngine", "IntentSpace", "AriaEngine"]


def __getattr__(name):
    # AriaEngine needs numpy; import lazily so the v1 engine stays stdlib-only.
    if name == "AriaEngine":
        from .aria import AriaEngine
        return AriaEngine
    raise AttributeError(name)
