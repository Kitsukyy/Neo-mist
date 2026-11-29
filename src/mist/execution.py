"""Presentation-independent progress and cooperative cancellation."""
from dataclasses import dataclass
from threading import Event, RLock
from typing import Callable

from mist.errors import ErrorCode, MistError


@dataclass(frozen=True)
class Progress:
    kind: str
    text: str = ''


class Execution:
    def __init__(self, observer: Callable[[Progress], None] | None = None):
        self.observer = observer
        self.cancelled = Event()
        self._lock = RLock()
        self._observer_lock = RLock()
        self.generation_budget = None
        self.context_guard = None
        self.response_validator = None
        self.response_transformer = None
        self.structured_streaming = True
        self.structured_repair = 0
        self.journal = None
        self.pause_requested = Event()
        self.run_store = None
        self.run_id = None
        self._interrupt = None
        self._process_input = self._process_eof = self._process_resize = None

    def emit(self, kind, text=''):
        self.check()
        self.publish(kind, text)

    def publish(self, kind, text='', *, record=True):
        # Receipts for already-applied effects must remain visible after cancellation.
        if record and self.journal is not None and kind in ('process_event','turn','verification_event','context_decision','temperament_decision','relationship_decision','preference_decision','initiative_decision','initiative_presented','initiative_suppressed','communication_decision','communication_validation','agent_memory','cognitive_plan','cognitive_assessment'):
            self.journal.event(kind, text)
        if self.observer is not None:
            with self._observer_lock:
                self.observer(Progress(kind, text))

    def pause(self):
        """Pause at the next safe boundary; do not kill a tool mid-effect."""
        self.pause_requested.set()

    def enqueue(self, text):
        if self.run_store is None or self.run_id is None:return False
        self.run_store.enqueue(self.run_id,text)
        return True

    def check(self):
        if self.cancelled.is_set():
            raise MistError(ErrorCode.CANCELLED)

    def cancel(self):
        with self._lock:
            self.cancelled.set()
            if self._interrupt is not None:
                self._interrupt()

    def interrupt_with(self, callback):
        with self._lock:
            self._interrupt = callback
            if callback is not None and self.cancelled.is_set():
                callback()

    def bind_process_input(self, send, eof, resize):
        with self._lock:
            self._process_input,self._process_eof,self._process_resize=send,eof,resize

    def send_input(self,text):
        with self._lock:
            return bool(self._process_input and self._process_input(text))

    def close_input(self):
        with self._lock:
            return bool(self._process_eof and self._process_eof())

    def resize_process(self,rows,columns):
        with self._lock:
            return bool(self._process_resize and self._process_resize(rows,columns))
