import hashlib
import importlib.util
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('installer', ROOT / 'skills/orca-team/scripts/installer.py')
installer = importlib.util.module_from_spec(spec)
sys.modules['installer'] = installer
spec.loader.exec_module(installer)

AGENTS = ('codex', 'claude', 'agy', 'grok', 'opencode', 'pi', 'omp')
NAME = 'orca-team'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def snapshot(base):
    """Every path under base with its type and content, for before/after comparison."""
    out = {}
    for p in sorted(Path(base).rglob('*')):
        rel = str(p.relative_to(base))
        if p.is_symlink():
            out[rel] = ('link', os.readlink(p))
        elif p.is_dir():
            out[rel] = ('dir',)
        else:
            out[rel] = ('file', p.read_bytes(), stat.S_IMODE(p.stat().st_mode))
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='orca 설치 한글 ')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.source = self.root / 'source'
        self.source.mkdir()
        self.write_source({'SKILL.md': 'v1', 'references/a.md': 'ref-a', 'scripts/run.py': 'print(1)\n'})
        self.dest = {a: self.root / 'roots' / a / 'skills' for a in AGENTS}
        self.state = self.root / 'state'

    def write_source(self, files, clean=True):
        if clean:
            for p in sorted(self.source.rglob('*'), reverse=True):
                p.unlink() if p.is_file() else p.rmdir()
        for rel, text in files.items():
            p = self.source / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding='utf-8')

    def target(self, agent, rel='SKILL.md', dest=None):
        return (dest or self.dest)[agent] / NAME / rel

    def manifest(self):
        return json.loads((self.state / 'manifest.json').read_text(encoding='utf-8'))

    def install(self, **kw):
        remove = kw.pop('remove', False)
        return installer.install(self.source, kw.pop('destinations', self.dest), self.state, remove, **kw)

    def assertInstalled(self, agent, text='v1'):
        self.assertEqual(self.target(agent).read_text(), text)

    def assertAbsent(self, agent):
        self.assertFalse((self.dest[agent] / NAME).exists())

    def count(self):
        return len([p for p in self.source.rglob('*') if p.is_file()])


class Compatibility(Base):
    def test_signature_and_counts_match_old_kit(self):
        result = self.install()
        self.assertEqual(result['managed_files'], 3 * 7)
        self.assertEqual(result['removed_files'], 0)
        for a in AGENTS:
            self.assertInstalled(a)
        result = self.install()
        self.assertEqual((result['managed_files'], result['removed_files']), (21, 0))
        result = self.install(remove=True)
        self.assertEqual((result['managed_files'], result['removed_files']), (0, 21))
        for a in AGENTS:
            self.assertAbsent(a)

    def test_old_lifecycle_and_conflicts(self):
        dest = {'a': self.root / 'agent skills'}
        installer.install(self.source, dest, self.state)
        target = dest['a'] / NAME / 'SKILL.md'
        target.write_text('user edit')
        with self.assertRaises(ValueError):
            installer.install(self.source, dest, self.state)
        with self.assertRaises(ValueError):
            installer.install(self.source, dest, self.state, True)
        self.assertEqual(target.read_text(), 'user edit')
        target.write_text('v1')
        self.write_source({'SKILL.md': 'v2'})
        installer.install(self.source, dest, self.state)
        self.assertEqual(target.read_text(), 'v2')
        extra = target.parent / 'user.txt'
        extra.write_text('keep')
        installer.install(self.source, dest, self.state, True)
        self.assertFalse(target.exists())
        self.assertTrue(extra.exists())

    def test_unowned_identical_file_is_not_adopted(self):
        (self.dest['codex'] / NAME).mkdir(parents=True)
        (self.dest['codex'] / NAME / 'SKILL.md').write_text('v1')
        with self.assertRaisesRegex(ValueError, 'user file conflict, preserved'):
            self.install()
        self.assertFalse((self.state / 'manifest.json').exists())
        self.assertAbsent('claude')

    def test_manifest_v1_format_and_pathlike_strings(self):
        self.install(agents=['codex'])
        m = self.manifest()
        self.assertEqual(m['version'], 1)
        entry = m['files'][str(self.target('codex'))]
        self.assertEqual(entry, {'sha256': sha(b'v1'), 'agents': ['codex']})
        self.assertTrue(all(os.path.isabs(k) for k in m['files']))

    def test_argument_validation_changes_nothing(self):
        for kw in (
            {'agents': ['nope']},
            {'agents': []},
            {'agents': 'omp'},
            {'agents': [1]},
            {'update': True, 'remove': True},
        ):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                self.install(**kw)
        with self.assertRaises(ValueError):
            self.install(destinations={'a': Path('relative/skills')})
        self.assertFalse(self.state.exists())
        self.assertFalse((self.root / 'roots').exists())

    def test_empty_or_missing_source_never_wipes_existing_install(self):
        self.install()
        before = snapshot(self.root / 'roots')
        for p in sorted(self.source.rglob('*'), reverse=True):
            p.unlink() if p.is_file() else p.rmdir()
        with self.assertRaises(ValueError):
            self.install()
        with self.assertRaises(ValueError):
            installer.install(self.root / 'missing', self.dest, self.state)
        self.assertEqual(snapshot(self.root / 'roots'), before)
        self.install(remove=True)  # remove never needs the source
        self.assertEqual(self.manifest()['files'], {})

    def test_pycache_excluded_and_exec_bit_preserved(self):
        cache = self.source / 'scripts/__pycache__'
        cache.mkdir()
        (cache / 'x.pyc').write_bytes(b'x')
        os.chmod(self.source / 'scripts/run.py', 0o755)
        self.install(agents=['codex'])
        self.assertFalse((self.dest['codex'] / NAME / 'scripts/__pycache__').exists())
        if os.name != 'nt':
            mode = stat.S_IMODE(self.target('codex', 'scripts/run.py').stat().st_mode)
            self.assertTrue(mode & stat.S_IXUSR)
            self.assertFalse(stat.S_IMODE(self.target('codex').stat().st_mode) & stat.S_IXUSR)

    def test_real_skill_installs_to_seven_roots_and_removes_cleanly(self):
        real = ROOT / 'skills' / NAME
        expected = len([p for p in real.rglob('*') if p.is_file() and '__pycache__' not in p.parts])
        result = installer.install(real, self.dest, self.state)
        self.assertEqual(result['managed_files'], expected * 7)
        for a in AGENTS:
            self.assertEqual(len([p for p in (self.dest[a] / NAME).rglob('*') if p.is_file()]), expected)
        installer.install(real, self.dest, self.state, True)
        self.assertEqual([p for p in (self.root / 'roots').rglob('*') if p.is_file()], [])


