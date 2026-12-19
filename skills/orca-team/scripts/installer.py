#!/usr/bin/env python3
"""Ownership-aware, rollback-safe installer for the orca-team skill (stdlib only, Python 3.9+).

    install(source, destinations, state, remove=False, *, agents=None, dry_run=False, update=False)

source        Path of the skill directory to copy (its files land in <root>/orca-team/...).
destinations  {agent: skills_root} for *every* agent; ``agents`` narrows the operation.
state         directory holding manifest.json (the caller serialises concurrent runs).
agents        None = every destination agent, or a list of agent names. Unknown names raise
              ValueError before anything is touched.
remove        uninstall the selected agents.
update        refresh already-installed agents. With ``agents=None`` only agents that really have
              managed files on disk are touched, so paths that vanished (e.g. a deleted Grok root)
              are not recreated. With explicit ``agents`` missing files are repaired.
dry_run       compute and return the plan; nothing at all is written.

Guarantees
* Files that are not recorded in the manifest, or whose content differs from the recorded
  digest, are never overwritten or deleted. Every conflict is reported, and nothing is
  changed when any conflict exists.
* Symlinks at or below ``<root>/orca-team`` are never followed. A symlink *above* the root
  (a dotfiles setup, macOS /var -> /private/var) is the user's choice and is resolved.
* Agents outside the selection keep their files and manifest records. Several agents may
  share one root; a shared file is only deleted when its last owner is removed.
* Writes go through unique temporary files and atomic renames. A failure or Ctrl-C rolls
  every file and the manifest back. A hard kill leaves a journal in the manifest (``next``
  fields) that the following run reconciles with what is on disk before doing anything else.

Manifest v1: {"version": 1, "files": {abs_path: {"sha256": hex, "agents": [..]}}}. The flat v0
manifest {abs_path: sha256} is still read; ownership is derived from the destination roots.
"""

import hashlib
import json
import os
import re
import secrets
import stat
from pathlib import Path

if __package__:
    from . import usage
else:
    import usage

NAME = 'orca-team'
MANIFEST = 'manifest.json'
VERSION = 1
_NOT_FILE = '<not-a-regular-file>'
_HEX = set('0123456789abcdef')


class InstallConflict(ValueError):
    """Raised before any change when files must be preserved. ``conflicts`` lists them all."""

    def __init__(self, conflicts):
        self.conflicts = conflicts
        super().__init__('\n'.join(_PREFIX[c['kind']] + c['path'] for c in conflicts))


class RollbackIncomplete(OSError):
    """A failed install could not fully undo itself; the next run reconciles via the journal."""


_PREFIX = {
    'symlink': 'symlink conflict: ',
    'user_file': 'user file conflict, preserved: ',
    'blocked': 'path conflict, preserved: ',
}


# --- small seams (tests patch these to inject failures) -------------------------------------


def _publish(tmp, path):
    usage.replace_with_retry(tmp, path)


def _unlink(path):
    os.unlink(path)


def _write_manifest(path, data):
    tmp = Path(path).with_name('.manifest.' + secrets.token_hex(6) + '.tmp')
    try:
        _stage(tmp, data, 0o600)
        usage.replace_with_retry(tmp, path)
    except BaseException:
        _silent_unlink(tmp)
        raise


def _restore(path, data, mode):
    tmp = Path(path).with_name('.' + Path(path).name + '.orca-' + secrets.token_hex(6) + '.tmp')
    try:
        _stage(tmp, data, mode)
        usage.replace_with_retry(tmp, path)
    except BaseException:
        _silent_unlink(tmp)
        raise


def _guard(path, boundary):
    problem = _problem(path, boundary)
    if problem:
        raise InstallConflict([{'path': str(path), 'kind': problem[0], 'reason': problem[1]}])


# --- primitives -------------------------------------------------------------------------------


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _silent_unlink(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def _stage(tmp, data, mode):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
    fd = os.open(tmp, flags, 0o600)
    try:
        with os.fdopen(fd, 'wb') as handle:
            fd = None
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, mode)
    except BaseException:
        if fd is not None:
            os.close(fd)
        _silent_unlink(tmp)
        raise


def _disk(path):
    """None if absent, a sha256 for a regular file, _NOT_FILE for links/directories/others."""
    try:
        info = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    if not stat.S_ISREG(info.st_mode):
        return _NOT_FILE
    with open(path, 'rb') as handle:
        return _digest(handle.read())


