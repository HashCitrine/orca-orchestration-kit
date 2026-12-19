"""Local quota observations, atomic state locking, Codex App Server and Orca rate limit adapters."""

import contextlib
import errno
import hashlib
import json
import math
import os
import queue
import subprocess
import tempfile
import threading
import time
from pathlib import Path


AUTOMATIC = ('automatic', 'orca')
DEFAULT_GROUPS = {'codex': ['codex'], 'claude': ['claude']}
AUTOMATIC_EFFORTS = ('low', 'medium', 'high')
EFFORT_ORDER = {'low': 0, 'medium': 1, 'high': 2}
AUTH_ERROR_HINTS = (
    'auth',
    'login',
    'logged out',
    'logged_out',
    'signed out',
    'signed_out',
    'sign in',
    'sign_in',
    'unauthenticated',
    'unauthorized',
    'no account',
    'no_account',
    'credential',
    'token',
)

_LOCK_GUARD = threading.Lock()
_THREAD_LOCKS = {}
_HELD_LOCKS = threading.local()


class _AccountError(ValueError):
    def __init__(self, code, reason):
        super().__init__(reason)
        self.code = code
        self.reason = reason


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _replace_with_retry(src, dst):
    attempts = 20 if os.name == 'nt' else 1
    for idx in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if idx + 1 >= attempts:
                raise
            time.sleep(0.01)


def _read_text_with_retry(path):
    attempts = 20 if os.name == 'nt' else 1
    for idx in range(attempts):
        try:
            return path.read_text(encoding='utf-8')
        except PermissionError:
            if idx + 1 >= attempts:
                raise
            time.sleep(0.01)


def atomic_json(path, value, *, ensure_ascii=False, mode=None):
    """Atomically write JSON to path using a unique temporary file in the same directory."""
    payload = (json.dumps(value, ensure_ascii=ensure_ascii, indent=2) + '\n').encode('utf-8')
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent),
        prefix='.' + target.name + '.',
        suffix='.tmp',
    )
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(payload)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        if mode is not None and os.name == 'posix':
            os.chmod(tmp_name, mode & 0o777)
        _replace_with_retry(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def _acquire_os_lock(file_obj, timeout):
    fd = file_obj.fileno()
    deadline = None if timeout is None else time.monotonic() + timeout
    if os.name == 'nt':
        import msvcrt

        if os.fstat(fd).st_size == 0:
            file_obj.write(b'\0')
            file_obj.flush()
        while True:
            file_obj.seek(0)
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return
            except OSError as exc:
                if deadline is not None and time.monotonic() >= deadline:
                    raise TimeoutError('timed out waiting for lock: ' + str(file_obj.name)) from exc
                time.sleep(0.005)
    else:
        import fcntl

        if deadline is None:
            fcntl.flock(fd, fcntl.LOCK_EX)
            return
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError as exc:
                if time.monotonic() >= deadline:
                    raise TimeoutError('timed out waiting for lock: ' + str(file_obj.name)) from exc
                time.sleep(0.005)
            except OSError as exc:
                if exc.errno in (errno.EACCES, errno.EAGAIN):
                    if time.monotonic() >= deadline:
                        raise TimeoutError('timed out waiting for lock: ' + str(file_obj.name)) from exc
                    time.sleep(0.005)
                else:
                    raise


def _release_os_lock(file_obj):
    fd = file_obj.fileno()
    if os.name == 'nt':
        import msvcrt

        file_obj.seek(0)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)