class SelectedAgents(Base):
    """I3: --agent must scope both install and uninstall."""

    def test_install_only_omp(self):
        result = self.install(agents=['omp'])
        self.assertInstalled('omp')
        for a in AGENTS[:-1]:
            self.assertAbsent(a)
            self.assertFalse(self.dest[a].exists())
        self.assertEqual(result['managed_files'], 3)
        self.assertEqual(
            set(self.manifest()['files']),
            {str(self.target('omp', r)) for r in ('SKILL.md', 'references/a.md', 'scripts/run.py')},
        )

    def test_remove_only_omp_keeps_six_agents_and_manifest(self):
        self.install()
        result = self.install(remove=True, agents=['omp'])
        self.assertAbsent('omp')
        for a in AGENTS[:-1]:
            self.assertInstalled(a)
        self.assertEqual(result['removed_files'], 3)
        self.assertEqual(result['managed_files'], 18)
        self.assertEqual(len(self.manifest()['files']), 18)
        # the other six remain removable afterwards
        self.install(remove=True)
        for a in AGENTS:
            self.assertAbsent(a)

    def test_update_selected_leaves_others_at_old_version(self):
        self.install()
        self.write_source(
            {
                'SKILL.md': 'v2',
                'references/a.md': 'ref-a',
                'scripts/run.py': 'print(1)\n',
                'references/new.md': 'n',
            }
        )
        self.install(agents=['pi', 'codex'])
        for a in ('pi', 'codex'):
            self.assertInstalled(a, 'v2')
            self.assertEqual(self.target(a, 'references/new.md').read_text(), 'n')
        for a in ('claude', 'agy', 'grok', 'opencode', 'omp'):
            self.assertInstalled(a, 'v1')
            self.assertFalse(self.target(a, 'references/new.md').exists())
        # later full update brings everyone current without any conflict
        self.install()
        for a in AGENTS:
            self.assertInstalled(a, 'v2')

    def test_selected_update_removes_stale_files_only_for_selected(self):
        self.install()
        self.write_source({'SKILL.md': 'v2'})
        self.install(agents=['agy'])
        self.assertFalse(self.target('agy', 'references/a.md').exists())
        self.assertTrue(self.target('codex', 'references/a.md').exists())
        self.assertFalse((self.dest['agy'] / NAME / 'references').exists())  # emptied dir removed

    def test_agents_accepts_tuple_and_duplicates(self):
        self.install(agents=('omp', 'omp', 'pi'))
        self.assertInstalled('omp')
        self.assertInstalled('pi')
        self.assertAbsent('codex')

    def test_conflict_in_unselected_agent_does_not_block_selected(self):
        self.install()
        self.target('codex').write_text('user edit')
        self.write_source({'SKILL.md': 'v2'})
        self.install(agents=['omp'])
        self.assertInstalled('omp', 'v2')
        with self.assertRaises(ValueError):
            self.install(agents=['codex'])
        with self.assertRaises(ValueError):
            self.install()


