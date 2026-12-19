"""Coordinator, CLI, migration and discovery regression tests (offline)."""

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from test_kit import kit
from test_decision import decision

ROOT = Path(__file__).resolve().parents[1]


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.state = self.home / '.config/orca-orchestration-kit'
        self.ident = {'path': 'fake', 'mtime_ns': 1, 'size': 2}
        for target, value in [
            ('tool_identity', self.ident),
            ('probe', {'available': True, 'help_ok': True}),
            ('orca_read', {'result': {'runtime': {'reachable': True}}}),
        ]:
            mock = patch.object(kit, target, return_value=value)
            mock.start()
            self.addCleanup(mock.stop)
        self.now = lambda: datetime.now(timezone.utc).isoformat()

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with (
            patch.object(sys, 'argv', ['kit.py', *args, '--home', str(self.home)]),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = kit.main()
        return code, out.getvalue(), err.getvalue()

    def test_setup_history_isolated_even_for_same_agent(self):
        key = kit.setup(self.home, {}, self.state, 'codex')['observation_id']
        started = self.now()
        time.sleep(0.01)
        kit.setup(self.home, {}, self.state, 'agy')
        later = kit.setup(self.home, {}, self.state, 'codex')['observation_id']
        payload = {
            'result': {
                'dispatch': {
                    'id': 'd',
                    'hostScope': {'kind': 'local'},
                    'status': 'completed',
                    'completedAt': self.now(),
                },
                'worker': {
                    'dispatchId': 'd',
                    'state': 'succeeded',
                    'createdAt': started,
                    'startOptions': {
                        'launch': {
                            'effective': {'agent': 'codex', 'model': 'gpt-6.1-sol', 'effort': 'medium'}
                        }
                    },
                },
            }
        }
        with patch.object(kit, 'orca_read', return_value=payload):
            with self.assertRaises(ValueError):
                kit.verify_profile({}, self.state, 'standard', 'd', observation_id=later)
            self.assertEqual(
                kit.verify_profile({}, self.state, 'standard', 'd', observation_id=key)['status'],
                'verified',
            )
            self.assertFalse(kit.verify_profile({}, self.state, 'standard', 'd')['changed'])

    def test_immediate_bootstrap_has_an_earlier_observation_even_with_second_precision(self):
        skill = self.home / '.codex/skills/orca-team/SKILL.md'
        skill.parent.mkdir(parents=True)
        skill.write_text("fixture", encoding="utf-8")
        checks = {"orca_connected": True, "coordinator_terminal": "bound"}
        with patch.object(kit, "runtime_check", return_value=checks):
            result = kit.setup(self.home, {}, self.state, "codex", profile="standard")
        started = datetime.now(timezone.utc).replace(microsecond=0)
        self.assertIn("bootstrap_args", result["profile_details"]["standard"])
        key = result["observation_id"]
        self.assertEqual(kit.matching_observation(self.state, "codex", self.ident, started, key), key)
        earlier = datetime.fromtimestamp(started.timestamp() - 2, timezone.utc)
        self.assertIsNone(kit.matching_observation(self.state, "codex", self.ident, earlier, key))

    def test_failed_account_lookup_is_shared(self):
        with (
            patch.object(kit, 'orca_read', side_effect=ValueError('unavailable')) as reader,
            patch.object(kit.usage, 'codex_read', side_effect=ValueError('no account')),
        ):
            code, out, _ = self.run_cli('usage', 'refresh', '--json')
        self.assertEqual(code, 0)
        self.assertEqual(reader.call_count, 1)
        self.assertTrue(all(a['status'] == 'unknown' for a in json.loads(out)['agents']))

    def test_protected_is_not_unverified(self):
        p = kit.routing_defaults()['profiles']['standard']
        kit.write_json(
            self.state / 'model-evidence.json',
            {
                kit.profile_key(p): {
                    'identity': self.ident,
                    'verified_at': self.now(),
                    'dispatch_id': 'fake',
                }
            },
        )
        kit.usage.observe(self.state, 'codex', 'test', 'codex', 3, 300, time.time() + 300)
        row = kit.setup(self.home, {}, self.state, 'codex')['profile_details']['standard']
        self.assertEqual(row['verification'], 'verified')
        self.assertEqual(row['status'], 'protected')
        self.assertNotIn('bootstrap_args', row)

    def test_claude_setup_and_privacy(self):
        with patch.object(
            kit, 'orca_claude_args', return_value=['--dangerously-skip-permissions PRIVATE_MARKER']
        ):
            detail = kit.setup(self.home, {}, self.state, 'claude')
            self.assertEqual(detail['claude_worker']['status'], 'needs_claude_setup')
            self.assertFalse(any('bootstrap_args' in row for row in detail['profile_details'].values()))
            report = kit.doctor(self.home, {}, self.state)
            self.assertNotIn('PRIVATE_MARKER', json.dumps(report))
            self.assertNotIn(
                'PRIVATE_MARKER', (self.state / 'capabilities.json').read_text(encoding='utf-8')
            )

    @unittest.skipIf(os.name == 'nt', 'POSIX permissions')
    def test_private_claude_files(self):
        path = self.home / '.claude/settings.json'
        path.parent.mkdir()
        path.write_text('{"test":1}')
        path.chmod(0o600)
        old = os.umask(0o022)
        try:
            result = kit.claude_setup(self.home, env={})
        finally:
            os.umask(old)
        for p in [path, Path(result['backup'])]:
            self.assertEqual(p.stat().st_mode & 0o777, 0o600)

    def test_recover_without_routing_and_bad_prior(self):
        for obj in [[], {}, ['x'], None, False, 42]:
            prior = self.home / 'prior.json'
            prior.write_text(json.dumps(obj))
            code, out, err = self.run_cli(
                'route', '--task-type', 'design', '--prior', str(prior), '--settled', '--failure', 'quality'
            )
            self.assertTrue(code or json.loads(out)['status'] == 'blocked')
            self.assertNotIn('Traceback', err)
        kit.write_json(self.state / 'config.json', {'routes': {'simple': ['light']}})
        self.assertEqual(self.run_cli('route', '--task-type', 'simple')[0], 1)
        self.assertEqual(self.run_cli('uninstall')[0], 0)

    def test_installer_dry_run_isolation_and_single_agent(self):
        home = self.home / 'test-home'
        external = self.home / 'outside'
        env = {
            **os.environ,
            **{
                k: str(external)
                for k in (
                    'GROK_HOME',
                    'CODEX_HOME',
                    'OPENCODE_CONFIG_DIR',
                    'PI_CODING_AGENT_DIR',
                    'CLAUDE_CONFIG_DIR',
                    'XDG_CONFIG_HOME',
                    'APPDATA',
                )
            },
        }

        def run(*flags):
            proc = subprocess.run(
                [sys.executable, '-B', str(ROOT / 'kit.py'), *flags, '--home', str(home)],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)

        run('install', '--dry-run')
        self.assertFalse(home.exists())
        run('install')
        self.assertEqual(len(list(home.rglob('orca-team/SKILL.md'))), 7)
        run('uninstall', '--agent', 'omp')
        self.assertFalse((home / '.agents/skills/orca-team/SKILL.md').exists())
        run('update')
        self.assertEqual(len(list(home.rglob('orca-team/SKILL.md'))), 6)
        run('claude-setup')
        self.assertTrue((home / '.claude/settings.json').is_file())
        self.assertFalse(external.exists())

    def test_decision_does_not_resend_a_refusal_or_input_error(self):
        payload = {'state': 'demo', 'questions': {'q': {'type': 'noul', 'instructions': 'fixture'}}}
        providers = {'selected_provider': 'openai', 'providers': {'jev': {'configured': True}}}
        for reason in ['refused', 'invalid_input', 'invalid_model', 'access_denied']:
            with (
                patch.object(decision, 'status', return_value=providers),
                patch.object(
                    decision, 'openai_evaluate', side_effect=decision.DecisionError(reason + ': test')
                ),
                patch.object(decision.jev, 'evaluate') as other,
            ):
                result = decision.evaluate(payload, 'auto-openai')
                other.assert_not_called()
                self.assertEqual(result['status'], 'coordinator_required')