def _read(path):
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode):
        raise InstallConflict([{'path': str(path), 'kind': 'user_file', 'reason': 'not a regular file'}])
    with open(path, 'rb') as handle:
        return handle.read(), stat.S_IMODE(info.st_mode)


def _problem(path, boundary):
    """(kind, reason) when writing ``path`` would follow a link or hit a non-directory, else None.

    Links are rejected strictly below ``boundary`` (the resolved skills root). Above it they are
    the user's choice; with no boundary (stale records outside any known root) the whole path is
    checked.
    """
    path = Path(path)
    chain = [path, *path.parents]
    if boundary is not None:
        try:
            path.relative_to(boundary)
        except ValueError:
            boundary = None
    for item in reversed(chain):
        below = boundary is None or (item != boundary and boundary in item.parents)
        if below and os.path.islink(item):
            return 'symlink', 'symbolic link in path: ' + str(item)
        try:
            info = os.lstat(item)
        except (FileNotFoundError, NotADirectoryError):
            return None
        if item != path and not stat.S_ISDIR(info.st_mode):
            return 'blocked', 'not a directory: ' + str(item)
    return None


def _missing_dirs(directory):
    missing = []
    current = Path(directory)
    while not current.exists() and current != current.parent:
        missing.append(current)
        current = current.parent
    return list(reversed(missing))


# --- manifest ---------------------------------------------------------------------------------


def _is_digest(value):
    return isinstance(value, str) and len(value) == 64 and set(value) <= _HEX


def _bad(path, why):
    return ValueError('invalid manifest, not modified: %s (%s)' % (path, why))


def _agent_list(value, path):
    if not isinstance(value, list) or not all(isinstance(a, str) and a for a in value):
        raise _bad(path, 'agents must be a list of names')
    return set(value)


def _load(state):
    """-> (raw_bytes_or_None, entries {key: {'sha','agents','next'}})."""
    path = Path(state) / MANIFEST
    if not os.path.lexists(path):
        return None, {}
    if not _is_plain_file(path):
        raise _bad(path, 'manifest must be a regular file')
    raw_bytes = path.read_bytes()
    try:
        raw = json.loads(raw_bytes.decode('utf-8'))
    except ValueError as exc:
        raise _bad(path, str(exc))
    if not isinstance(raw, dict):
        raise _bad(path, 'top level must be an object')
    entries = {}
    if 'version' in raw or 'files' in raw:
        version = raw.get('version')
        if not isinstance(version, int) or isinstance(version, bool):
            raise _bad(path, 'version must be an integer')
        if version > VERSION:
            raise _bad(path, 'written by a newer installer (version %d)' % version)
        if version != VERSION or set(raw) != {'version', 'files'} or not isinstance(raw['files'], dict):
            raise _bad(path, 'unsupported layout')
        for key, entry in raw['files'].items():
            if not os.path.isabs(key) or not isinstance(entry, dict):
                raise _bad(path, 'bad entry ' + key)
            sha = entry.get('sha256')
            if sha is not None and not _is_digest(sha):
                raise _bad(path, 'bad digest for ' + key)
            nxt = entry.get('next')
            if nxt is not None:
                if not isinstance(nxt, dict) or (
                    nxt.get('sha256') is not None and not _is_digest(nxt.get('sha256'))
                ):
                    raise _bad(path, 'bad journal for ' + key)
                tmp = nxt.get('tmp')
                pattern = r'\.' + re.escape(Path(key).name) + r'\.orca-[0-9a-f]{12}\.tmp'
                if tmp is not None and (not isinstance(tmp, str) or not re.fullmatch(pattern, tmp)):
                    raise _bad(path, 'bad journal temp name for ' + key)
                nxt = {
                    'sha': nxt.get('sha256'),
                    'agents': _agent_list(nxt.get('agents', []), path),
                    'tmp': tmp,
                }
            elif sha is None:
                raise _bad(path, 'entry without digest: ' + key)
            entries[key] = {'sha': sha, 'agents': _agent_list(entry.get('agents', []), path), 'next': nxt}
    else:
        for key, sha in raw.items():  # v0: flat {path: sha256}
            if not os.path.isabs(key) or not _is_digest(sha):
                raise _bad(path, 'unrecognised entry ' + str(key))
            entries[key] = {'sha': sha, 'agents': set(), 'next': None, 'v0': True}
    for key in entries:
        candidate = Path(key)
        if not candidate.is_absolute() or ".." in candidate.parts or NAME not in candidate.parent.parts:
            raise _bad(path, "expected an absolute orca-team file path")
    return raw_bytes, entries