class SharedRoot(Base):
    def shared(self):
        root = self.root / 'shared' / 'skills'
        dest = dict(self.dest)
        dest['omp'] = root
        dest['pi'] = root
        return dest

    def test_remove_one_owner_keeps_file_until_last_owner(self):
        dest = self.shared()
        self.install(destinations=dest)
        files = self.manifest()['files']
        entry = files[str(dest['omp'] / NAME / 'SKILL.md')]
        self.assertEqual(entry['agents'], ['omp', 'pi'])
        result = self.install(destinations=dest, remove=True, agents=['omp'])
        self.assertEqual(result['removed_files'], 0)
        self.assertEqual((dest['pi'] / NAME / 'SKILL.md').read_text(), 'v1')
        self.assertEqual(self.manifest()['files'][str(dest['omp'] / NAME / 'SKILL.md')]['agents'], ['pi'])
        result = self.install(destinations=dest, remove=True, agents=['pi'])
        self.assertEqual(result['removed_files'], 3)
        self.assertFalse((dest['omp'] / NAME).exists())
        self.assertInstalled('codex')

    def test_install_second_owner_adds_ownership_without_rewrite(self):
        dest = self.shared()
        self.install(destinations=dest, agents=['omp'])
        mtime = (dest['omp'] / NAME / 'SKILL.md').stat().st_mtime_ns
        result = self.install(destinations=dest, agents=['pi'])
        self.assertEqual(result['created'], [])
        self.assertEqual((dest['omp'] / NAME / 'SKILL.md').stat().st_mtime_ns, mtime)
        self.assertEqual(
            self.manifest()['files'][str(dest['omp'] / NAME / 'SKILL.md')]['agents'], ['omp', 'pi']
        )
        self.assertEqual(result['managed_files'], 3)

    def test_removing_all_shared_with_user_edit_is_protected(self):
        dest = self.shared()
        self.install(destinations=dest, agents=['omp', 'pi'])
        (dest['omp'] / NAME / 'SKILL.md').write_text('mine')
        with self.assertRaises(ValueError):
            self.install(destinations=dest, remove=True)
        # releasing one owner touches no file, so it is still allowed
        self.install(destinations=dest, remove=True, agents=['omp'])
        self.assertEqual((dest['omp'] / NAME / 'SKILL.md').read_text(), 'mine')

    def test_root_alias_through_symlink_maps_to_same_files(self):
        real = self.root / 'real' / 'skills'
        alias = self.root / 'alias'
        alias.symlink_to(self.root / 'real')
        dest = {'omp': real, 'pi': alias / 'skills'}
        self.install(destinations=dest)
        self.assertEqual(len(self.manifest()['files']), 3)
        self.assertEqual(self.manifest()['files'][str(real / NAME / 'SKILL.md')]['agents'], ['omp', 'pi'])


class UpdateModes(Base):
    def setUp(self):
        super().setUp()
        self.install()
        # Reproduces the observed Mac state: manifest knows Grok, files are gone.
        import shutil

        shutil.rmtree(self.dest['grok'] / NAME)
        self.write_source(
            {
                'SKILL.md': 'v2',
                'references/a.md': 'ref-a',
                'scripts/run.py': 'print(1)\n',
                'references/new.md': 'n',
            }
        )

    def test_default_update_never_recreates_missing_grok(self):
        result = self.install(update=True)
        self.assertAbsent('grok')
        for a in AGENTS:
            if a != 'grok':
                self.assertInstalled(a, 'v2')
                self.assertEqual(self.target(a, 'references/new.md').read_text(), 'n')
        self.assertIn('grok', result['skipped_agents'])
        self.assertNotIn('grok', result['agents'])
        # manifest still remembers grok's records (unselected paths are retained)
        self.assertEqual(
            len([k for k, v in self.manifest()['files'].items() if v['agents'] == ['grok']]), 3
        )

    def test_explicit_update_recovers_missing(self):
        self.install(update=True, agents=['grok'])
        self.assertInstalled('grok', 'v2')
        self.assertInstalled('codex', 'v1')  # other agents untouched

    def test_explicit_install_also_recovers(self):
        self.install(agents=['grok'])
        self.assertInstalled('grok', 'v2')

    def test_default_update_on_empty_manifest_changes_nothing(self):
        fresh = self.root / 'fresh-state'
        result = installer.install(self.source, {'x': self.root / 'x'}, fresh, update=True)
        self.assertEqual(result['managed_files'], 0)
        self.assertFalse((self.root / 'x').exists())
        self.assertFalse(fresh.exists())

    def test_default_update_skips_individually_missing_recorded_file(self):
        self.target('codex', 'references/a.md').unlink()
        result = self.install(update=True)
        self.assertFalse(self.target('codex', 'references/a.md').exists())
        self.assertIn(str(self.target('codex', 'references/a.md')), result['missing'])
        self.assertInstalled('codex', 'v2')
        self.assertEqual(self.target('codex', 'references/new.md').read_text(), 'n')

    def test_default_update_removes_stale_for_installed_only(self):
        self.write_source({'SKILL.md': 'v2'})
        self.install(update=True)
        self.assertFalse(self.target('codex', 'scripts/run.py').exists())
        self.assertAbsent('grok')

    def test_default_update_conflict_still_raises(self):
        self.target('pi').write_text('user edit')
        with self.assertRaises(ValueError):
            self.install(update=True)
        self.assertInstalled('codex', 'v1')


