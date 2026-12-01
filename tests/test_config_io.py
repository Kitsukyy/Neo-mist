"""Configuration loading must reject blocking inputs and bound its reads."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest

from mist.config import load_config
from mist.errors import ErrorCode, MistError


class ConfigurationFileTests(unittest.TestCase):
    def test_new_profiles_default_to_progress_based_agent_runs_without_enabling_tools(self):
        from mist.schemas import Settings

        settings, _, _ = load_config()
        self.assertTrue(settings.agent_continuous)
        self.assertTrue(Settings.model_fields['agent_continuous'].default)
        self.assertTrue(settings.workspace_session_access)
        self.assertTrue(Settings.model_fields['workspace_session_access'].default)
        self.assertFalse(settings.tools_enabled)
        self.assertEqual(settings.autonomy_level, 0)

        # Explicit opt-outs remain available; no permission is restored by
        # enabling progress-based runs without an explicit workspace root.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.populate(root)
            path = root / 'settings.json'
            bounded = settings.model_copy(update={'agent_continuous': False,
                                                  'workspace_session_access': False})
            path.write_text(bounded.model_dump_json())
            loaded = load_config(root)[0]
            self.assertFalse(loaded.agent_continuous)
            self.assertFalse(loaded.workspace_session_access)
            self.assertEqual(loaded.autonomy_level, 0)
            self.assertFalse(loaded.tools_enabled)

    def test_default_session_grants_allow_only_workspace_read_write_and_isolated_execution(self):
        import json
        from uuid import uuid4
        from mist.authorization import PolicyGate, workspace_binding_sha256, workspace_session_grants
        from mist.tool_contracts import ToolPermission
        from mist.tools import AutonomyManager, ToolSystem

        class Audit:
            def record(self, event):
                pass

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'workspace'
            root.mkdir()
            tools = ToolSystem(root, AutonomyManager(lambda *args: False), audit=Audit())
            try:
                grants = workspace_session_grants(tools.files, tools.registry)
                binding = workspace_binding_sha256(tools.files)

                def decision(name, capability, effects, *, workspace=binding, execution_mode=None,
                             browser_mode=None):
                    permission = ToolPermission(call_id=uuid4(), name=name, capability=capability,
                        effects=effects, arguments_json=json.dumps({}), workspace_sha256=workspace,
                        execution_mode=execution_mode, browser_mode=browser_mode)
                    return PolicyGate.evaluate(permission, level=1, grants=grants)

                for name, capability, effects, mode in (
                    ('read_file', 'read', 'none', None),
                    ('create_file', 'write', 'workspace', None),
                    ('run_command', 'execute', 'external', 'isolated'),
                ):
                    with self.subTest(name=name):
                        self.assertEqual(decision(name, capability, effects, execution_mode=mode).decision, 'allow')

                for name, capability, effects, mode, browser in (
                    ('run_host_command', 'execute', 'external', 'host', None),
                    ('delete_path', 'write', 'workspace', None, None),
                    ('share_context', 'share', 'none', None, None),
                    ('browser_visit', 'network', 'external', None, 'assisted'),
                ):
                    with self.subTest(name=name):
                        self.assertEqual(decision(name, capability, effects, execution_mode=mode,
                                                  browser_mode=browser).decision, 'ask')

                foreign = 'f' * 64 if binding != 'f' * 64 else 'e' * 64
                self.assertEqual(decision('run_command', 'execute', 'external', workspace=foreign,
                                          execution_mode='isolated').decision, 'ask')
            finally:
                tools.close()

    def test_llamacpp_port_is_configurable_without_starting_a_local_runtime(self):
        from mist.bootstrap import create_application
        from mist.schemas import ModelConfig

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings, constitution, personality = self.populate(root)
            model = ModelConfig(id='local', provider='llamacpp', model_id='mist-te-lfm',
                                external=False, destination='llamacpp-local')
            configured = settings.model_copy(update={'models': (model,), 'fast_model': 'local',
                                                       'primary_model': 'local',
                                                       'local_llamacpp_port': 18081})
            (root / 'settings.json').write_text(configured.model_dump_json())
            app = create_application(root, audit_path=root / 'audit.jsonl')
            try:
                self.assertEqual(app.gateway.providers['llamacpp'].port, 18081)
            finally:
                app.close()

            for invalid_port in (1023, 65536):
                with self.subTest(port=invalid_port):
                    invalid = configured.model_copy(update={'local_llamacpp_port': invalid_port})
                    (root / 'settings.json').write_text(invalid.model_dump_json())
                    with self.assertRaises(MistError) as caught:
                        load_config(root)
                    self.assertEqual(caught.exception.code, ErrorCode.CONFIGURATION)

    def test_private_profile_env_supplies_nvidia_key_and_environment_takes_precedence(self):
        from unittest.mock import patch
        from mist.bootstrap import create_application
        from mist.nvidia import NvidiaProvider
        key='nvapi-'+'synthetic-profile-key-0123456789'
        environment_key='nvapi-'+'synthetic-environment-key-0123456789'
        with tempfile.TemporaryDirectory() as directory:
            home=Path(directory);profile=home/'.config'/'neo-mist';profile.mkdir(parents=True)
            credential=profile/'.env';credential.write_text('# NVIDIA profile\nexport NVIDIA_API_KEY="'+key+'"\n')
            credential.chmod(0o600)
            with patch.object(Path,'home',return_value=home):
                app=create_application(Path(__file__).parents[1]/'examples'/'nvidia',allow_external=True)
                try:self.assertEqual(app.gateway.providers['nvidia']._api_key,key)
                finally:app.close()
                with patch.dict(os.environ,{'NVIDIA_API_KEY':environment_key}):
                    app=create_application(Path(__file__).parents[1]/'examples'/'nvidia',allow_external=True)
                    try:self.assertEqual(app.gateway.providers['nvidia']._api_key,environment_key)
                    finally:app.close()

    def test_env_credential_rejects_unsafe_permissions_duplicates_and_shell_expansion(self):
        from mist.config import load_nvidia_api_key
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=root/'.env'
            path.write_text('NVIDIA_API_KEY=nvapi-'+'synthetic-private-key-0123456789'+'\n');path.chmod(0o644)
            with self.assertRaises(MistError):load_nvidia_api_key(root)
            path.chmod(0o600)
            for value in ('NVIDIA_API_KEY=nvapi-a\nNVIDIA_API_KEY=nvapi-b\n',
                          'NVIDIA_API_KEY=$(cat /tmp/secret)\n'):
                path.write_text(value)
                with self.assertRaises(MistError):load_nvidia_api_key(root)

    def test_large_context_requires_explicit_bounded_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);self.populate(root)
            settings=load_config(root)[0]
            self.assertEqual(settings.max_context_chars,64000)
            self.assertEqual(settings.max_input_chars,32000)
            self.assertEqual(settings.max_output_tokens,8192)
            path=root/'settings.json'
            path.write_text(settings.model_copy(update={'max_context_chars':96000}).model_dump_json())
            self.assertEqual(load_config(root)[0].max_context_chars,96000)
            path.write_text(settings.model_copy(update={'max_context_chars':128001}).model_dump_json())
            with self.assertRaises(MistError) as caught:load_config(root)
            self.assertEqual(caught.exception.code,ErrorCode.CONFIGURATION)

    def populate(self, root):
        documents = load_config()
        for name, document in zip(('settings.json', 'constitution.json', 'personality.json'), documents):
            (root / name).write_text(document.model_dump_json())
        return documents

    def test_fifo_settings_returns_safe_configuration_error_without_waiting(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            os.mkfifo(root / 'settings.json')
            script = '''
from pathlib import Path
import sys
from mist.config import load_config
from mist.errors import ErrorCode, MistError
try:
    load_config(Path(sys.argv[1]))
except MistError as exc:
    assert exc.code is ErrorCode.CONFIGURATION
else:
    raise AssertionError('special configuration accepted')
'''
            result = subprocess.run([sys.executable, '-c', script, str(root)], capture_output=True,
                                    text=True, timeout=3)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_valid_document_over_read_budget_is_rejected_without_exposing_content(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.populate(root)
            path = root / 'settings.json'
            content = path.read_bytes()
            path.write_bytes(content + b' ' * (65537 - len(content)))
            with self.assertRaises(MistError) as caught:
                load_config(root)
            self.assertEqual(caught.exception.code, ErrorCode.CONFIGURATION)
            self.assertNotIn(content.decode(), str(caught.exception))

    def test_normal_configurations_and_explicit_file_symlinks_keep_working(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            expected = self.populate(root)
            (root / 'settings.json').rename(root / 'selected.json')
            (root / 'settings.json').symlink_to(root / 'selected.json')
            self.assertEqual(load_config(root), expected)

    def test_duplicate_fields_are_rejected_at_root_nested_and_escaped_names(self):
        changes = (
            ('settings.json', '"default_mode":"AUTO"', '"default_mode":"PRIMARY","default_mode":"AUTO"'),
            ('constitution.json', '"enforce_privacy":true', '"enforce_privacy":false,"enforce_privacy":true'),
            ('personality.json', '"name":"Mist"', '"name":"synthetic-private","name":"Mist"'),
            ('personality.json', '"name":"Mist"', '"name":"synthetic-private","\\u006eame":"Mist"'),
            ('settings.json', '"external":false', '"external":true,"external":false'),
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, old, new in changes:
                with self.subTest(document=name, replacement=new):
                    self.populate(root)
                    path = root/name
                    original = path.read_text()
                    self.assertIn(old, original)
                    path.write_text(original.replace(old, new, 1))
                    with self.assertRaises(MistError) as caught:
                        load_config(root)
                    self.assertEqual(caught.exception.code, ErrorCode.CONFIGURATION)
                    self.assertNotIn('synthetic-private', str(caught.exception))

    def test_deep_json_is_a_safe_error_without_raw_input(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.populate(root)
            (root/'personality.json').write_text('{"name":'+ '['*1500+'"synthetic-private"'+']'*1500+'}')
            with self.assertRaises(MistError) as caught:
                load_config(root)
            self.assertEqual(caught.exception.code, ErrorCode.CONFIGURATION)
            self.assertNotIn('synthetic-private', str(caught.exception))

    def test_credential_in_model_metadata_is_rejected_before_opening_state(self):
        from unittest.mock import patch
        from mist.bootstrap import create_application
        import json
        secret = 'nvapi-'+'synthetic-config-not-real-0123456789'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.populate(root)
            path = root/'settings.json'
            settings = json.loads(path.read_text())
            settings['models'][0]['model_id'] = secret
            path.write_text(json.dumps(settings))
            with patch('mist.bootstrap.MemoryStore', side_effect=AssertionError('state must not open')):
                with self.assertRaises(MistError) as caught:
                    create_application(root, root/'audit', memory_dir=root/'state')
            self.assertEqual(caught.exception.code, ErrorCode.CONFIGURATION)
            self.assertNotIn(secret, str(caught.exception))
            self.assertFalse((root/'state').exists())
            self.assertFalse((root/'audit').exists())