def _dump(entries):
    files = {}
    for key in sorted(entries):
        entry = entries[key]
        item = {'sha256': entry['sha'], 'agents': sorted(entry['agents'])}
        if entry.get('next'):
            nxt = entry['next']
            item['next'] = {'sha256': nxt['sha'], 'agents': sorted(nxt['agents']), 'tmp': nxt['tmp']}
        files[key] = item
    return (json.dumps({'version': VERSION, 'files': files}, ensure_ascii=False, indent=2) + '\n').encode(
        'utf-8'
    )


def _public(entries):
    """Comparable form without journal state."""
    return {k: (e['sha'], frozenset(e['agents'])) for k, e in entries.items()}


def _under(path, base):
    parts = Path(path).parts
    want = base.parts + (NAME,)
    return parts[: len(want)] == want


def _reconcile(entries):
    """Settle journal entries left by an interrupted run against the disk.

    -> (settled entries, temp files recorded by the journal). Pure: nothing is modified.
    """
    settled, temps = {}, []
    for key, entry in entries.items():
        nxt = entry.get('next')
        if not nxt:
            settled[key] = entry
            continue
        if nxt['tmp']:
            temps.append((Path(key).with_name(nxt['tmp']), nxt['sha']))
        disk = _disk(key)
        if nxt['sha'] is not None and disk == nxt['sha']:
            settled[key] = {'sha': nxt['sha'], 'agents': set(nxt['agents']), 'next': None}
        elif nxt['sha'] is None and disk is None:
            continue  # deletion that completed
        elif entry['sha'] is None:
            continue  # creation that never completed: the file (if any) was never ours
        else:
            settled[key] = {'sha': entry['sha'], 'agents': set(entry['agents']), 'next': None}
    return settled, temps


# --- planning -----------------------------------------------------------------------------------


def _source_files(source):
    source = Path(source)
    if not source.is_dir():
        raise ValueError('source directory not found: ' + str(source))
    files = {}
    for path in sorted(source.rglob('*')):
        relative = path.relative_to(source)
        if path.is_symlink():
            raise ValueError('symlink in install source: ' + str(path))
        if '__pycache__' in relative.parts or path.suffix in ('.pyc', '.pyo') or not path.is_file():
            continue
        data = path.read_bytes()
        mode = (stat.S_IMODE(path.stat().st_mode) & 0o755) | 0o600
        files[relative] = (data, mode, _digest(data))
    if not files:
        raise ValueError('source contains no files: ' + str(source))
    return files


def _validate(destinations, agents, remove, update):
    if remove and update:
        raise ValueError('remove and update are mutually exclusive')
    if not isinstance(destinations, dict) or not destinations:
        raise ValueError('destinations must be a non-empty {agent: root} mapping')
    lexical, real = {}, {}
    for agent, root in destinations.items():
        if not isinstance(agent, str) or not agent:
            raise ValueError('agent names must be non-empty strings')
        try:
            root = Path(root)
        except TypeError:
            raise ValueError('invalid skills root for ' + agent)
        if not root.is_absolute():
            raise ValueError('skill roots must be absolute: ' + agent)
        lexical[agent] = Path(os.path.abspath(root))
        real[agent] = Path(os.path.realpath(root))
    if agents is None:
        return lexical, real, None
    if isinstance(agents, (str, bytes)) or not hasattr(agents, '__iter__'):
        raise ValueError('agents must be a list of agent names or None')
    wanted = list(agents)
    if not wanted:
        raise ValueError('agents must not be empty (use None for all agents)')
    for agent in wanted:
        if not isinstance(agent, str) or agent not in real:
            raise ValueError('unknown agent: %s (choose from %s)' % (agent, ', '.join(real)))
    return lexical, real, [a for a in real if a in set(wanted)]


