import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import usage


REPO_ROOT = Path(__file__).resolve().parents[1]


class UsageV1Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='orca-usage-v1-')
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name) / 'state'

    # --- Q1: AGY partial window errors vs account failures ---

    def test_q1_agy_single_null_reset_preserves_other_group_and_blocks_incomplete_spare(self):
        now = time.time()
        buckets = [
            {
                'group': 'Gemini Models',
                'windowMinutes': 10080,
                'usedPercent': 97,
                'resetsAt': 1000 * (now + 700),
            },
            {
                'group': 'Gemini Models',
                'windowMinutes': 300,
                'usedPercent': 2,
                'resetsAt': 1000 * (now + 700),
            },
            {
                'group': 'Claude and GPT models',
                'windowMinutes': 10080,
                'usedPercent': 8,
                'resetsAt': 1000 * (now + 700),
            },
            {'group': 'Claude and GPT models', 'windowMinutes': 300, 'usedPercent': 0, 'resetsAt': None},
        ]
        payload = {
            'ok': True,
            'result': {
                'rateLimits': {
                    'antigravity': {
                        'status': 'ok',
                        'error': None,
                        'updatedAt': now * 1000,
                        'buckets': buckets,
                    },
                },
            },
        }
        refreshed = usage.refresh(self.state, {}, 'agy', lambda: payload)
        self.assertEqual(refreshed['status'], 'partial')
        self.assertEqual(refreshed['reason_code'], 'partial_window_errors')
        self.assertFalse(refreshed['complete'])
        self.assertEqual(len(refreshed['windows']), 3)
        self.assertEqual(len(refreshed['issues']), 1)
        issue = refreshed['issues'][0]
        self.assertEqual(issue['group'], 'Claude and GPT models')
        self.assertEqual(issue['window_minutes'], 300)
        self.assertEqual(issue['field'], 'resetsAt')
        self.assertEqual(issue['code'], 'missing_reset')
        self.assertTrue(issue['reason'])

        # Confirmed protection on unrelated group is preserved and complete.
        gemini = {'agent': 'agy', 'quota_groups': ['Gemini Models']}
        gq = usage.status(self.state, gemini, {})
        self.assertEqual(gq['state'], 'protected')
        self.assertEqual(gq['remaining_percent'], 3)
        self.assertTrue(gq['complete'])
        self.assertEqual(gq['issues'], [])

        # Group with missing resetsAt cannot be treated as normal spare capacity.
        cg = {'agent': 'agy', 'quota_groups': ['Claude and GPT models']}
        cgq = usage.status(self.state, cg, {})
        self.assertEqual(cgq['state'], 'unknown')
        self.assertFalse(cgq['complete'])
        self.assertEqual(cgq['reason_code'], 'incomplete_windows')
        self.assertEqual(len(cgq['issues']), 1)
        self.assertEqual(cgq['issues'][0]['field'], 'resetsAt')

        # Ensure select() does NOT treat the incomplete group as spare capacity.
        base = {
            'agent': 'agy',
            'model': 'gemini-4-neon',
            'effort': 'high',
            'effort_mode': 'flag',
            'profile': 'gemini',
            'quota_groups': ['Gemini Models'],
            'status': 'ready',
            'explicit': False,
            'upgrades': 0,
            'reason': 'design/normal',
            'launch_args': ['--agent', 'antigravity', '--model', 'gemini-4-neon', '--effort', 'high'],
        }
        alt = {
            **base,
            'profile': 'agy-claude',
            'quota_groups': ['Claude and GPT models'],
            'model': 'claude-sonnet-5-5',
        }
        selected = usage.select(
            base,
            {'usage': {'alternatives': {'design': ['agy-claude']}}},
            self.state,
            'design',
            lambda _: alt,
        )
        self.assertEqual(selected['status'], 'blocked')
        self.assertEqual(selected['blocked_reason'], 'quota_protected')

    def test_q1_same_group_preserves_confirmed_restriction_despite_null_reset(self):
        now = time.time()
        for used, expected_state in [(97, 'protected'), (85, 'conserve')]:
            with self.subTest(used=used):
                buckets = [
                    {
                        'group': 'Claude and GPT models',
                        'windowMinutes': 10080,
                        'usedPercent': used,
                        'resetsAt': 1000 * (now + 700),
                    },
                    {
                        'group': 'Claude and GPT models',
                        'windowMinutes': 300,
                        'usedPercent': 0,
                        'resetsAt': None,
                    },
                ]
                payload = {
                    'ok': True,
                    'result': {
                        'rateLimits': {
                            'antigravity': {
                                'status': 'ok',
                                'error': None,
                                'updatedAt': now * 1000,
                                'buckets': buckets,
                            },
                        }
                    },
                }
                usage.refresh(self.state, {}, 'agy', lambda: payload)
                q = usage.status(
                    self.state, {'agent': 'agy', 'quota_groups': ['Claude and GPT models']}, {}
                )
                self.assertEqual(q['state'], expected_state)
                self.assertEqual(q['remaining_percent'], 100 - used)
                self.assertFalse(q['complete'])
                self.assertEqual(len(q['issues']), 1)

    def test_q1_unattributed_bucket_blocks_normal_but_preserves_protected(self):
        now = time.time()
        buckets = [
            {
                'group': 'Gemini Models',
                'windowMinutes': 10080,
                'usedPercent': 97,
                'resetsAt': 1000 * (now + 700),
            },
            {
                'group': 'Healthy Pool',
                'windowMinutes': 300,
                'usedPercent': 10,
                'resetsAt': 1000 * (now + 700),
            },
            {'group': '', 'windowMinutes': 300, 'usedPercent': 50, 'resetsAt': 1000 * (now + 700)},
        ]
        payload = {
            'ok': True,
            'result': {
                'rateLimits': {
                    'antigravity': {
                        'status': 'ok',
                        'error': None,
                        'updatedAt': now * 1000,
                        'buckets': buckets,
                    },
                }
            },
        }
        refreshed = usage.refresh(self.state, {}, 'agy', lambda: payload)
        self.assertEqual(refreshed['status'], 'partial')
        self.assertEqual(refreshed['issues'][0]['group'], None)
        self.assertEqual(refreshed['issues'][0]['field'], 'group')

        # Healthy pool cannot claim normal while an unattributed bucket exists.
        hq = usage.status(self.state, {'agent': 'agy', 'quota_groups': ['Healthy Pool']}, {})
        self.assertEqual(hq['state'], 'unknown')
        self.assertFalse(hq['complete'])

        # Confirmed protected group is still preserved.
        gq = usage.status(self.state, {'agent': 'agy', 'quota_groups': ['Gemini Models']}, {})
        self.assertEqual(gq['state'], 'protected')
        self.assertFalse(gq['complete'])

    def test_q1_missing_group_cannot_claim_spare_but_preserves_confirmed_limit(self):
        now = time.time()
        buckets = [
            {
                'group': 'Gemini Models',
                'windowMinutes': 300,
                'usedPercent': 10,
                'resetsAt': 1000 * (now + 700),
            },
        ]
        payload = {
            'ok': True,
            'result': {
                'rateLimits': {
                    'antigravity': {
                        'status': 'ok',
                        'error': None,
                        'updatedAt': now * 1000,
                        'buckets': buckets,
                    },
                }
            },
        }
        usage.refresh(self.state, {}, 'agy', lambda: payload)
        review_profile = {'agent': 'agy', 'quota_groups': ['Gemini Models', 'Gemini 4 Argon']}
        q = usage.status(self.state, review_profile, {})
        self.assertEqual(q['state'], 'unknown')
        self.assertFalse(q['complete'])
        self.assertEqual(q['missing_groups'], ['Gemini 4 Argon'])

        # Now make Gemini Models protected while Gemini 4 Argon is still missing.
        buckets[0]['usedPercent'] = 96
        usage.refresh(self.state, {}, 'agy', lambda: payload)
        q2 = usage.status(self.state, review_profile, {})
        self.assertEqual(q2['state'], 'protected')
        self.assertFalse(q2['complete'])
        self.assertEqual(q2['missing_groups'], ['Gemini 4 Argon'])

    def test_q1_account_failure_clears_active_and_distinguishes_auth_vs_window_missing(self):
        now = time.time()
        good = {
            'ok': True,
            'result': {
                'rateLimits': {
                    'antigravity': {
                        'status': 'ok',
                        'error': None,
                        'updatedAt': now * 1000,
                        'buckets': [
                            {
                                'group': 'Gemini Models',
                                'windowMinutes': 10080,
                                'usedPercent': 97,
                                'resetsAt': 1000 * (now + 700),
                            },
                        ],
                    },
                }
            },
        }
        usage.refresh(self.state, {}, 'agy', lambda: good)
        self.assertEqual(
            usage.status(self.state, {'agent': 'agy', 'quota_groups': ['Gemini Models']}, {})['state'],
            'protected',
        )

        auth_fail = {
            'ok': True,
            'result': {
                'rateLimits': {
                    'antigravity': {
                        'status': 'unauthenticated',
                        'error': 'login required for user@example.com',
                        'updatedAt': now * 1000,
                        'buckets': [],
                    },
                }
            },
        }
        res = usage.refresh(self.state, {}, 'agy', lambda: auth_fail)
        self.assertEqual(res['status'], 'unknown')
        self.assertEqual(res['reason_code'], 'auth_required')
        self.assertNotIn('user@example.com', json.dumps(res))
        self.assertNotIn('user@example.com', json.dumps(usage.load(self.state)))
        self.assertNotIn('agy', usage.load(self.state)['active'])

        q = usage.status(self.state, {'agent': 'agy', 'quota_groups': ['Gemini Models']}, {})
        self.assertEqual(q['state'], 'unknown')
        self.assertEqual(q['reason_code'], 'auth_required')
        self.assertIsNone(q['account'])

    def test_q1_claude_grok_codex_window_errors_and_account_separation(self):
        now = time.time()
        ms = lambda t: t * 1000

        # Claude: valid weekly (protected) + null resetsAt on session; separate fableWeekly error
        claude_payload = {
            'ok': True,
            'result': {
                'claude': {'activeAccountId': 'acct-1'},
                'rateLimits': {
                    'claudeTarget': {'runtime': 'host'},
                    'claude': {
                        'status': 'ok',
                        'error': None,
                        'updatedAt': ms(now - 10),
                        'session': {'usedPercent': 10, 'windowMinutes': 300, 'resetsAt': None},
                        'weekly': {'usedPercent': 96, 'windowMinutes': 10080, 'resetsAt': ms(now + 3600)},
                        'fableWeekly': {'usedPercent': 5, 'windowMinutes': 10080, 'resetsAt': None},
                    },
                },
            },
        }
        cres = usage.refresh(self.state, {}, 'claude', lambda: claude_payload)
        self.assertEqual(cres['status'], 'partial')
        self.assertEqual(len(cres['windows']), 1)
        self.assertEqual(len(cres['issues']), 2)
        self.assertEqual({i['window'] for i in cres['issues']}, {'session', 'fableWeekly'})

        cq = usage.status(self.state, {'agent': 'claude', 'quota_groups': ['claude']}, {})
        self.assertEqual(cq['state'], 'protected')
        self.assertFalse(cq['complete'])
        self.assertEqual(cq['account'], 'orca:' + usage._safe_account_suffix('acct-1') + ':host')

        # Account switch to acct-2 with clean windows clears acct-1 issues from active view.
        claude_payload2 = {
            'ok': True,
            'result': {
                'claude': {'activeAccountId': 'acct-2'},
                'rateLimits': {
                    'claudeTarget': {'runtime': 'host'},
                    'claude': {
                        'status': 'ok',
                        'error': None,
                        'updatedAt': ms(now - 5),
                        'session': {'usedPercent': 10, 'windowMinutes': 300, 'resetsAt': ms(now + 3600)},
                        'weekly': {'usedPercent': 20, 'windowMinutes': 10080, 'resetsAt': ms(now + 86400)},
                        'fableWeekly': None,
                    },
                },
            },
        }
        cres2 = usage.refresh(self.state, {}, 'claude', lambda: claude_payload2)
        self.assertEqual(cres2['status'], 'updated')
        cq2 = usage.status(self.state, {'agent': 'claude', 'quota_groups': ['claude']}, {})
        self.assertEqual(cq2['state'], 'normal')
        self.assertTrue(cq2['complete'])
        self.assertEqual(cq2['account'], 'orca:' + usage._safe_account_suffix('acct-2') + ':host')

        # Grok: healthy weekly + malformed session -> not normal (unknown), never leaks email
        grok_payload = {
            'ok': True,
            'result': {
                'rateLimits': {
                    'grok': {
                        'status': 'ok',
                        'error': None,
                        'updatedAt': ms(now - 10),
                        'session': {'usedPercent': 10, 'windowMinutes': 300, 'resetsAt': None},
                        'weekly': {'usedPercent': 25, 'windowMinutes': 10080, 'resetsAt': ms(now + 86400)},
                        'usageMetadata': {'authProvenance': 'secret@example.com'},
                    },
                }
            },
        }
        gres = usage.refresh(self.state, {}, 'grok', lambda: grok_payload)
        self.assertEqual(gres['status'], 'partial')
        self.assertEqual(gres['issues'][0]['window'], 'session')
        self.assertNotIn('secret@example.com', json.dumps(usage.load(self.state)))
        gq = usage.status(self.state, {'agent': 'grok', 'quota_groups': ['grok']}, {})
        self.assertEqual(gq['state'], 'unknown')
        self.assertFalse(gq['complete'])

        # Grok: protected weekly + malformed session -> protected preserved
        grok_payload['result']['rateLimits']['grok']['weekly']['usedPercent'] = 96
        usage.refresh(self.state, {}, 'grok', lambda: grok_payload)
        gq2 = usage.status(self.state, {'agent': 'grok', 'quota_groups': ['grok']}, {})
        self.assertEqual(gq2['state'], 'protected')
        self.assertFalse(gq2['complete'])

        # Codex: protected primary + null secondary reset -> protected preserved; healthy primary + bad secondary -> unknown
        codex_resp = {
            'rateLimitsByLimitId': {
                'codex': {
                    'primary': {'usedPercent': 96, 'windowDurationMins': 300, 'resetsAt': now + 3600},
                    'secondary': {'usedPercent': 10, 'windowDurationMins': 10080, 'resetsAt': None},
                }
            }
        }
        with patch.object(usage, 'codex_read', return_value=('hash-codex-a', codex_resp)):
            xres = usage.refresh(self.state, {}, 'codex')
        self.assertEqual(xres['status'], 'partial')
        self.assertEqual(xres['issues'][0]['window'], 'secondary')
        self.assertEqual(xres['issues'][0]['field'], 'resetsAt')
        xq = usage.status(self.state, {'agent': 'codex'}, {})
        self.assertEqual(xq['state'], 'protected')
        self.assertFalse(xq['complete'])

        codex_resp['rateLimitsByLimitId']['codex']['primary']['usedPercent'] = 10
        with patch.object(usage, 'codex_read', return_value=('hash-codex-a', codex_resp)):
            usage.refresh(self.state, {}, 'codex')
        xq2 = usage.status(self.state, {'agent': 'codex'}, {})
        self.assertEqual(xq2['state'], 'unknown')
        self.assertFalse(xq2['complete'])

        # Account isolation: manual observe under another account is unaffected by hash-codex-a's issue
        usage.observe(self.state, 'codex', 'manual-codex-b', 'codex', 85, 300, now + 3600)
        xq3 = usage.status(self.state, {'agent': 'codex'}, {})
        self.assertEqual(xq3['state'], 'normal')
        self.assertEqual(xq3['account'], 'manual-codex-b')
        self.assertEqual(xq3['issues'], [])

    def test_q1_boolean_and_nonpositive_fields_rejected_as_window_issues(self):
        now = time.time()
        buckets = [
            {'group': 'PoolA', 'windowMinutes': 300, 'usedPercent': True, 'resetsAt': 1000 * (now + 700)},
            {'group': 'PoolB', 'windowMinutes': 300, 'usedPercent': 10, 'resetsAt': 0},
            {'group': 'PoolC', 'windowMinutes': -5, 'usedPercent': 10, 'resetsAt': 1000 * (now + 700)},
            {'group': 'PoolD', 'windowMinutes': 300, 'usedPercent': 10, 'resetsAt': 1000 * (now + 700)},
        ]
        payload = {
            'ok': True,
            'result': {
                'rateLimits': {
                    'antigravity': {
                        'status': 'ok',
                        'error': None,
                        'updatedAt': now * 1000,
                        'buckets': buckets,
                    },
                }
            },
        }
        res = usage.refresh(self.state, {}, 'agy', lambda: payload)
        self.assertEqual(res['status'], 'partial')
        self.assertEqual([w['group'] for w in res['windows']], ['PoolD'])
        self.assertEqual(
            {(i['group'], i['field']) for i in res['issues']},
            {
                ('PoolA', 'usedPercent'),
                ('PoolB', 'resetsAt'),
                ('PoolC', 'windowMinutes'),
            },
        )

    # --- Q2: atomic_json, locked(state), lock-free external reads, 12-way parallel updates ---

    def test_q2_atomic_json_unique_temp_and_permissions(self):
        target = self.state / 'nested' / 'data.json'
        target.parent.mkdir(parents=True, exist_ok=True)
        # Pre-existing fixed .tmp file must NOT be touched or cause a conflict.
        unrelated_tmp = target.with_suffix('.tmp')
        unrelated_tmp.write_text('keep-me', encoding='utf-8')

        usage.atomic_json(target, {'한글': '값', 'count': 42})
        self.assertEqual(json.loads(target.read_text(encoding='utf-8')), {'한글': '값', 'count': 42})
        self.assertEqual(unrelated_tmp.read_text(encoding='utf-8'), 'keep-me')
        if os.name == 'posix':
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)

        # Failed serialization leaves existing file intact and creates no stray temp files.
        before = set(target.parent.iterdir())
        with self.assertRaises(TypeError):
            usage.atomic_json(target, {'bad': object()})
        self.assertEqual(set(target.parent.iterdir()), before)
        self.assertEqual(json.loads(target.read_text(encoding='utf-8'))['count'], 42)

    def test_q2_locked_reentrant_timeout_and_windows_branch(self):
        # Re-entrant within the same thread works without deadlock.
        with usage.locked(self.state) as lp1:
            with usage.locked(self.state) as lp2:
                self.assertEqual(lp1, lp2)

        # Another thread times out while lock is held.
        entered = threading.Event()
        release = threading.Event()
        holder_err = []

        def hold():
            try:
                with usage.locked(self.state):
                    entered.set()
                    release.wait(5)
            except Exception as exc:
                holder_err.append(exc)

        t = threading.Thread(target=hold)
        t.start()
        self.assertTrue(entered.wait(2))
        try:
            with self.assertRaises(TimeoutError):
                with usage.locked(self.state, timeout=0.05):
                    pass
        finally:
            release.set()
            t.join(2)
        self.assertEqual(holder_err, [])

        # Verify Windows msvcrt branch (retry + lock/unlock + timeout) via mock without breaking Path().
        calls = []
        attempts = {'count': 0}

        def fake_locking(fd, mode, nbytes):
            calls.append((mode, nbytes))
            if mode == 1 and attempts['count'] == 0:
                attempts['count'] += 1
                raise OSError('transient lock contention')

        fake_msvcrt = types.SimpleNamespace(LK_NBLCK=1, LK_UNLCK=2, locking=fake_locking)
        win_file = self.state / 'win-mock.lock'
        win_file.parent.mkdir(parents=True, exist_ok=True)
        with open(win_file, 'a+b') as fh:
            with patch.object(usage.os, 'name', 'nt'), patch.dict(sys.modules, {'msvcrt': fake_msvcrt}):
                usage._acquire_os_lock(fh, timeout=1.0)
                self.assertGreaterEqual(win_file.stat().st_size, 1)
                usage._release_os_lock(fh)
        self.assertEqual(calls, [(1, 1), (1, 1), (2, 1)])

        always_busy = types.SimpleNamespace(
            LK_NBLCK=1,
            LK_UNLCK=2,
            locking=lambda fd, mode, nbytes: (_ for _ in ()).throw(OSError('locked')),
        )
        with open(win_file, 'a+b') as fh:
            with patch.object(usage.os, 'name', 'nt'), patch.dict(sys.modules, {'msvcrt': always_busy}):
                with self.assertRaises(TimeoutError):
                    usage._acquire_os_lock(fh, timeout=0.02)

    def test_q1_manual_observe_resolution_and_window_errors_only_and_codex_codes(self):
        now = time.time()
        # Only one window, and it has resetsAt=None -> window_errors_only
        only_bad = {
            'ok': True,
            'result': {
                'rateLimits': {
                    'antigravity': {
                        'status': 'ok',
                        'error': None,
                        'updatedAt': now * 1000,
                        'buckets': [
                            {
                                'group': 'Claude and GPT models',
                                'windowMinutes': 300,
                                'usedPercent': 0,
                                'resetsAt': None,
                            },
                        ],
                    },
                }
            },
        }
        res = usage.refresh(self.state, {}, 'agy', lambda: only_bad)
        self.assertEqual(res['status'], 'unknown')
        self.assertEqual(res['reason_code'], 'window_errors_only')
        self.assertEqual(res['account'], 'orca:antigravity')
        q = usage.status(
            self.state, {'agent': 'agy', 'quota_groups': ['Claude and GPT models']}, {}, now=now + 1
        )
        self.assertEqual(q['state'], 'unknown')
        self.assertEqual(q['reason_code'], 'incomplete_windows')
        self.assertEqual(len(q['issues']), 1)

        # Older manual observation does NOT resolve a newer window issue.
        usage.observe(
            self.state, 'agy', 'orca:antigravity', 'Claude and GPT models', 80, 300, now + 3600, now=now - 5
        )
        q_old = usage.status(
            self.state, {'agent': 'agy', 'quota_groups': ['Claude and GPT models']}, {}, now=now + 1
        )
        self.assertEqual(q_old['state'], 'unknown')
        self.assertFalse(q_old['complete'])

        # Newer manual observation for the exact (group, window_minutes) resolves that window issue.
        usage.observe(
            self.state, 'agy', 'orca:antigravity', 'Claude and GPT models', 80, 300, now + 3600, now=now + 2
        )
        q_new = usage.status(
            self.state, {'agent': 'agy', 'quota_groups': ['Claude and GPT models']}, {}, now=now + 3
        )
        self.assertEqual(q_new['state'], 'normal')
        self.assertTrue(q_new['complete'])
        self.assertEqual(q_new['issues'], [])

        # Codex failure classification: auth_required, account_changed, refresh_failed
        for msg, expected_code in [
            ('Codex account identity unavailable', 'auth_required'),
            ('Codex usage request unsupported or unauthorized', 'auth_required'),
            ('Codex account changed during refresh', 'account_changed'),
            ('Codex usage request timed out', 'refresh_failed'),
        ]:
            with self.subTest(msg=msg):
                with patch.object(usage, 'codex_read', side_effect=ValueError(msg)):
                    cres = usage.refresh(self.state, {}, 'codex')
                self.assertEqual(cres['status'], 'unknown')
                self.assertEqual(cres['reason_code'], expected_code)
                cq = usage.status(self.state, {'agent': 'codex'}, {})
                self.assertEqual(cq['state'], 'unknown')
                self.assertEqual(cq['reason_code'], expected_code)

    def test_q2_codex_external_lookup_runs_outside_lock(self):
        now = time.time()
        concurrent_done = threading.Event()
        errors = []

        def slow_codex_read(_exe):
            def worker():
                try:
                    usage.observe(self.state, 'pi', 'local', 'pi-pool', 65, 300, now + 3600)
                except Exception as exc:
                    errors.append(exc)
                finally:
                    concurrent_done.set()

            t = threading.Thread(target=worker)
            t.start()
            self.assertTrue(concurrent_done.wait(2.0), 'codex_read held the state lock!')
            t.join(2.0)
            return 'hash-codex', {
                'rateLimitsByLimitId': {
                    'codex': {
                        'primary': {'usedPercent': 25, 'windowDurationMins': 300, 'resetsAt': now + 3600},
                    }
                }
            }

        with patch.object(usage, 'codex_read', side_effect=slow_codex_read):
            res = usage.refresh(self.state, {}, 'codex')
        self.assertEqual(errors, [])
        self.assertEqual(res['status'], 'updated')
        data = usage.load(self.state)
        self.assertEqual({r['group'] for r in data['records']}, {'pi-pool', 'codex'})

    def test_q2_external_lookup_runs_outside_lock(self):
        now = time.time()
        concurrent_done = threading.Event()
        errors = []

        def slow_orca_reader():
            # While inside the external reader, another thread MUST be able to acquire
            # usage.locked(state) and call usage.observe without deadlocking or blocking.
            def worker():
                try:
                    usage.observe(self.state, 'omp', 'local', 'omp-pool', 77, 300, now + 3600)
                except Exception as exc:
                    errors.append(exc)
                finally:
                    concurrent_done.set()

            t = threading.Thread(target=worker)
            t.start()
            self.assertTrue(concurrent_done.wait(2.0), 'external lookup held the state lock!')
            t.join(2.0)
            return {
                'ok': True,
                'result': {
                    'rateLimits': {
                        'antigravity': {
                            'status': 'ok',
                            'error': None,
                            'updatedAt': now * 1000,
                            'buckets': [
                                {
                                    'group': 'Gemini Models',
                                    'windowMinutes': 300,
                                    'usedPercent': 20,
                                    'resetsAt': 1000 * (now + 3600),
                                },
                            ],
                        },
                    }
                },
            }

        res = usage.refresh(self.state, {}, 'agy', slow_orca_reader)
        self.assertEqual(errors, [])
        self.assertEqual(res['status'], 'updated')
        data = usage.load(self.state)
        self.assertEqual(data['active']['omp'], 'local')
        self.assertEqual(data['active']['agy'], 'orca:antigravity')
        groups = {r['group'] for r in data['records']}
        self.assertEqual(groups, {'omp-pool', 'Gemini Models'})

    def test_q2_status_and_load_are_read_only(self):
        untouched = self.state / 'readonly'
        untouched.mkdir(parents=True)
        self.assertEqual(usage.status(untouched, {'agent': 'codex'}, {})['state'], 'unknown')
        self.assertEqual(list(untouched.rglob('*')), [])

    def test_q2_twelve_parallel_process_updates(self):
        # 3 rounds x 12 concurrent subprocesses writing distinct groups to the same state dir.
        reset_at = str(int(time.time()) + 3600)
        for run in range(3):
            home = self.state / f'parallel-{run}'
            cmds = [
                [
                    sys.executable,
                    '-B',
                    str(REPO_ROOT / 'kit.py'),
                    'usage',
                    'set',
                    '--agent',
                    'omp',
                    '--account',
                    'parallel-test',
                    '--group',
                    f'group-{i}',
                    '--remaining',
                    '70',
                    '--window-minutes',
                    '300',
                    '--resets-at',
                    reset_at,
                    '--home',
                    str(home),
                ]
                for i in range(12)
            ]
            procs = [
                subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
                for cmd in cmds
            ]
            failures = []
            for p in procs:
                _, err = p.communicate(timeout=30)
                if p.returncode != 0:
                    failures.append((p.returncode, err))
            self.assertEqual(failures, [], f'round {run} had process failures: {failures}')
            rows = usage.load(home / '.config/orca-orchestration-kit')['records']
            groups = {r['group'] for r in rows}
            self.assertEqual(len(groups), 12, f'round {run} lost groups: {groups}')

    # --- R5 & blocked reason in usage.select ---

    def test_r5_select_blocks_none_to_xhigh_max_ultra_alternatives(self):
        now = time.time()
        usage.observe(self.state, 'opencode', 'oc', 'base', 4, 300, now + 1000)
        usage.observe(self.state, 'codex', 'cx', 'codex', 80, 300, now + 1000)
        base = {
            'agent': 'opencode',
            'model': 'example/base',
            'effort': 'default',
            'effort_mode': 'none',
            'quota_groups': ['base'],
            'profile': 'oc',
            'status': 'ready',
            'explicit': False,
            'upgrades': 0,
            'reason': 'implementation/normal',
            'launch_args': ['--agent', 'opencode', '--model', 'example/base'],
        }
        for effort_mode, effort in [
            ('flag', 'xhigh'),
            ('flag', 'max'),
            ('flag', 'ultra'),
            ('embedded', 'xhigh'),
        ]:
            with self.subTest(effort_mode=effort_mode, effort=effort):
                alt = {
                    'agent': 'codex',
                    'model': 'example/alt',
                    'effort': effort,
                    'effort_mode': effort_mode,
                    'quota_groups': ['codex'],
                    'profile': 'strong',
                    'status': 'ready',
                    'explicit': False,
                    'upgrades': 0,
                    'reason': 'implementation/normal',
                    'launch_args': ['--agent', 'codex', '--model', 'example/alt', '--effort', effort],
                }
                result = usage.select(
                    base,
                    {'usage': {'alternatives': {'implementation': ['strong']}}},
                    self.state,
                    'implementation',
                    lambda _: alt,
                )
                self.assertEqual(result['status'], 'blocked')
                self.assertEqual(result['launch_args'], [])

        # Confirm high (within ceiling) is still allowed from effort_mode='none' base.
        ok_alt = {
            'agent': 'codex',
            'model': 'example/alt',
            'effort': 'high',
            'effort_mode': 'flag',
            'quota_groups': ['codex'],
            'profile': 'strong-high',
            'status': 'ready',
            'explicit': False,
            'upgrades': 0,
            'reason': 'implementation/normal',
            'launch_args': ['--agent', 'codex', '--model', 'example/alt', '--effort', 'high'],
        }
        chosen = usage.select(
            base,
            {'usage': {'alternatives': {'implementation': ['strong-high']}}},
            self.state,
            'implementation',
            lambda _: ok_alt,
        )
        self.assertEqual(chosen['status'], 'ready')
        self.assertEqual(chosen['profile'], 'strong-high')

    def test_select_protected_blocked_reason_separates_classification(self):
        now = time.time()
        usage.observe(self.state, 'codex', 'cx', 'codex', 3, 300, now + 1000)
        base = {
            'agent': 'codex',
            'model': 'gpt-6.1-sol',
            'effort': 'high',
            'effort_mode': 'flag',
            'quota_groups': ['codex'],
            'profile': 'deep',
            'status': 'ready',
            'explicit': False,
            'upgrades': 0,
            'reason': 'design/normal',
            'launch_args': ['--agent', 'codex', '--model', 'gpt-6.1-sol', '--effort', 'high'],
        }
        blocked = usage.select(base, {}, self.state, 'design', lambda _: base)
        self.assertEqual(blocked['status'], 'blocked')
        self.assertEqual(blocked['launch_args'], [])
        self.assertEqual(blocked['route_reason'], 'design/normal')
        self.assertEqual(blocked['blocked_reason'], 'quota_protected')
        self.assertIn('quota reserve protected', blocked['reason'])
        self.assertEqual(blocked['reason'], blocked['usage_reason'])

    def test_usage_has_one_runtime_implementation(self):
        import kit

        self.assertIs(usage, kit.usage)
        self.assertEqual(Path(usage.__file__).resolve(), REPO_ROOT / "skills/orca-team/scripts/usage.py")


if __name__ == '__main__':
    unittest.main()