@contextlib.contextmanager
def locked(state, name='.state.lock', timeout=30.0):
    """Cross-platform (POSIX + Windows) process and thread lock scoped to a state directory."""
    if not isinstance(name, str) or not name or '/' in name or '\\' in name or name in ('.', '..'):
        raise ValueError('invalid lock filename')
    if timeout is not None and (not _is_number(timeout) or timeout < 0):
        raise ValueError('timeout must be None or a non-negative finite number')
    directory = Path(state)
    directory.mkdir(parents=True, exist_ok=True)
    if (directory / name).is_symlink():
        raise ValueError("lock path must not be a symbolic link")
    lock_path = directory.resolve() / name
    key = str(lock_path)
    held = getattr(_HELD_LOCKS, 'paths', None)
    if held is None:
        held = set()
        _HELD_LOCKS.paths = held
    if key in held:
        yield lock_path
        return
    with _LOCK_GUARD:
        tlock = _THREAD_LOCKS.get(key)
        if tlock is None:
            tlock = threading.Lock()
            _THREAD_LOCKS[key] = tlock
    deadline = None if timeout is None else time.monotonic() + timeout
    if deadline is None:
        tlock.acquire()
    else:
        if not tlock.acquire(timeout=max(0.0, deadline - time.monotonic())):
            raise TimeoutError('timed out waiting for lock: ' + str(lock_path))
    file_obj = None
    os_locked = False
    try:
        file_obj = open(lock_path, 'a+b')
        remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
        _acquire_os_lock(file_obj, remaining)
        os_locked = True
        held.add(key)
        yield lock_path
    finally:
        held.discard(key)
        if os_locked and file_obj is not None:
            try:
                _release_os_lock(file_obj)
            except OSError:
                pass
        if file_obj is not None:
            file_obj.close()
        tlock.release()


def _valid_record(row):
    return (
        isinstance(row, dict)
        and all(isinstance(row.get(k), str) and row[k] for k in ("agent", "account", "group", "source"))
        and all(
            _is_number(row.get(k))
            for k in ("window_minutes", "resets_at", "observed_at", "remaining_percent")
        )
        and row["window_minutes"] > 0
        and 0 <= row["remaining_percent"] <= 100
    )


def load(state):
    p = Path(state) / 'usage.json'
    if not p.exists():
        return {'active': {}, 'records': [], 'issues': [], 'account_errors': {}}
    data = json.loads(_read_text_with_retry(p))
    if not isinstance(data, dict):
        raise ValueError('invalid usage state')
    return {
        **data,
        'active': dict(data.get('active', {})) if isinstance(data.get('active', {}), dict) else {},
        'records': [r for r in data.get('records', []) if _valid_record(r)]
        if isinstance(data.get('records', []), list)
        else [],
        'issues': [i for i in data.get('issues', []) if isinstance(i, dict)]
        if isinstance(data.get('issues', []), list)
        else [],
        'account_errors': dict(data.get('account_errors', {}))
        if isinstance(data.get('account_errors', {}), dict)
        else {},
    }


def save(state, data):
    atomic_json(Path(state) / 'usage.json', data)


def policy(config):
    p = {
        'enabled': True,
        'ttl_seconds': 300,
        'conserve_percent': 20,
        'protect_percent': 5,
        'alternatives': {},
    }
    supplied = config.get('usage', {})
    if not isinstance(supplied, dict) or set(supplied) - set(p):
        raise ValueError('invalid usage settings')
    p.update(supplied)
    if type(p['enabled']) is not bool:
        raise ValueError('usage.enabled must be boolean')
    for k in ['ttl_seconds', 'conserve_percent', 'protect_percent']:
        if type(p[k]) not in (int, float) or not math.isfinite(p[k]):
            raise ValueError('invalid usage threshold')
    if not 0 <= p['protect_percent'] < p['conserve_percent'] <= 100 or p['ttl_seconds'] <= 0:
        raise ValueError('invalid usage thresholds')
    if not isinstance(p['alternatives'], dict) or any(
        not isinstance(v, list) or any(not isinstance(x, str) for x in v)
        for v in p['alternatives'].values()
    ):
        raise ValueError('invalid usage alternatives')
    return p


def observe(state, agent, account, group, remaining, minutes, reset, source='manual', now=None):
    now = time.time() if now is None else now
    if (
        not isinstance(agent, str)
        or not agent
        or not isinstance(account, str)
        or not account
        or not isinstance(group, str)
        or not group
        or not _is_number(remaining)
        or not 0 <= remaining <= 100
        or not _is_number(minutes)
        or not float(minutes).is_integer()
        or int(minutes) <= 0
        or not _is_number(reset)
        or not _is_number(now)
        or reset <= now
    ):
        raise ValueError('invalid quota observation')
    minutes_int = int(minutes)
    row = {
        'agent': agent,
        'account': account,
        'group': group,
        'remaining_percent': remaining,
        'window_minutes': minutes_int,
        'resets_at': reset,
        'observed_at': now,
        'source': source,
    }
    with locked(state):
        d = load(state)
        d['active'][agent] = account
        d['account_errors'].pop(agent, None)
        d['records'] = [
            r
            for r in d['records']
            if not (
                r['agent'] == agent
                and r['account'] == account
                and r['group'] == group
                and r['window_minutes'] == minutes_int
                and r['source'] == source
            )
        ] + [row]
        save(state, d)
    return row


