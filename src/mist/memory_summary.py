"""One bounded, transient summary proposal per explicit terminal session."""
from time import monotonic

from mist.errors import ErrorCode, MistError


class SummarySession:
    def __init__(self, store, *, clock=monotonic):
        self.store = store
        self._clock = clock
        self._proposal = None
        self._deadline = 0.0

    def clear(self):
        self._proposal = None
        self._deadline = 0.0

    def propose(self, item_ids, content, source, project=None):
        proposal = self.store.prepare_summary(item_ids, content, source, project)
        self._proposal = proposal
        self._deadline = self._clock() + 600
        return proposal

    def _current(self, token):
        if self._proposal is None or self._clock() >= self._deadline:
            self.clear()
            raise MistError(ErrorCode.MEMORY_INVALID)
        if str(self._proposal.id) != token:
            raise MistError(ErrorCode.MEMORY_INVALID)
        return self._proposal

    def inspect(self, token, project=None):
        proposal = self._current(token)
        try:
            parents = self.store.inspect_summary(proposal, project)
        except MistError:
            self.clear()
            raise
        return proposal, parents

    def apply(self, token, source, project=None):
        proposal = self._current(token)
        try:
            return self.store.apply_summary(proposal, source, project)
        finally:
            self.clear()

    def discard(self, token):
        self._current(token)
        self.clear()