class Protection(Base):
    def test_user_edit_blocks_everything_and_changes_nothing(self):
        self.install()
        self.target('omp').write_text('user edit')
        self.write_source({'SKILL.md': 'v2'})
        before = snapshot(self.root)
        with self.assertRaises(ValueError) as ctx:
            self.install()
        self.assertEqual(snapshot(self.root), before)
        self.assertIn('user file conflict, preserved: ' + str(self.target('omp')), str(ctx.exception))
        self.assertEqual(ctx.exception.conflicts[0]['path'], str(self.target('omp')))

    def test_all_conflicts_are_reported_together(self):
        self.install()
        self.target('omp').write_text('x')
        self.target('pi').write_text('y')
        with self.assertRaises(ValueError) as ctx:
            self.install()
        self.assertEqual(
            {c['path'] for c in ctx.exception.conflicts}, {str(self.target('omp')), str(self.target('pi'))}
        )

    def test_unmanaged_neighbour_files_survive_remove_and_dir_stays(self):
        self.install()
        neighbour = self.target('codex', 'user-notes.txt')
        neighbour.write_text('keep')
        self.install(remove=True)
        self.assertEqual(neighbour.read_text(), 'keep')
        self.assertFalse(self.target('codex').exists())

    def test_symlinked_skill_dir_is_refused(self):
        outside = self.root / 'outside'
        outside.mkdir()
        self.dest['codex'].mkdir(parents=True)
        (self.dest['codex'] / NAME).symlink_to(outside)
        with self.assertRaisesRegex(ValueError, 'symlink conflict'):
            self.install()
        self.assertEqual(list(outside.iterdir()), [])
        self.assertAbsent('claude')

    def test_symlinked_inner_dir_and_file_are_refused(self):
        self.install()
        outside = self.root / 'outside'
        outside.mkdir()
        (outside / 'a.md').write_text('ref-a')
        ref = self.target('codex', 'references')
        for p in sorted(ref.rglob('*'), reverse=True):
            p.unlink()
        ref.rmdir()
        ref.symlink_to(outside)
        self.write_source({'SKILL.md': 'v2', 'references/a.md': 'ref-a', 'scripts/run.py': 'print(1)\n'})
        with self.assertRaisesRegex(ValueError, 'symlink conflict'):
            self.install()
        with self.assertRaisesRegex(ValueError, 'symlink conflict'):
            self.install(remove=True)
        self.assertEqual((outside / 'a.md').read_text(), 'ref-a')
        self.assertInstalled('claude')

    def test_symlinked_file_target_is_not_followed(self):
        outside = self.root / 'victim.txt'
        outside.write_text('victim')
        (self.dest['codex'] / NAME).mkdir(parents=True)
        (self.dest['codex'] / NAME / 'SKILL.md').symlink_to(outside)
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual(outside.read_text(), 'victim')

    def test_dangling_symlink_target_is_refused(self):
        (self.dest['codex'] / NAME).mkdir(parents=True)
        (self.dest['codex'] / NAME / 'SKILL.md').symlink_to(self.root / 'nowhere')
        with self.assertRaisesRegex(ValueError, 'symlink conflict'):
            self.install()
        self.assertFalse((self.root / 'nowhere').exists())

    def test_symlinked_root_ancestor_is_user_choice_and_allowed(self):
        real = self.root / 'dotfiles'
        real.mkdir()
        link = self.root / 'home-claude'
        link.symlink_to(real)
        dest = {'claude': link / 'skills'}
        self.install(destinations=dest)
        self.assertTrue((real / 'skills' / NAME / 'SKILL.md').is_file())
        self.install(destinations=dest, remove=True)
        self.assertFalse((real / 'skills' / NAME).exists())

    def test_directory_or_file_in_the_way_is_conflict_not_crash(self):
        (self.dest['codex'] / NAME / 'SKILL.md').mkdir(parents=True)  # a directory where a file belongs
        (self.dest['claude']).parent.mkdir(parents=True)
        self.dest['claude'].write_text('i am a file, not a directory')
        with self.assertRaises(ValueError) as ctx:
            self.install()
        kinds = {c['path']: c['kind'] for c in ctx.exception.conflicts}
        self.assertIn(str(self.target('codex')), kinds)
        self.assertIn(str(self.target('claude')), kinds)
        self.assertEqual(self.dest['claude'].read_text(), 'i am a file, not a directory')

    def test_symlink_swapped_in_between_plan_and_write_is_rechecked(self):
        self.install(agents=['codex'])
        self.write_source({'SKILL.md': 'v2', 'references/a.md': 'ref-2', 'scripts/run.py': 'print(2)\n'})
        outside = self.root / 'outside'
        outside.mkdir()
        real_guard = installer._guard
        calls = {'n': 0}

        def swap(path, boundary):
            calls['n'] += 1
            if calls['n'] == 2:
                import shutil

                shutil.rmtree(self.target('codex', 'references'))
                self.target('codex', 'references').symlink_to(outside)
            return real_guard(path, boundary)

        with patch.object(installer, '_guard', swap):
            with self.assertRaisesRegex(ValueError, 'symlink conflict'):
                self.install(agents=['codex'])
        self.assertEqual(list(outside.iterdir()), [])
        self.assertInstalled('codex', 'v1')