def status(state, profile, config, now=None):
    now = time.time() if now is None else now
    p = policy(config)
    if not p['enabled']:
        return {'state': 'disabled', 'windows': []}
    d = load(state)
    agent = profile['agent']
    account = d['active'].get(agent)
    # AGY model groups are never guessed; its profiles must name quota_groups.
    groups = list(profile.get('quota_groups', DEFAULT_GROUPS.get(agent, [])))
    if account is None:
        err = d['account_errors'].get(agent)
        if isinstance(err, dict) and err.get('code'):
            reason_code = err['code']
            reason = err.get('reason') or 'refresh failed; previous account observations not used'
        else:
            reason_code = 'account_unknown'
            reason = 'missing, stale, reset or account unknown'
        return {
            'state': 'unknown',
            'windows': [],
            'complete': False,
            'account': None,
            'issues': [],
            'missing_groups': groups,
            'reason_code': reason_code,
            'reason': reason,
        }
    applicable = set(groups) | {'account'}
    windows = []
    rows = [
        r
        for r in d['records']
        if r.get('agent') == agent and r.get('account') == account and r.get('group') in applicable
    ]
    for key in {(r['group'], r['window_minutes']) for r in rows}:
        eligible = [
            r
            for r in rows
            if (r['group'], r['window_minutes']) == key
            and 0 <= now - r['observed_at'] <= p['ttl_seconds']
            and r['resets_at'] > now
        ]
        if eligible:
            windows.append(min(eligible, key=lambda r: (r['remaining_percent'], -r['observed_at'])))
    covered = {r['group'] for r in windows}
    missing_groups = [g for g in groups if g not in covered]

    applicable_issues = []
    for issue in d['issues']:
        if issue.get('agent') != agent or issue.get('account') != account:
            continue
        obs = issue.get('observed_at')
        if not _is_number(obs) or not (0 <= now - obs <= p['ttl_seconds']):
            continue
        igroup = issue.get('group')
        if igroup is not None and igroup not in applicable:
            continue
        imin = issue.get('window_minutes')
        if (
            igroup is not None
            and imin is not None
            and any(
                w['group'] == igroup and w['window_minutes'] == imin and w['observed_at'] >= obs
                for w in windows
            )
        ):
            continue
        applicable_issues.append(issue)

    if not windows:
        if applicable_issues:
            reason_code = 'incomplete_windows'
            reason = 'partial quota window data missing or invalid'
        else:
            reason_code = 'stale_or_missing'
            reason = 'missing, stale, reset or account unknown'
        return {
            'state': 'unknown',
            'windows': [],
            'complete': False,
            'account': account,
            'issues': applicable_issues,
            'missing_groups': missing_groups,
            'reason_code': reason_code,
            'reason': reason,
        }

    minimum = min(r['remaining_percent'] for r in windows)
    level = (
        'protected'
        if minimum <= p['protect_percent']
        else 'conserve'
        if minimum <= p['conserve_percent']
        else 'normal'
    )
    all_known_windows_fresh = all(
        any((x['group'], x['window_minutes']) == (r['group'], r['window_minutes']) for x in windows)
        for r in rows
    )
    # Missing groups, stale peer windows, or unresolved window errors cannot turn partial data into spare quota.
    complete = (not missing_groups) and all_known_windows_fresh and (not applicable_issues)
    result = {
        'state': level,
        'remaining_percent': minimum,
        'windows': windows,
        'complete': complete,
        'account': account,
        'issues': applicable_issues,
        'missing_groups': missing_groups,
    }
    if level == 'normal' and not complete:
        result['state'] = 'unknown'
        if applicable_issues:
            result['reason_code'] = 'incomplete_windows'
            result['reason'] = 'partial quota window data missing or invalid; cannot confirm spare capacity'
        elif missing_groups:
            result['reason_code'] = 'missing_groups'
            result['reason'] = 'missing quota group(s): ' + ', '.join(missing_groups)
        else:
            result['reason_code'] = 'stale_peer_window'
            result['reason'] = 'some quota windows are stale or reset; cannot confirm spare capacity'
    elif level == 'protected':
        result['reason_code'] = 'quota_protected' if complete else 'quota_protected_incomplete'
        if not complete:
            result['reason'] = 'confirmed quota reserve protection preserved despite incomplete window data'
    elif level == 'conserve':
        result['reason_code'] = 'quota_conserve' if complete else 'quota_conserve_incomplete'
        if not complete:
            result['reason'] = 'confirmed low quota preserved despite incomplete window data'
    else:
        result['reason_code'] = 'ok'
    return result


