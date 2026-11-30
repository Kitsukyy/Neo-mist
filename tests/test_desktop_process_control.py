"""The Qt host cancels only the requested turn and cleans up every worker."""
import json
import unittest
from unittest.mock import patch

from mist.desktop import Engine


class Signal:
    def __init__(self):
        self.callback = None

    def connect(self, _callback):
        self.callback = _callback

    def emit(self, *args):
        if self.callback:
            self.callback(*args)


class Process:
    def __init__(self, _parent):
        self.finished = Signal()
        self.errorOccurred = Signal()
        self.killed = False
        self.waited = False
        self.args = []

    def start(self, _program, args):
        self.args = args

    def write(self, _payload):
        pass

    def closeWriteChannel(self):
        pass

    def kill(self):
        self.killed = True

    def waitForFinished(self, _timeout):
        self.waited = True

    def readAllStandardOutput(self):
        return b"{}"

    def readAllStandardError(self):
        return b""

    def deleteLater(self):
        pass

    def complete(self):
        self.finished.emit()


class DesktopProcessControlTests(unittest.TestCase):
    def test_cancel_terminates_requested_turn_then_starts_next_queued_turn(self):
        engine = Engine(None, "/tmp/state")
        with patch("mist.desktop.QProcess", Process):
            engine.submit("turn-a", json.dumps({"conversation_id":"a", "model":"local"}))
            engine.submit("turn-b", json.dumps({"conversation_id":"b", "model":"local"}))
            first = engine.jobs["turn-a"]
            self.assertIsNone(engine.jobs["turn-b"])
            engine.cancel("turn-a")
            first.complete()
            second = engine.jobs["turn-b"]
        self.assertTrue(first.killed)
        self.assertFalse(second.killed)
        self.assertEqual(engine.active, "turn-b")

    def test_window_close_kills_and_waits_for_each_active_turn(self):
        engine = Engine(None, "/tmp/state")
        with patch("mist.desktop.QProcess", Process):
            engine.submit("turn-a", json.dumps({"conversation_id":"a", "model":"local"}))
            engine.submit("turn-b", json.dumps({"conversation_id":"b", "model":"local"}))
            active = [engine.jobs["turn-a"]]
            engine.close()
        self.assertTrue(all(process.killed and process.waited for process in active))
        self.assertEqual(engine.queue, [])
        self.assertEqual(engine.jobs, {})


if __name__ == "__main__":
    unittest.main()
