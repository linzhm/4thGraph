"""Serialize holder actions and gate reads while a regtest view is changing."""

from threading import Condition

from role_demo_backend import SCHEMA
from role_demo_update import PreviewStale


HOLDER_ACTIONS = {"current": "transfer", "child_transfer": "republish"}
ROLES = ("visitor", "holder", "root", "server")


class LiveRoleSession:
    def __init__(self, query):
        self._query = dict(query)
        self._condition = Condition()
        self._demo = None
        self._status = "starting"
        self._phase = None
        self._control_outpoint = None
        self._wasm_auction = None
        self._generation = 0
        self._pending = None
        self._error = None
        self._transfer_confirmed = False

    def confirm_transfer(self):
        # The node's callback arrives before export and the Overlay handoff.
        with self._condition:
            self._transfer_confirmed = True

    def present(self, demo, phase, control_outpoint, *, wasm_auction=None):
        with self._condition:
            self._demo = demo
            self._phase = phase
            self._control_outpoint = control_outpoint
            self._wasm_auction = wasm_auction
            self._status = "ready"
            self._generation += 1

    def fail(self, error):
        with self._condition:
            self._status = "failed"
            self._error = str(error)[:256]
            self._generation += 1

    def next_action(self):
        with self._condition:
            self._condition.wait_for(lambda: self._pending is not None)
            action, self._pending = self._pending, None
            return action

    def state(self):
        with self._condition:
            if self._demo is None:
                state = {"schema": SCHEMA, "view": None, "default_query": self._query,
                         "providers": [], "provider_endpoints": {}, "limitations": []}
            else:
                state = self._demo.state()
            if self._status == "ready":
                action = HOLDER_ACTIONS.get(self._phase)
                if action is not None:
                    state["capabilities"]["holder"].append(action)
                if self._wasm_auction is not None:
                    state["wasm_auction"] = self._wasm_auction
            else:
                state["capabilities"] = {role: [] for role in ROLES}
                state["view"] = None
            state["mode"] = "local_direct_live_regtest"
            state["live"] = {"status": self._status, "phase": self._phase,
                             "control_outpoint": self._control_outpoint if self._status == "ready" else None,
                             "transfer_confirmed": self._transfer_confirmed}
            if self._error is not None:
                state["live"]["error"] = self._error
            return state

    def apply(self, request):
        if type(request) is not dict:
            raise ValueError("expected an action object")
        action = request.get("action")
        with self._condition:
            if action in ("transfer", "republish"):
                if (request.get("role") != "holder"
                        or set(request) != {"role", "action", "target", "control_outpoint"}):
                    raise ValueError("expected a holder action with the approved target and control outpoint")
                if self._status != "ready" or HOLDER_ACTIONS.get(self._phase) != action:
                    raise PreviewStale("holder action is no longer available in this phase")
                if (request["target"] != self._demo.binding.target
                        or request["control_outpoint"] != self._control_outpoint):
                    raise PreviewStale("holder action refers to a different confirmed state")
                self._status = "transferring" if action == "transfer" else "publishing"
                self._generation += 1
                self._pending = {"role": "holder", "action": action}
                self._condition.notify()
                return {"status": "pending", "action": action}
            if self._status != "ready":
                return {"status": "evidence_unavailable", "reason": "no active confirmed view for queries"}
            demo, generation = self._demo, self._generation

        result = demo.apply(request)
        with self._condition:
            if self._generation != generation:
                return {"status": "evidence_unavailable", "reason": "confirmed view changed during lookup"}
            return result