def codex_read(executable):
    process = subprocess.Popen(
        [executable, 'app-server', '--stdio'],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding='utf-8',
        bufsize=1,
    )
    messages = queue.Queue()

    def reader():
        for line in process.stdout:
            try:
                messages.put(json.loads(line))
            except ValueError:
                pass
        messages.put(None)

    threading.Thread(target=reader, daemon=True).start()

    def send(v):
        process.stdin.write(json.dumps(v) + '\n')
        process.stdin.flush()

    def request(i, method, params=None):
        send({'id': i, 'method': method, **({'params': params} if params is not None else {})})
        deadline = time.monotonic() + 15
        while True:
            try:
                v = messages.get(timeout=max(0.01, deadline - time.monotonic()))
            except queue.Empty:
                raise ValueError('Codex usage request timed out') from None
            if v is None:
                raise ValueError('Codex usage connection closed')
            if not isinstance(v, dict):
                raise ValueError('Invalid Codex usage response')
            if v.get('id') == i:
                if 'error' in v:
                    raise ValueError('Codex usage request unsupported or unauthorized')
                if not isinstance(v.get('result'), dict):
                    raise ValueError('Invalid Codex usage result')
                return v['result']
            if time.monotonic() > deadline:
                raise ValueError('Codex usage request timed out')

    try:
        request(
            1, 'initialize', {'clientInfo': {'name': 'orca_quota', 'version': '1.0'}, 'capabilities': {}}
        )
        send({'method': 'initialized'})
        a = request(2, 'account/read', {'refreshToken': False}).get('account')
        if not isinstance(a, dict) or not (a.get('id') or a.get('accountId') or a.get('email')):
            raise ValueError('Codex account identity unavailable')
        identity = hashlib.sha256(
            str(a.get('id') or a.get('accountId') or a['email']).encode()
        ).hexdigest()[:24]
        limits = request(3, 'account/rateLimits/read')
        b = request(4, 'account/read', {'refreshToken': False}).get('account')
        if a != b:
            raise ValueError('Codex account changed during refresh')
        return identity, limits
    finally:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        process.stdin.close()
        process.stdout.close()


def _classify_provider_error(status_val, error_val):
    text = (str(status_val or '') + ' ' + str(error_val or '')).lower()
    if any(hint in text for hint in AUTH_ERROR_HINTS):
        return (
            'auth_required',
            'account authentication or login required; previous account observations not used',
        )
    return (
        'provider_unavailable',
        'provider quota unavailable; previous account observations not used',
    )


def _classify_codex_error(exc):
    text = str(exc).lower()
    if 'changed during refresh' in text:
        return (
            'account_changed',
            'Codex account changed during refresh; previous account observations not used',
        )
    if 'account identity unavailable' in text or 'unauthorized' in text or 'unauthenticated' in text:
        return (
            'auth_required',
            'account authentication or login required; previous account observations not used',
        )
    return ('refresh_failed', 'refresh failed; previous account observations not used')


def _safe_account_suffix(raw_id):
    if not isinstance(raw_id, str) or not raw_id.strip():
        return None
    cleaned = raw_id.strip()
    return hashlib.sha256(cleaned.encode('utf-8')).hexdigest()[:16]