class DryRun(Base):
    def test_dry_run_reports_absolute_paths_and_changes_nothing(self):
        self.install(agents=['codex', 'grok'])
        self.write_source(
            {
                'SKILL.md': 'v2',
                'references/a.md': 'ref-a',
                'scripts/run.py': 'print(1)\n',
                'references/new.md': 'n',
            }
        )
        self.target('grok', 'references/a.md').unlink()
        before = snapshot(self.root)
        state_before = (self.state / 'manifest.json').read_bytes()
        plan = self.install(dry_run=True, agents=['codex', 'grok', 'omp'])
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual((self.state / 'manifest.json').read_bytes(), state_before)
        self.assertTrue(plan['dry_run'])
        self.assertEqual(plan['conflicts'], [])
        self.assertIn(str(self.target('codex')), plan['updated'])
        self.assertIn(str(self.target('codex', 'references/new.md')), plan['created'])
        self.assertIn(str(self.target('omp')), plan['created'])
        self.assertIn(str(self.target('grok', 'references/a.md')), plan['created'])  # explicit => repaired
        self.assertIn(str(self.target('codex', 'references/a.md')), plan['unchanged'])
        self.assertTrue(
            all(os.path.isabs(p) for k in ('created', 'updated', 'removed', 'unchanged') for p in plan[k])
        )

    def test_dry_run_on_fresh_machine_creates_no_directories(self):
        before = snapshot(self.root)
        plan = self.install(dry_run=True)
        self.assertEqual(snapshot(self.root), before)
        self.assertFalse(self.state.exists())
        self.assertEqual(len(plan['created']), 21)
        self.assertEqual(plan['managed_files'], 21)

    def test_dry_run_lists_conflicts_instead_of_raising(self):
        self.install()
        self.target('omp').write_text('edit')
        (self.dest['pi'] / NAME / 'SKILL.md').unlink()
        (self.dest['pi'] / NAME / 'SKILL.md').symlink_to(self.root / 'x')
        before = snapshot(self.root)
        plan = self.install(dry_run=True, remove=False)
        self.assertEqual(snapshot(self.root), before)
        paths = {c['path']: c['kind'] for c in plan['conflicts']}
        self.assertEqual(paths[str(self.target('omp'))], 'user_file')
        self.assertEqual(paths[str(self.target('pi'))], 'symlink')
        # conflicted files are not listed as updated
        self.assertNotIn(str(self.target('omp')), plan['updated'])

    def test_dry_run_default_update_shows_missing_not_created(self):
        self.install()
        import shutil

        shutil.rmtree(self.dest['grok'] / NAME)
        plan = self.install(dry_run=True, update=True)
        self.assertEqual(plan['created'], [])
        self.assertEqual(len(plan['missing']), 3)
        self.assertIn('grok', plan['skipped_agents'])
        self.assertAbsent('grok')

    def test_dry_run_remove_lists_deletions_and_conflicts(self):
        self.install()
        self.target('agy').write_text('edit')
        before = snapshot(self.root)
        plan = self.install(dry_run=True, remove=True, agents=['agy', 'omp'])
        self.assertEqual(snapshot(self.root), before)
        self.assertIn(str(self.target('omp')), plan['removed'])
        self.assertNotIn(str(self.target('agy')), plan['removed'])
        self.assertEqual(plan['conflicts'][0]['path'], str(self.target('agy')))

    def test_dry_run_reports_pending_recovery_without_writing(self):
        self.install()
        before = snapshot(self.root)
        self.assertEqual(self.install(dry_run=True)['created'], [])
        self.assertEqual(snapshot(self.root), before)