def _normalise(entries, lexical, real):
    """Re-key records under the resolved roots and derive v0 ownership from them."""
    result = {}
    for key, entry in entries.items():
        owners, canon = set(entry['agents']), key
        # Resolve only the skills root. Never follow links inside orca-team.
        path = Path(key)
        for parent in path.parents:
            if parent.name != NAME:
                continue
            root = parent.parent
            resolved = root.resolve()
            for agent, target in real.items():
                if root == lexical[agent] or resolved == target:
                    canon = str(target / path.relative_to(root))
                    if entry.get("v0"):
                        owners.add(agent)
            if resolved in real.values():
                break
        if canon in result:
            other = result[canon]
            if other["sha"] != entry["sha"] or other.get("next") or entry.get("next"):
                raise ValueError("conflicting manifest records resolve to " + canon)
            owners.update(other["agents"])
        result[canon] = dict(entry, agents=owners)
    return result


def _boundary(key, real):
    for root in real.values():
        if _under(key, root):
            return root
    return None


def _plan(files, real, entries, selected, remove, update):
    known = set(real)
    explicit = selected is not None
    if remove:
        targets = list(selected or real)
    elif update and not explicit:
        installed = {
            o
            for key, e in entries.items()
            if os.path.lexists(key)
            for o in e['agents']
            if o in known and _under(key, real[o])
        }
        targets = [a for a in real if a in installed]
    else:
        targets = list(selected or real)
    scope = set(targets)
    skipped_default = update and not explicit

    desired = {}
    if not remove:
        for agent in targets:
            for relative, (data, mode, digest) in files.items():
                key = str(real[agent] / NAME / relative)
                item = desired.setdefault(
                    key,
                    {
                        'data': data,
                        'mode': mode,
                        'digest': digest,
                        'agents': set(),
                        'boundary': real[agent],
                    },
                )
                item['agents'].add(agent)

    plan = {
        'ops': [],
        'conflicts': [],
        'entries': {},
        'created': [],
        'updated': [],
        'removed': [],
        'unchanged': [],
        'missing': [],
        'forgotten': [],
        'deferred': [],
        'targets': targets,
        'skipped_agents': [a for a in real if a not in scope],
    }

    def conflict(key, kind, reason):
        plan['conflicts'].append({'path': key, 'kind': kind, 'reason': reason})

    for key in sorted(set(entries) | set(desired)):
        entry = entries.get(key)
        item = desired.get(key)
        owners = set(entry['agents']) if entry else set()
        in_scope = {o for o in owners if o in scope or (not explicit and o not in known)}
        legacy = bool(entry) and not explicit and not owners
        add = item['agents'] if item else set()
        keep = owners - in_scope
        new_owners = keep | add
        boundary = item['boundary'] if item else _boundary(key, real)

        if skipped_default and entry and not item and (not owners or boundary is None):
            # A changed configuration can make the old owner impossible to identify.
            plan["deferred"].append(key)
            plan["entries"][key] = entry
            continue

        if item:  # the file must exist with the new content
            problem = _problem(key, boundary)
            if problem:
                conflict(key, *problem)
                if entry:
                    plan['entries'][key] = entry
                continue
            disk = _disk(key)
            if entry is None:
                if disk is None:
                    plan['ops'].append(
                        {'op': 'create', 'key': key, 'item': item, 'owners': new_owners, 'old': None}
                    )
                    plan['created'].append(key)
                    plan['entries'][key] = {'sha': item['digest'], 'agents': new_owners, 'next': None}
                else:
                    conflict(key, 'user_file', 'exists but is not managed by this installer')
                continue
            if disk is None:
                if skipped_default:
                    plan['missing'].append(key)
                    plan['entries'][key] = entry
                else:
                    plan['ops'].append(
                        {
                            'op': 'create',
                            'key': key,
                            'item': item,
                            'owners': new_owners,
                            'old': entry['sha'],
                        }
                    )
                    plan['created'].append(key)
                    plan['entries'][key] = {'sha': item['digest'], 'agents': new_owners, 'next': None}
            elif disk == item['digest']:
                plan['unchanged'].append(key)
                plan['entries'][key] = {'sha': item['digest'], 'agents': new_owners, 'next': None}
            elif disk == entry['sha']:
                plan['ops'].append(
                    {'op': 'update', 'key': key, 'item': item, 'owners': new_owners, 'old': entry['sha']}
                )
                plan['updated'].append(key)
                plan['entries'][key] = {'sha': item['digest'], 'agents': new_owners, 'next': None}
            else:
                conflict(
                    key,
                    'user_file',
                    'modified since it was installed' if disk != _NOT_FILE else 'is not a regular file',
                )
                plan['entries'][key] = entry
        elif entry and (in_scope or legacy):
            if new_owners:  # another agent still needs the file: release ownership only
                plan['entries'][key] = {'sha': entry['sha'], 'agents': new_owners, 'next': None}
                continue
            problem = _problem(key, boundary)
            if problem:
                conflict(key, *problem)
                plan['entries'][key] = entry
                continue
            disk = _disk(key)
            if disk is None:
                plan['forgotten'].append(key)
            elif disk == entry['sha']:
                plan['ops'].append({'op': 'delete', 'key': key, 'old': entry['sha'], 'boundary': boundary})
                plan['removed'].append(key)
            else:
                conflict(
                    key,
                    'user_file',
                    'modified since it was installed' if disk != _NOT_FILE else 'is not a regular file',
                )
                plan['entries'][key] = entry
        elif entry:
            if skipped_default and owners and not os.path.lexists(key):
                plan['missing'].append(key)  # reported only: an agent that is not installed stays untouched
            plan['entries'][key] = entry
    plan['ops'].sort(key=lambda o: (o['op'] == 'delete', o['key']))
    return plan