def _make_issue(
    agent, account, group, window_minutes, window_name, field, code, reason, observed_at, source
):
    return {
        'agent': agent,
        'account': account,
        'group': group,
        'window_minutes': window_minutes,
        'window': window_name,
        'field': field,
        'code': code,
        'reason': reason,
        'observed_at': observed_at,
        'source': source,
    }


def _extract_positive_int(raw):
    if _is_number(raw) and float(raw).is_integer() and int(raw) > 0:
        return int(raw)
    return None


def _parse_window(
    agent, account, group, window, observed_at, source, minutes_key, reset_scale, window_name=None
):
    valid_group = group.strip() if isinstance(group, str) and group.strip() else None
    if not isinstance(window, dict):
        return None, _make_issue(
            agent,
            account,
            valid_group,
            None,
            window_name,
            'window',
            'invalid_window',
            'window entry is not an object',
            observed_at,
            source,
        )
    minutes = _extract_positive_int(window.get(minutes_key))
    if valid_group is None:
        return None, _make_issue(
            agent,
            account,
            None,
            minutes,
            window_name,
            'group',
            'missing_group',
            'quota group is missing or invalid',
            observed_at,
            source,
        )
    raw_minutes = window.get(minutes_key)
    if raw_minutes is None:
        return None, _make_issue(
            agent,
            account,
            valid_group,
            None,
            window_name,
            minutes_key,
            'missing_window_minutes',
            minutes_key + ' is null or missing',
            observed_at,
            source,
        )
    if minutes is None:
        return None, _make_issue(
            agent,
            account,
            valid_group,
            None,
            window_name,
            minutes_key,
            'invalid_window_minutes',
            minutes_key + ' must be a positive integer',
            observed_at,
            source,
        )
    raw_used = window.get('usedPercent')
    if raw_used is None:
        return None, _make_issue(
            agent,
            account,
            valid_group,
            minutes,
            window_name,
            'usedPercent',
            'missing_used_percent',
            'usedPercent is null or missing',
            observed_at,
            source,
        )
    if not _is_number(raw_used) or not 0 <= float(raw_used) <= 100:
        return None, _make_issue(
            agent,
            account,
            valid_group,
            minutes,
            window_name,
            'usedPercent',
            'invalid_used_percent',
            'usedPercent must be a finite number between 0 and 100',
            observed_at,
            source,
        )
    raw_reset = window.get('resetsAt')
    if raw_reset is None:
        return None, _make_issue(
            agent,
            account,
            valid_group,
            minutes,
            window_name,
            'resetsAt',
            'missing_reset',
            'resetsAt is null or missing',
            observed_at,
            source,
        )
    if not _is_number(raw_reset) or float(raw_reset) <= 0:
        return None, _make_issue(
            agent,
            account,
            valid_group,
            minutes,
            window_name,
            'resetsAt',
            'invalid_reset',
            'resetsAt must be a positive finite timestamp',
            observed_at,
            source,
        )
    used = float(raw_used)
    reset = float(raw_reset) / reset_scale
    if not math.isfinite(reset):
        return None, _make_issue(
            agent,
            account,
            valid_group,
            minutes,
            window_name,
            'resetsAt',
            'invalid_reset',
            'resetsAt must be a positive finite timestamp',
            observed_at,
            source,
        )
    return {
        'agent': agent,
        'account': account,
        'group': valid_group,
        'remaining_percent': 100 - used,
        'window_minutes': minutes,
        'resets_at': reset,
        'observed_at': observed_at,
        'source': source,
    }, None


def orca_window(agent, account, group, window, updated):
    record, issue = _parse_window(agent, account, group, window, updated, 'orca', 'windowMinutes', 1000.0)
    if issue is not None:
        raise ValueError(issue['reason'])
    return record


