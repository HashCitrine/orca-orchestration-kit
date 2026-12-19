import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from test_kit import kit


class RoutingV1Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name)
        self.identity = {'path': 'test', 'mtime_ns': 1, 'size': 1}
        self.mock = patch.object(kit, 'tool_identity', return_value=self.identity)
        self.mock.start()
        self.addCleanup(self.mock.stop)
        self.profiles, _ = kit.routing_config({})
        self.evidence = {
            kit.profile_key(p): {
                'identity': self.identity,
                'verified_at': kit.datetime.now(kit.timezone.utc).isoformat(),
                'dispatch_id': 'test',
            }
            for p in self.profiles.values()
        }
        self.save()

    def save(self):
        kit.write_json(self.state / 'model-evidence.json', self.evidence)

    def add_profile_evidence(self, profile, efforts=None):
        now = kit.datetime.now(kit.timezone.utc).isoformat()
        for effort in efforts or [profile['effort']]:
            self.evidence[kit.profile_key({**profile, 'effort': effort})] = {
                'identity': self.identity,
                'verified_at': now,
                'dispatch_id': 'test',
            }
        self.save()

    def route(self, config=None, task='implementation', **kw):
        return kit.route(config or {}, self.state, task, **kw)

    def test_r1_named_and_explicit_tuple_share_omp_quota(self):
        profile = {
            'agent': 'omp',
            'model': 'example/test',
            'effort': 'high',
            'effort_mode': 'flag',
            'quota_groups': ['pool'],
        }
        config = {'profiles': {'omp-lab': profile}}
        self.add_profile_evidence(profile)
        kit.usage.observe(self.state, 'omp', 'example', 'pool', 3, 300, time.time() + 3600)
        named = self.route(config, 'review', profile='omp-lab')
        self.assertEqual(named['status'], 'blocked')
        explicit = self.route(config, 'review', agent='omp', model='example/test', effort='high')
        self.assertEqual(explicit['status'], 'blocked')
        self.assertEqual(explicit['launch_args'], [])
        self.assertEqual(explicit.get('quota_groups'), ['pool'])

    def test_r2_claude_explicit_tuple_reuses_claude_profile(self):
        named = self.route({}, 'review', profile='claude-sonnet')
        self.assertEqual(named['status'], 'ready')
        explicit = self.route({}, 'review', agent='claude', model='sonnet', effort='high')
        self.assertEqual(explicit['status'], 'ready')
        self.assertEqual(explicit['profile'], 'claude-sonnet')
        self.assertEqual(explicit['quota_groups'], ['claude'])
        self.assertEqual(
            explicit['launch_args'],
            ['--agent', 'claude', '--model', 'sonnet', '--effort', 'high'],
        )

    def test_agent_only_selects_approved_verified_candidate_for_that_tool(self):
        a = {'agent': 'omp', 'model': 'a', 'effort': 'high', 'effort_mode': 'flag'}
        b = {'agent': 'omp', 'model': 'b', 'effort': 'high', 'effort_mode': 'flag'}
        config = {
            'profiles': {'omp-a': a, 'omp-b': b},
            'candidates': {'implementation': ['omp-a', 'omp-b']},
        }
        self.add_profile_evidence(b)
        selected = self.route(config, 'implementation', agent='omp')
        self.assertEqual(selected['status'], 'ready')
        self.assertEqual(selected['profile'], 'omp-b')
        self.assertEqual(selected['launch_args'], ['--agent', 'omp', '--model', 'b', '--effort', 'high'])
        self.assertEqual(self.route(config, 'implementation', agent='pi')['status'], 'blocked')
        self.assertEqual(self.route(config, 'implementation', agent='grok')['status'], 'blocked')

    def test_explicit_model_and_effort_are_preserved(self):
        profile = {'agent': 'omp', 'model': 'a', 'effort': 'high', 'effort_mode': 'flag'}
        config = {'profiles': {'omp-a': profile}, 'candidates': {'implementation': ['omp-a']}}
        self.add_profile_evidence(profile, ['medium', 'xhigh'])
        medium = self.route(config, 'implementation', agent='omp', model='a', effort='medium')
        self.assertEqual(medium['status'], 'ready')
        self.assertEqual(medium['effort'], 'medium')
        self.assertEqual(medium['launch_args'][-2:], ['--effort', 'medium'])
        xhigh = self.route(config, 'implementation', agent='omp', model='a', effort='xhigh')
        self.assertEqual(xhigh['status'], 'ready')
        self.assertEqual(xhigh['effort'], 'xhigh')
        self.assertEqual(xhigh['launch_args'][-2:], ['--effort', 'xhigh'])

    def test_agent_override_does_not_inherit_other_tool_fields(self):
        profile = {'agent': 'omp', 'model': 'other', 'effort': 'high', 'effort_mode': 'flag'}
        config = {'profiles': {'omp-x': profile}}
        self.add_profile_evidence(profile)
        result = self.route(config, 'review', agent='omp', model='other')
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(result['agent'], 'omp')
        self.assertEqual(result['effort_mode'], 'flag')
        self.assertEqual(result['effort'], 'high')
        self.assertNotIn('quota_groups', result)
        self.assertNotIn('fallback', result)
        self.assertNotIn('upgrade', result)
        self.assertNotIn('require_quota', result)
        self.assertEqual(result['launch_args'], ['--agent', 'omp', '--model', 'other', '--effort', 'high'])

    def test_custom_fallback_and_upgrade_validation(self):
        profiles, _ = kit.routing_config({})
        local_a = dict(profiles['standard'], fallback='localB')
        local_b = dict(profiles['deep'])
        config = {
            'profiles': {'localA': local_a, 'localB': local_b},
            'routes': {'implementation': 'localA'},
        }
        kit.routing_config(config)
        self.assertEqual(self.route(config, 'implementation')['profile'], 'localA')
        self.evidence.pop(kit.profile_key(local_a))
        self.save()
        self.assertEqual(self.route(config, 'implementation')['profile'], 'localB')
        base = {'agent': 'codex', 'model': 'm', 'effort': 'high', 'effort_mode': 'flag'}
        with self.assertRaises(ValueError):
            kit.routing_config({'profiles': {'p': dict(base, upgrade='missing')}})
        with self.assertRaises(ValueError):
            kit.routing_config(
                {
                    'profiles': {
                        'a': dict(base, upgrade='b'),
                        'b': dict(base, model='n', upgrade='a'),
                    }
                }
            )
        kit.validate_profile('standalone', dict(profiles['light']))
        with self.assertRaises(ValueError):
            kit.validate_profile(
                'bad', {'agent': 'codex', 'model': 'm', 'effort': 'high', 'effort_mode': 'flag', 'extra': 1}
            )

    def test_prior_missing_or_empty_is_blocked(self):
        self.assertEqual(self.route({}, 'implementation', prior={})['status'], 'blocked')
        self.assertEqual(
            self.route({}, 'implementation', prior={'profile': 'standard'})['status'], 'blocked'
        )
        self.assertEqual(
            self.route(
                {},
                'implementation',
                prior={'profile': 'missing', 'upgrades': 0},
                failure='quality',
                settled=True,
            )['status'],
            'blocked',
        )
        self.assertEqual(self.route({}, 'implementation', prior=None)['status'], 'ready')
        first = self.route({}, 'implementation')
        upgraded = self.route({}, 'implementation', prior=first, failure='quality', settled=True)
        self.assertEqual((upgraded['profile'], upgraded['upgrades']), ('deep', 1))
        self.assertEqual(
            self.route({}, 'implementation', prior=upgraded, failure='quality', settled=True)['status'],
            'blocked',
        )

    def test_legacy_automatic_alternative_respects_high_ceiling(self):
        none = {
            'agent': 'opencode',
            'model': 'example/base',
            'effort': 'default',
            'effort_mode': 'none',
            'quota_groups': ['base'],
        }
        strong = {
            'agent': 'codex',
            'model': 'example/alternative',
            'effort': 'xhigh',
            'effort_mode': 'flag',
            'quota_groups': ['codex'],
        }
        config = {
            'profiles': {'oc': none, 'strong': strong},
            'routes': {'implementation': 'oc'},
            'candidates': {'implementation': ['oc', 'strong']},
            'usage': {'alternatives': {'implementation': ['strong']}},
        }
        for profile in (none, strong):
            self.evidence[kit.profile_key(profile)] = dict(
                self.evidence[kit.profile_key(self.profiles['deep'])]
            )
        self.save()
        kit.usage.observe(self.state, 'opencode', 'fixture', 'base', 4, 300, time.time() + 600)
        kit.usage.observe(self.state, 'codex', 'fixture', 'codex', 80, 300, time.time() + 600)
        legacy = self.route(config, 'implementation')
        self.assertEqual(legacy['status'], 'blocked')
        self.assertEqual(legacy['launch_args'], [])
        chosen = kit.select_candidate(config, self.state, 'implementation', 'oc', 'simulation')
        self.assertEqual(chosen['status'], 'blocked')

    def test_usage_disabled_blocks_automatic_require_quota(self):
        disabled = {'usage': {'enabled': False}}
        chosen = kit.select_candidate(disabled, self.state, 'design', 'claude-fable', 'simulation')
        self.assertEqual(chosen['status'], 'blocked')
        self.assertEqual(chosen['launch_args'], [])
        rows = {
            row['profile']: row
            for row in kit.route_candidates(disabled, self.state, 'design')['candidates']
        }
        self.assertEqual(rows['claude-fable']['status'], 'blocked')
        route_config = {'routes': {'design': 'claude-fable'}, 'usage': {'enabled': False}}
        self.assertEqual(self.route(route_config, 'design')['status'], 'blocked')
        self.assertEqual(self.route(disabled, 'design', profile='claude-fable')['status'], 'ready')


if __name__ == '__main__':
    unittest.main()