class FailureAtomicity(Base):
    """I1: interrupted or failing writes roll back and can be retried."""

    def fail_nth_publish(self, n, exc=OSError('disk full')):
        real = installer._publish
        calls = {'n': 0}

        def wrapper(tmp, path):
            calls['n'] += 1
            if calls['n'] == n:
                raise exc
            return real(tmp, path)

        return patch.object(installer, '_publish', wrapper)

    def seed_and_prepare_update(self):
        self.install()
        self.write_source({'SKILL.md': 'v2', 'references/new.md': 'n'})  # a.md/run.py now stale
        return snapshot(self.root)

    def test_failure_mid_update_restores_everything_and_retry_works(self):
        before = self.seed_and_prepare_update()
        for n in (1, 4, 8, 13):
            with self.subTest(fail_at=n):
                with self.fail_nth_publish(n):
                    with self.assertRaises(OSError):
                        self.install()
                self.assertEqual(snapshot(self.root), before)
        self.install()
        for a in AGENTS:
            self.assertInstalled(a, 'v2')
            self.assertFalse(self.target(a, 'references/a.md').exists())
        self.assertEqual(len(self.manifest()['files']), 14)

    def test_failure_during_fresh_install_leaves_no_trace(self):
        before = snapshot(self.root)
        with self.fail_nth_publish(10):
            with self.assertRaises(OSError):
                self.install()
        self.assertEqual(snapshot(self.root), before)
        self.assertFalse(self.state.exists())
        self.install()
        self.assertEqual(self.manifest()['version'], 1)

    def test_review_scenario_stale_temp_name_no_longer_blocks_or_loses_files(self):
        self.install(destinations={'a': self.root / 'A', 'b': self.root / 'B'})
        self.write_source({'SKILL.md': 'v2'})
        fixture = self.root / 'B' / NAME / 'SKILL.md.orca-team-tmp'
        fixture.write_text('owned by fixture')
        self.install(destinations={'a': self.root / 'A', 'b': self.root / 'B'})
        self.assertEqual((self.root / 'A' / NAME / 'SKILL.md').read_text(), 'v2')
        self.assertEqual((self.root / 'B' / NAME / 'SKILL.md').read_text(), 'v2')
        self.assertFalse((self.root / 'A' / NAME / 'references/a.md').exists())
        self.assertEqual(fixture.read_text(), 'owned by fixture')

    def test_manifest_write_failure_rolls_back_files_and_keeps_old_manifest(self):
        before = self.seed_and_prepare_update()
        manifest_before = (self.state / 'manifest.json').read_bytes()
        real = installer._write_manifest
        calls = {'n': 0}

        def wrapper(path, data):
            calls['n'] += 1
            if calls['n'] == 2:  # 1 = pending journal, 2 = final
                raise OSError('manifest disk full')
            return real(path, data)

        with patch.object(installer, '_write_manifest', wrapper):
            with self.assertRaises(OSError):
                self.install()
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual((self.state / 'manifest.json').read_bytes(), manifest_before)

    def test_journal_write_failure_touches_no_file(self):
        before = self.seed_and_prepare_update()
        with patch.object(installer, '_write_manifest', side_effect=OSError('nope')):
            with self.assertRaises(OSError):
                self.install()
        self.assertEqual(snapshot(self.root), before)

    def test_keyboard_interrupt_rolls_back_and_propagates(self):
        before = self.seed_and_prepare_update()
        with self.fail_nth_publish(7, KeyboardInterrupt()):
            with self.assertRaises(KeyboardInterrupt):
                self.install()
        self.assertEqual(snapshot(self.root), before)
        self.install()
        self.assertInstalled('omp', 'v2')

    def test_failed_remove_restores_deleted_files(self):
        self.install()
        before = snapshot(self.root)
        real = installer._unlink
        calls = {'n': 0}

        def wrapper(path):
            calls['n'] += 1
            if calls['n'] == 9:
                raise OSError('busy')
            return real(path)

        with patch.object(installer, '_unlink', wrapper):
            with self.assertRaises(OSError):
                self.install(remove=True)
        self.assertEqual(snapshot(self.root), before)
        self.install(remove=True)
        self.assertEqual([p for p in (self.root / 'roots').rglob('*') if p.is_file()], [])

    def test_hard_crash_without_rollback_is_recovered_on_retry(self):
        """Simulates SIGKILL: files half-written, journal left in the manifest, no rollback ran."""
        self.seed_and_prepare_update()
        with self.fail_nth_publish(9):
            with patch.object(installer, '_rollback', lambda *a, **k: None):
                with self.assertRaises(OSError):
                    self.install()
        done = sum(1 for a in AGENTS if self.target(a).read_text() == 'v2')
        self.assertTrue(0 < done < 7, done)
        self.assertTrue(any('next' in e for e in self.manifest()['files'].values()))
        # the retry must neither call these mixed files "user edited" nor lose anything
        self.install()
        for a in AGENTS:
            self.assertInstalled(a, 'v2')
            self.assertFalse(self.target(a, 'references/a.md').exists())
        self.assertFalse(any('next' in e for e in self.manifest()['files'].values()))
        leftovers = [p for p in (self.root / 'roots').rglob('*') if p.name.endswith('.tmp')]
        self.assertEqual(leftovers, [])

    def test_hard_crash_then_remove_recovers_too(self):
        self.seed_and_prepare_update()
        with self.fail_nth_publish(5):
            with patch.object(installer, '_rollback', lambda *a, **k: None):
                with self.assertRaises(OSError):
                    self.install()
        self.install(remove=True)
        self.assertEqual([p for p in (self.root / 'roots').rglob('*') if p.is_file()], [])
        self.assertEqual(self.manifest()['files'], {})

    def test_crash_recovery_still_protects_real_user_edits(self):
        self.seed_and_prepare_update()
        with self.fail_nth_publish(5):
            with patch.object(installer, '_rollback', lambda *a, **k: None):
                with self.assertRaises(OSError):
                    self.install()
        self.target('omp').write_text('user edit after crash')
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual(self.target('omp').read_text(), 'user edit after crash')

    def test_crash_leftover_temp_files_are_cleaned_by_recorded_name(self):
        self.seed_and_prepare_update()

        def crash_after_temp(tmp, path):
            raise OSError('boom')

        with patch.object(installer, '_publish', crash_after_temp):
            with patch.object(installer, '_rollback', lambda *a, **k: None):
                with self.assertRaises(OSError):
                    self.install()
        self.assertTrue(any(p.name.endswith('.tmp') for p in (self.root / 'roots').rglob('*')))
        unrelated = self.dest['codex'] / NAME / '.user.orca-team-tmp'
        unrelated.write_text('mine')
        self.install()
        self.assertEqual([p for p in (self.root / 'roots').rglob('*.tmp')], [])
        self.assertEqual(unrelated.read_text(), 'mine')

    def test_incomplete_rollback_is_reported_but_state_stays_recoverable(self):
        self.seed_and_prepare_update()
        with self.fail_nth_publish(9):
            with patch.object(installer, '_restore', side_effect=OSError('restore failed')):
                with self.assertRaises(OSError) as ctx:
                    self.install()
        self.assertIn('rollback', str(ctx.exception).lower())
        self.install()
        for a in AGENTS:
            self.assertInstalled(a, 'v2')

    def test_concurrent_edit_between_plan_and_write_aborts_and_rolls_back(self):
        before = self.seed_and_prepare_update()
        real = installer._publish
        calls = {'n': 0}

        def wrapper(tmp, path):
            calls['n'] += 1
            if calls['n'] == 3:
                self.target('omp').write_text('edited while installing')
                before[str(self.target('omp').relative_to(self.root))] = (
                    'file',
                    b'edited while installing',
                    stat.S_IMODE(self.target('omp').stat().st_mode),
                )
            return real(tmp, path)

        with patch.object(installer, '_publish', wrapper):
            with self.assertRaises(ValueError):
                self.install()
        self.assertEqual(snapshot(self.root), before)


