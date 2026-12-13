"""Exercise the real selector parser without importing crypto adapters."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from sdk.python import bridge


class PassiveAdapter:
    def __init__(self, project):
        self.project = project

    def lock(self, key, profile, *values):
        if key != b"\x01" or profile not in (None, "p2pk"):
            raise ValueError("unexpected passive lock selection")
        if self.project == "p2pkh-r1-deferred":
            if values != (0,):
                raise ValueError("expected explicit zero")
            return b"\x52"
        if values:
            raise ValueError("unexpected passive value")
        return b"\x51" if profile is None else b"\x53"

    def recognize(self, script, key, *values, **details):
        if (script == b"\x51" and key is None and not values) or (
            script == b"\x52" and key == b"\x01" and values == (0,)
        ):
            return {"template": "p2pkh"}
        raise ValueError("unexpected passive recognition selection")


if __name__ == "__main__":
    bridge.adapter_for = PassiveAdapter
    bridge.main()