def orca_parse(payload, agent):
    """Parse an Orca account list payload for one agent, separating account failures from window errors."""
    if not isinstance(payload, dict) or payload.get('ok') is False:
        raise _AccountError(
            'invalid_response', 'invalid Orca quota response; previous account observations not used'
        )
    result = payload.get('result')
    if not isinstance(result, dict):
        raise _AccountError(
            'invalid_response', 'invalid Orca quota response; previous account observations not used'
        )
    limits = result.get('rateLimits')
    if not isinstance(limits, dict):
        raise _AccountError(
            'invalid_response', 'invalid Orca quota response; previous account observations not used'
        )

    if agent == 'grok':
        entry = limits.get('grok')
    elif agent == 'claude':
        entry = limits.get('claude')
    elif agent == 'agy':
        entry = limits.get('antigravity')
    else:
        raise _AccountError('adapter_unavailable', 'automatic adapter unavailable; use manual input')

    if not isinstance(entry, dict):
        raise _AccountError(
            'provider_unavailable', 'provider quota unavailable; previous account observations not used'
        )
    if entry.get('status') != 'ok' or entry.get('error'):
        code, reason = _classify_provider_error(entry.get('status'), entry.get('error'))
        raise _AccountError(code, reason)

    raw_updated = entry.get('updatedAt')
    if not _is_number(raw_updated) or float(raw_updated) <= 0:
        raise _AccountError(
            'invalid_response', 'invalid provider updatedAt; previous account observations not used'
        )
    updated = float(raw_updated) / 1000.0
    if not math.isfinite(updated):
        raise _AccountError(
            'invalid_response', 'invalid provider updatedAt; previous account observations not used'
        )

    records = []
    issues = []
    if agent == 'grok':
        grok_info = result.get('grok') if isinstance(result.get('grok'), dict) else {}
        suffix = _safe_account_suffix(grok_info.get('activeAccountId'))
        account = 'orca:grok:' + suffix if suffix else 'orca:grok'
        for slot in ('session', 'weekly'):
            w = entry.get(slot)
            if w is None:
                continue
            rec, err = _parse_window(
                agent, account, 'grok', w, updated, 'orca', 'windowMinutes', 1000.0, window_name=slot
            )
            if rec is not None:
                records.append(rec)
            elif err is not None:
                issues.append(err)
    elif agent == 'claude':
        claude_info = result.get('claude') if isinstance(result.get('claude'), dict) else {}
        active = _safe_account_suffix(claude_info.get('activeAccountId')) or 'system'
        target = limits.get('claudeTarget') if isinstance(limits.get('claudeTarget'), dict) else {}
        runtime = target.get('runtime') or 'host'
        if runtime not in ('host', 'wsl', 'local'):
            runtime = _safe_account_suffix(runtime) or 'unknown'
        account = 'orca:' + str(active) + ':' + str(runtime)
        slots = [
            ('claude', 'session', entry.get('session')),
            ('claude', 'weekly', entry.get('weekly')),
            ('claude-fable', 'fableWeekly', entry.get('fableWeekly')),
        ]
        for group, slot, w in slots:
            if w is None:
                continue
            rec, err = _parse_window(
                agent, account, group, w, updated, 'orca', 'windowMinutes', 1000.0, window_name=slot
            )
            if rec is not None:
                records.append(rec)
            elif err is not None:
                issues.append(err)
    else:
        agy_info = result.get('antigravity') if isinstance(result.get('antigravity'), dict) else {}
        suffix = _safe_account_suffix(agy_info.get('activeAccountId'))
        account = 'orca:antigravity:' + suffix if suffix else 'orca:antigravity'
        buckets = entry.get('buckets')
        if not isinstance(buckets, list):
            raise _AccountError(
                'invalid_response', 'invalid antigravity buckets; previous account observations not used'
            )
        for b in buckets:
            group = b.get('group') if isinstance(b, dict) else None
            rec, err = _parse_window(
                agent, account, group, b, updated, 'orca', 'windowMinutes', 1000.0, window_name=None
            )
            if rec is not None:
                records.append(rec)
            elif err is not None:
                issues.append(err)
    return account, records, issues


def orca_records(payload, agent):
    account, records, _ = orca_parse(payload, agent)
    return account, records