class FaultSweep(Base):
    """Fail every single write step in turn, with and without rollback, and always converge."""

    def sweep(self, seam, crash):
        self.install()
        self.write_source({'SKILL.md': 'v2', 'references/new.md': 'n'})
        before = snapshot(self.root)
        real = getattr(installer, seam)
        n = 0
        while True:
            n += 1
            calls = {'n': 0}

            def wrapper(*args, _n=n, _calls=calls):
                _calls['n'] += 1
                if _calls['n'] == _n:
                    raise OSError('injected failure %d' % _n)
                return real(*args)

            patches = [patch.object(installer, seam, wrapper)]
            if crash:
                patches.append(patch.object(installer, '_rollback', lambda *a, **k: None))
            for item in patches:
                item.start()
            try:
                try:
                    self.install()
                    failed = False
                except OSError:
                    failed = True
            finally:
                for item in patches:
                    item.stop()
            if not failed:
                break  # n exceeded the number of calls: a clean run
            if not crash:
                self.assertEqual(snapshot(self.root), before, 'rollback after failure %d' % n)
            self.install()  # retry converges, no phantom user-edit conflict
            for a in AGENTS:
                self.assertInstalled(a, 'v2')
                self.assertFalse(self.target(a, 'references/a.md').exists())
            self.assertEqual([p for p in (self.root / 'roots').rglob('*.tmp')], [])
            self.assertFalse(any(e.get('next') for e in self.manifest()['files'].values()))
            # return to the v1 baseline for the next round
            self.install(remove=True)
            self.write_source(
                {'SKILL.md': 'v1', 'references/a.md': 'ref-a', 'scripts/run.py': 'print(1)\n'}
            )
            self.install()
            self.write_source({'SKILL.md': 'v2', 'references/new.md': 'n'})
            before = snapshot(self.root)
        self.assertGreater(n, 2)

    def test_every_publish_failure_rolls_back(self):
        self.sweep('_publish', crash=False)

    def test_every_unlink_failure_rolls_back(self):
        self.sweep('_unlink', crash=False)

    def test_every_manifest_write_failure_rolls_back(self):
        self.sweep('_write_manifest', crash=False)

    def test_every_publish_crash_is_recoverable(self):
        self.sweep('_publish', crash=True)

    def test_every_unlink_crash_is_recoverable(self):
        self.sweep('_unlink', crash=True)

    def test_real_process_kill_mid_install_is_recoverable(self):
        import subprocess

        self.install()
        self.write_source({'SKILL.md': 'v2', 'references/new.md': 'n'})
        code = (
            "import importlib.util,os,sys\n"
            "from pathlib import Path\n"
            "spec=importlib.util.spec_from_file_location('installer',sys.argv[1])\n"
            "m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)\n"
            "real=m._publish;calls=[0]\n"
            "def kill(tmp,path):\n"
            "    calls[0]+=1\n"
            "    if calls[0]==6: os._exit(9)\n"
            "    return real(tmp,path)\n"
            "m._publish=kill\n"
            "dest={a:Path(sys.argv[3])/a/'skills' for a in sys.argv[5:]}\n"
            "m.install(Path(sys.argv[2]),dest,Path(sys.argv[4]))\n"
        )
        done = subprocess.run(
            [
                sys.executable,
                '-c',
                code,
                str(ROOT / 'skills/orca-team/scripts/installer.py'),
                str(self.source),
                str(self.root / 'roots'),
                str(self.state),
                *AGENTS,
            ]
        )
        self.assertEqual(done.returncode, 9)
        self.assertTrue(any(e.get('next') for e in self.manifest()['files'].values()))
        self.install()
        for a in AGENTS:
            self.assertInstalled(a, 'v2')
        self.assertEqual([p for p in (self.root / 'roots').rglob('*.tmp')], [])


