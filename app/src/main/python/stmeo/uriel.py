"""Adapter for a trusted U.R.I.E.L. host process, not for model-owned Python."""
from dataclasses import asdict
from typing import Callable, Mapping
from .engine import Engine, State, SecurityError

class UrielGate:
    def __init__(self, engine: Engine, token: str, handlers: Mapping[str, Callable],
                 *, context: frozenset | None = None):
        self._engine = engine
        self._token = token
        self._handlers = dict(handlers)
        self._context = context

    def _parse(self, proposal):
        if type(proposal) is not dict or set(proposal) != {"operation","resource"}:
            raise SecurityError("Only operation and resource accepted from model")
        return proposal["operation"], proposal["resource"]

    def propose(self, proposal):
        """Model-visible information; no session token or approval identifier."""
        op, resource = self._parse(proposal)
        decision = self._engine.evaluate(self._token,op,resource,context=self._context)
        public = asdict(decision)
        public["state"] = decision.state.value
        public.pop("confirmation_id")
        return public

    def run(self, proposal, *, human_confirm: Callable[[str,str],bool] | None = None):
        """Host-only control path; callback must be independent of the LLM."""
        op, resource = self._parse(proposal)
        decision = self._engine.evaluate(self._token,op,resource,context=self._context)
        approval = None
        if decision.state == State.CONFIRM:
            if human_confirm is None or human_confirm(op,resource) is not True:
                raise SecurityError("Human approval not received")
            approval = decision.confirmation_id
        elif decision.state != State.ALLOWED:
            raise SecurityError("Action not authorized; alternatives require a new proposal")
        return self._engine.dispatch(self._token,op,resource,self._handlers,
                                     context=self._context,approval=approval)