def codex_parse(account, response, now=None):
    """Parse a Codex rateLimits response, separating valid windows from per-window errors."""
    if not isinstance(response, dict):
        raise _AccountError(
            'invalid_response', 'invalid Codex quota response; previous account observations not used'
        )
    now = time.time() if now is None else now
    buckets = response.get('rateLimitsByLimitId')
    if not isinstance(buckets, dict) or not buckets:
        single = response.get('rateLimits')
        buckets = {single.get('limitId') or 'codex': single} if isinstance(single, dict) else {}
    records = []
    issues = []
    for group, bucket in buckets.items():
        valid_group = group.strip() if isinstance(group, str) and group.strip() else None
        if not isinstance(bucket, dict):
            issues.append(
                _make_issue(
                    'codex',
                    account,
                    valid_group,
                    None,
                    None,
                    'bucket',
                    'invalid_window',
                    'Codex bucket entry is not an object',
                    now,
                    'automatic',
                )
            )
            continue
        if valid_group is None:
            issues.append(
                _make_issue(
                    'codex',
                    account,
                    None,
                    None,
                    None,
                    'group',
                    'missing_group',
                    'Codex limit group is missing or invalid',
                    now,
                    'automatic',
                )
            )
            continue
        for slot in ('primary', 'secondary'):
            w = bucket.get(slot)
            if w is None:
                continue
            rec, err = _parse_window(
                'codex',
                account,
                valid_group,
                w,
                now,
                'automatic',
                'windowDurationMins',
                1.0,
                window_name=slot,
            )
            if rec is not None:
                records.append(rec)
            elif err is not None:
                issues.append(err)
    return records, issues


def _begin_refresh(state, agent):
    # Reserve ordering before IPC so a slow response can't replace a newer account.
    with locked(state):
        data = load(state)
        counters = data.setdefault("refresh_generations", {})
        counters[agent] = counters.get(agent, 0) + 1
        save(state, data)
        return counters[agent]


def _commit_refresh(state, agent, account, records, issues, generation):
    with locked(state):
        d = load(state)
        if d.get('refresh_generations', {}).get(agent) != generation:
            return False
        d['active'][agent] = account
        d['account_errors'].pop(agent, None)
        d['records'] = [
            r for r in d['records'] if not (r.get('agent') == agent and r.get('source') in AUTOMATIC)
        ] + records
        d['issues'] = [
            i for i in d['issues'] if not (i.get('agent') == agent and i.get('source') in AUTOMATIC)
        ] + issues
        save(state, d)
        return True


def _commit_account_error(state, agent, code, reason, generation):
    with locked(state):
        d = load(state)
        if d.get('refresh_generations', {}).get(agent) != generation:
            return False
        d['active'].pop(agent, None)
        d['issues'] = [
            i for i in d['issues'] if not (i.get('agent') == agent and i.get('source') in AUTOMATIC)
        ]
        d['account_errors'][agent] = {
            'agent': agent,
            'code': code,
            'reason': reason,
            'observed_at': time.time(),
        }
        save(state, d)
        return True