def _summary(plan, remove, update, dry_run):
    removed_files = len(plan['removed']) + len(plan['forgotten'])
    return {
        'dry_run': dry_run,
        'action': 'remove' if remove else 'update' if update else 'install',
        'agents': plan['targets'],
        'skipped_agents': plan['skipped_agents'],
        'created': sorted(plan['created']),
        'updated': sorted(plan['updated']),
        'removed': sorted(plan['removed']),
        'unchanged': sorted(plan['unchanged']),
        'missing': sorted(plan['missing']),
        'deferred': sorted(plan['deferred']),
        'forgotten': sorted(plan['forgotten']),
        'conflicts': list(plan['conflicts']),
        'managed_files': len(plan['entries']),
        'removed_files': removed_files,
    }


# --- execution ------------------------------------------------------------------------------------


def _execute(plan, state, original_bytes, base_entries, temps_to_clean, dirty):
    state = Path(state)
    ops = plan['ops']
    final = plan['entries']
    if not ops and not dirty:
        return
    ctx = {
        'state': state,
        'manifest': state / MANIFEST,
        'original': original_bytes,
        'created_dirs': [],
        'journal': False,
    }
    undo = []
    try:
        for directory in _missing_dirs(state):
            os.mkdir(directory)
            ctx['created_dirs'].append(directory)
        for tmp in temps_to_clean:
            _silent_unlink(tmp)
        if ops:
            journal = dict(base_entries)
            for op in ops:
                key = op['key']
                old = base_entries.get(key)
                if op['op'] == 'delete':
                    op['tmp'] = None
                    nxt = {'sha': None, 'agents': set(), 'tmp': None}
                else:
                    op['tmp'] = '.%s.orca-%s.tmp' % (Path(key).name, secrets.token_hex(6))
                    nxt = {'sha': op['item']['digest'], 'agents': set(op['owners']), 'tmp': op['tmp']}
                journal[key] = {
                    'sha': old['sha'] if old else None,
                    'agents': set(old['agents']) if old else set(),
                    'next': nxt,
                }
            _write_manifest(ctx['manifest'], _dump(journal))
            ctx['journal'] = True
            for op in ops:
                _apply(op, undo, ctx)
        _write_manifest(ctx['manifest'], _dump(final))
    except BaseException as exc:
        errors = _rollback(undo, ctx)
        if errors and isinstance(exc, Exception):
            raise RollbackIncomplete(
                'install failed (%s); rollback incomplete: %s; rerun to recover' % (exc, '; '.join(errors))
            ) from exc
        raise
    for op in ops:
        if op['op'] == 'delete':
            _prune(op['key'])