class V0Migration(Base):
    def v0_manifest(self, agents):
        files = {}
        for a in agents:
            for rel, text in (
                ('SKILL.md', 'v1'),
                ('references/a.md', 'ref-a'),
                ('scripts/run.py', 'print(1)\n'),
            ):
                path = self.target(a, rel)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
                files[str(path)] = sha(path.read_bytes())
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / 'manifest.json').write_text(json.dumps(files), encoding='utf-8')
        return files

    def test_v0_install_selected_keeps_everyone_else(self):
        files = self.v0_manifest(AGENTS)
        self.write_source({'SKILL.md': 'v2', 'references/a.md': 'ref-a', 'scripts/run.py': 'print(1)\n'})
        self.install(agents=['omp'])
        m = self.manifest()
        self.assertEqual(m['version'], 1)
        self.assertEqual(set(m['files']), set(files))
        self.assertEqual(m['files'][str(self.target('omp'))]['sha256'], sha(b'v2'))
        self.assertEqual(m['files'][str(self.target('codex'))], {'sha256': sha(b'v1'), 'agents': ['codex']})
        self.assertInstalled('codex', 'v1')

    def test_v0_remove_selected_derives_ownership_from_roots(self):
        self.v0_manifest(AGENTS)
        result = self.install(remove=True, agents=['omp', 'pi'])
        self.assertEqual(result['removed_files'], 6)
        self.assertEqual(result['managed_files'], 15)
        self.assertAbsent('omp')
        self.assertInstalled('codex')

    def test_v0_full_update_matches_old_behaviour(self):
        self.v0_manifest(('codex', 'claude'))
        self.write_source({'SKILL.md': 'v2'})
        result = self.install(destinations={a: self.dest[a] for a in ('codex', 'claude')})
        self.assertEqual(result['removed_files'], 4)
        self.assertEqual(result['managed_files'], 2)
        self.assertInstalled('claude', 'v2')

    def test_v0_default_update_only_touches_installed(self):
        self.v0_manifest(('codex', 'claude'))
        self.write_source({'SKILL.md': 'v2', 'references/a.md': 'ref-a', 'scripts/run.py': 'print(1)\n'})
        self.install(update=True)
        self.assertInstalled('codex', 'v2')
        self.assertInstalled('claude', 'v2')
        self.assertAbsent('grok')
        self.assertAbsent('omp')

    def test_v0_modified_file_is_still_a_conflict(self):
        self.v0_manifest(('codex',))
        self.target('codex').write_text('user edit')
        with self.assertRaises(ValueError):
            self.install(agents=['codex'])
        with self.assertRaises(ValueError):
            self.install(remove=True)
        self.assertEqual(self.target('codex').read_text(), 'user edit')

    def test_v0_orphan_paths_only_handled_when_no_agent_selected(self):
        files = self.v0_manifest(('codex',))
        old_root = self.root / 'old-root' / NAME
        old_root.mkdir(parents=True)
        orphan = old_root / 'SKILL.md'
        orphan.write_text('v1')
        files[str(orphan)] = sha(b'v1')
        (self.state / 'manifest.json').write_text(json.dumps(files), encoding='utf-8')
        self.install(agents=['omp'])
        self.assertTrue(orphan.exists())
        self.install()
        self.assertFalse(orphan.exists())
        self.assertFalse(old_root.exists())
        self.assertNotIn(str(orphan), self.manifest()['files'])

    def test_corrupt_or_newer_manifest_is_refused_untouched(self):
        self.state.mkdir()
        for content in (
            '{broken',
            '[]',
            json.dumps({'version': 99, 'files': {}}),
            json.dumps({'version': 1, 'files': {'/x': {'sha256': 'zz', 'agents': []}}}),
            json.dumps({'a': 1}),
        ):
            with self.subTest(content=content):
                (self.state / 'manifest.json').write_text(content)
                with self.assertRaises(ValueError):
                    self.install()
                self.assertEqual((self.state / 'manifest.json').read_text(), content)
                self.assertFalse((self.root / 'roots').exists())


class Layout(Base):
    def test_remove_prunes_only_empty_skill_dirs_never_the_root(self):
        self.install(agents=['codex'])
        (self.dest['codex'] / 'other-skill').mkdir()
        self.install(remove=True, agents=['codex'])
        self.assertTrue(self.dest['codex'].is_dir())
        self.assertTrue((self.dest['codex'] / 'other-skill').is_dir())
        self.assertFalse((self.dest['codex'] / NAME).exists())

    def test_pycache_created_by_running_installed_scripts_keeps_dir(self):
        self.install(agents=['codex'])
        cache = self.dest['codex'] / NAME / 'scripts/__pycache__'
        cache.mkdir()
        (cache / 'run.pyc').write_bytes(b'x')
        self.install(remove=True)
        self.assertTrue((cache / 'run.pyc').exists())
        self.assertFalse(self.target('codex').exists())


if __name__ == '__main__':
    unittest.main()