def refresh(state, config, agent='codex', orca_reader=None):
    if agent not in ('codex', 'claude', 'agy', 'grok', 'opencode', 'pi', 'omp'):
        return {
            'status': 'unknown',
            'agent': agent,
            'reason_code': 'adapter_unavailable',
            'reason': 'automatic adapter unavailable; use manual input',
            'windows': [],
            'issues': [],
        }
    if agent in ('opencode', 'pi', 'omp'):
        return {
            'status': 'unknown',
            'agent': agent,
            'reason_code': 'adapter_unavailable',
            'reason': 'automatic adapter unavailable; use manual input',
            'windows': [],
            'issues': [],
        }
    generation = _begin_refresh(state, agent)
    superseded = {
        "status": "unknown",
        "agent": agent,
        "windows": [],
        "complete": False,
        "reason_code": "superseded",
        "reason": "a newer refresh has started",
    }
    try:
        # Run external CLI / IPC reads and parsing outside the state lock.
        if agent != 'codex':
            if orca_reader is None:
                raise _AccountError(
                    'refresh_failed', 'Orca reader unavailable; previous account observations not used'
                )
            payload = orca_reader()
            account, records, issues = orca_parse(payload, agent)
            source = 'orca'
        else:
            try:
                account, response = codex_read(config.get('executables', {}).get('codex', 'codex'))
            except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
                code, reason = _classify_codex_error(exc)
                raise _AccountError(code, reason) from None
            records, issues = codex_parse(account, response)
            source = 'automatic'

        if not _commit_refresh(state, agent, account, records, issues, generation):
            return superseded

        if records and not issues:
            return {
                'status': 'updated',
                'agent': agent,
                'account': account,
                'source': source,
                'windows': records,
                'issues': [],
                'complete': True,
                'reason_code': 'ok',
            }
        if records and issues:
            return {
                'status': 'partial',
                'agent': agent,
                'account': account,
                'source': source,
                'windows': records,
                'issues': issues,
                'complete': False,
                'reason_code': 'partial_window_errors',
                'reason': 'some quota windows had missing or invalid fields; valid limits preserved and incomplete groups withheld from spare capacity',
            }
        if issues:
            return {
                'status': 'unknown',
                'agent': agent,
                'account': account,
                'source': source,
                'windows': [],
                'issues': issues,
                'complete': False,
                'reason_code': 'window_errors_only',
                'reason': 'all reported quota windows had missing or invalid fields; no spare capacity confirmed',
            }
        return {
            'status': 'unknown',
            'agent': agent,
            'account': account,
            'source': source,
            'windows': [],
            'issues': [],
            'complete': False,
            'reason_code': 'no_windows',
            'reason': 'provider reported no quota windows',
        }
    except _AccountError as exc:
        # Identity may have changed; never reuse an old account after refresh failure.
        if not _commit_account_error(state, agent, exc.code, exc.reason, generation):
            return superseded
        return {
            'status': 'unknown',
            'agent': agent,
            'account': None,
            'windows': [],
            'issues': [],
            'complete': False,
            'reason_code': exc.code,
            'reason': exc.reason,
        }
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        reason = 'refresh failed; previous account observations not used'
        if not _commit_account_error(state, agent, 'refresh_failed', reason, generation):
            return superseded
        return {
            'status': 'unknown',
            'agent': agent,
            'account': None,
            'windows': [],
            'issues': [],
            'complete': False,
            'reason_code': 'refresh_failed',
            'reason': reason,
        }


def select(base, config, state, task_type, resolve, compare_effort=True):
    if base.get('status') != 'ready':
        return base
    p = policy(config)
    q = status(state, base, config)
    base = {**base, 'usage': q, 'baseline_profile': base['profile']}
    if q['state'] not in ('conserve', 'protected'):
        return base
    if not base.get('explicit'):
        for name in p['alternatives'].get(task_type, []):
            alternative = resolve(name)
            if alternative.get('status') != 'ready':
                continue
            # Always enforce the alternative's own automatic effort ceiling (low|medium|high),
            # even when the baseline profile has effort_mode == 'none'.
            if (
                alternative.get('effort_mode') != 'none'
                and alternative.get('effort') not in AUTOMATIC_EFFORTS
            ):
                continue
            fixed = alternative.get('effort_mode') == 'none' or base.get('effort_mode') == 'none'
            if (
                compare_effort
                and not fixed
                and task_type != 'simple'
                and EFFORT_ORDER.get(alternative.get('effort'), -1)
                < EFFORT_ORDER.get(base.get('effort'), 99)
            ):
                continue
            other = status(state, alternative, config)
            old = {(w['agent'], w['account'], w['group']) for w in q['windows']}
            new = {(w['agent'], w['account'], w['group']) for w in other['windows']}
            if other['state'] == 'normal' and not old.intersection(new):
                return {
                    **alternative,
                    'explicit': False,
                    'upgrades': base['upgrades'],
                    'usage': other,
                    'baseline_profile': base['profile'],
                    'usage_reason': 'quality-approved alternative with confirmed separate quota',
                }
    if q['state'] == 'protected':
        message = 'quota reserve protected; select another profile or wait for reset'
        blocked = {
            **base,
            'status': 'blocked',
            'launch_args': [],
            'reason': message,
            'blocked_reason': 'quota_protected',
            'usage_reason': message,
        }
        if 'reason' in base and base['reason'] != message:
            blocked['route_reason'] = base['reason']
        return blocked
    return {
        **base,
        'usage_reason': 'low quota; no confirmed quality-approved alternative; retaining profile',
    }
