"""Malformed text must fail before persistence or any provider boundary."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mist.bootstrap import create_application
from mist.errors import ErrorCode, MistError


class InvalidTextTests(unittest.TestCase):
    def test_malformed_text_is_rejected_without_capture_history_or_gateway_changes(self):
        for memory_enabled in (False,True):
            with self.subTest(memory=memory_enabled),tempfile.TemporaryDirectory() as folder:
                root=Path(folder)
                app=create_application(audit_path=root/'audit',memory_dir=root/'memory' if memory_enabled else None)
                try:
                    app.handle('Meu nome é Aurora' if memory_enabled else 'Conversa inicial')
                    history=app.history
                    saved=app.memory.list_items() if memory_enabled else ()
                    for text in ('texto'+char+'incompleto' for char in ('\x00','\ud800','\udfff')):
                        self._assert_invalid(app, text, history, saved, memory_enabled)
                    for text in ('Meu objetivo é aprender'+char+'Python' for char in ('\x00','\ud800','\udfff')):
                        self._assert_invalid(app, text, history, saved, memory_enabled)
                    # UTF-8 characters outside the BMP remain valid; reject only malformed text.
                    app.handle('Comentário válido: ação 🐍')
                    self.assertEqual(app.history[-2].content,'Comentário válido: ação 🐍')
                finally:app.close()

    def _assert_invalid(self, app, text, history, saved, memory_enabled):
        with self.subTest(text=ascii(text)):
            with patch.object(app.gateway,'generate',wraps=app.gateway.generate) as generate:
                with self.assertRaises(MistError) as caught:app.handle(text)
                generate.assert_not_called()
            self.assertIs(caught.exception.code,ErrorCode.INVALID_INPUT)
            self.assertEqual(app.history,history)
            self.assertEqual(app.last_memory_changes,())
            if memory_enabled:self.assertEqual(app.memory.list_items(),saved)