def _apply(op, undo, ctx):
    key, path = op['key'], Path(op['key'])
    if op['op'] == 'delete':
        _guard(path, op['boundary'])
        data, mode = _read(path)
        if _digest(data) != op['old']:
            raise InstallConflict([{'path': key, 'kind': 'user_file', 'reason': 'modified during install'}])
        undo.append(('recreate', path, data, mode))
        _unlink(path)
        return
    item = op['item']
    _guard(path, item['boundary'])
    if op['op'] == 'create':
        if os.path.lexists(path):
            raise InstallConflict([{'path': key, 'kind': 'user_file', 'reason': 'appeared during install'}])
        for directory in _missing_dirs(path.parent):
            os.mkdir(directory)
            undo.append(('rmdir', directory))
        undo.append(('created', path, item['digest']))
    else:
        data, mode = _read(path)
        if _digest(data) not in (op['old'], item['digest']):
            raise InstallConflict([{'path': key, 'kind': 'user_file', 'reason': 'modified during install'}])
        undo.append(('restore', path, data, mode, item['digest']))
    tmp = path.with_name(op['tmp'])
    _stage(tmp, item['data'], item['mode'])
    undo.append(('tmp', tmp))
    _guard(path, item["boundary"])
    if _disk(path) != (None if op["op"] == "create" else _digest(data)):
        raise InstallConflict([{"path": key, "kind": "user_file", "reason": "modified while staging"}])
    _publish(tmp, path)


def _rollback(undo, ctx):
    """Undo in reverse. Returns a list of error strings; empty means fully restored."""
    errors = []
    for step in reversed(undo):
        try:
            kind = step[0]
            if kind == 'tmp':
                _silent_unlink(step[1])
            elif kind == 'created':
                if _disk(step[1]) == step[2]:
                    _unlink(step[1])
            elif kind in ('restore', 'recreate'):
                # Only undo content we actually published. Preserve concurrent edits.
                current = _disk(step[1])
                expected = step[4] if kind == "restore" else None
                if current == _digest(step[2]):
                    continue
                if current != expected:
                    raise OSError("file changed during rollback, preserved")
                _restore(step[1], step[2], step[3])
            elif kind == 'rmdir':
                os.rmdir(step[1])
        except Exception as exc:  # keep undoing the rest
            errors.append('%s %s: %s' % (step[0], step[1], exc))
    if ctx['journal'] and not errors:
        try:
            if ctx['original'] is None:
                _silent_unlink(ctx['manifest'])
            else:
                _write_manifest(ctx['manifest'], ctx['original'])
        except Exception as exc:
            errors.append('manifest: %s' % exc)
    if not errors:
        for directory in reversed(ctx['created_dirs']):
            try:
                os.rmdir(directory)
            except OSError:
                pass
    return errors


def _prune(key):
    """Remove directories emptied by a deletion, never above the orca-team directory."""
    chain = []
    for directory in Path(key).parents:
        chain.append(directory)
        if directory.name == NAME:
            break
    else:
        return
    for directory in chain:
        try:
            os.rmdir(directory)
        except OSError:
            return


# --- public ---------------------------------------------------------------------------------------


def install(
    source,
    destinations,
    state,
    remove=False,
    *,
    agents=None,
    dry_run=False,
    update=False,
    home_boundary=None,
):
    """Install, update or remove the skill. See the module docstring for semantics.

    Returns {'managed_files', 'removed_files', 'dry_run', 'action', 'agents', 'skipped_agents',
    'created', 'updated', 'removed', 'unchanged', 'missing', 'forgotten', 'conflicts'}; the path
    lists hold absolute paths. ``managed_files`` is the manifest size after the operation (all
    agents); ``removed_files`` counts records dropped. Without ``dry_run`` any conflict raises
    InstallConflict (a ValueError) before a single byte is written; with it the conflicts are
    returned in ``conflicts`` ({'path', 'kind': user_file|symlink|blocked, 'reason'}).
    """
    lexical, real, selected = _validate(destinations, agents, remove, update)
    state = Path(state)
    files = None if remove else _source_files(source)
    original_bytes, entries = _load(state)
    entries = _normalise(entries, lexical, real)
    if home_boundary is not None:
        base = Path(home_boundary).resolve()
        if any(base not in Path(key).resolve().parents for key in [*entries, *real.values()]):
            raise ValueError('manifest or destination escapes --home')
    settled, temps = _reconcile(entries)
    plan = _plan(files, real, settled, selected, remove, update)
    result = _summary(plan, remove, update, dry_run)
    if dry_run:
        return result
    if plan['conflicts']:
        raise InstallConflict(plan['conflicts'])
    temps = [
        t
        for t, digest in temps
        if _is_plain_file(t) and not _problem(t, _boundary(str(t), real)) and _disk(t) == digest
    ]
    dirty = any(e.get('v0') or e.get('next') for e in entries.values()) or _public(
        plan['entries']
    ) != _public(settled)
    _execute(plan, state, original_bytes, settled, temps, dirty)
    return result


def _is_plain_file(path):
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False
