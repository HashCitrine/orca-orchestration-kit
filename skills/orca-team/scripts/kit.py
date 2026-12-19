#!/usr/bin/env python3
"""Portable, conservative installer for Orca team skills (Python 3.9+)."""

import argparse
from datetime import datetime, timezone
from contextlib import nullcontext
from uuid import uuid4
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time

if __package__:
    from . import decision_models, installer, model_catalog, usage
else:
    import decision_models, installer, model_catalog, usage

VERSION = "1.1.0"

NAME = 'orca-team'
AGENTS = ('codex', 'claude', 'agy', 'grok', 'opencode', 'pi', 'omp')
AGENT_IDS = {'agy': 'antigravity'}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_json(path, default):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else default


def write_json(path, value):
    usage.atomic_json(path, value)


def _is_user_home(home):
    try:
        return home.resolve() == Path.home().resolve()
    except RuntimeError:
        # A headless Windows process may have no USERPROFILE.
        return False


def home_env(home, env=None):
    if env is not None:
        return env
    return os.environ if _is_user_home(home) else {}


def roots(home, config, env=None):
    env = home_env(home, env)
    config_home = Path(env.get("XDG_CONFIG_HOME") or home / ".config").expanduser()
    if platform.system() == "Windows" and env.get("APPDATA"):
        config_home = Path(env["APPDATA"]).expanduser()
    values = {
        "codex": Path(env.get("CODEX_HOME") or home / ".codex").expanduser() / "skills",
        "claude": claude_settings_path(home, env).parent / "skills",
        "agy": home / ".gemini/config/skills",
        "grok": Path(env.get("GROK_HOME") or home / ".grok").expanduser() / "skills",
        "opencode": Path(env.get("OPENCODE_CONFIG_DIR") or config_home / "opencode").expanduser()
        / "skills",
        "pi": Path(env.get("PI_CODING_AGENT_DIR") or home / ".pi/agent").expanduser() / "skills",
        "omp": home / ".agents/skills",
    }
    # Orca can link its account-specific Codex skills directory to the canonical one.
    canonical = home / ".codex/skills"
    if values["codex"].is_symlink() and values["codex"].resolve() == canonical:
        values["codex"] = canonical
    for key, value in config.get("skill_roots", {}).items():
        if key not in values:
            raise ValueError("unknown skill root: " + key)
        values[key] = Path(value).expanduser()
    for key, path in values.items():
        if not path.is_absolute() or ".." in path.parts:
            raise ValueError(f"skill_roots.{key} must be an absolute path without '..'")
        if not _is_user_home(home) and home.resolve() not in path.resolve().parents:
            raise ValueError(f"skill_roots.{key} escapes --home")
    return values


def orca_command(system=None, env=None):
    env = os.environ if env is None else env
    system = platform.system() if system is None else system
    if env.get('ORCA_CLI_COMMAND'):
        return env['ORCA_CLI_COMMAND']
    if env.get('ORCA_DEV_REPO_ROOT'):
        return 'orca-dev'
    return 'orca-ide' if system == 'Linux' else 'orca'


def safe_path(path):
    return not any(p.is_symlink() for p in [path, *path.parents])


def claude_settings_path(home, env=None):
    env = home_env(home, env)
    base = Path(env['CLAUDE_CONFIG_DIR']).expanduser() if env.get('CLAUDE_CONFIG_DIR') else home / '.claude'
    if not base.is_absolute() or '..' in base.parts:
        raise ValueError('CLAUDE_CONFIG_DIR must be an absolute directory')
    return base / 'settings.json'


def orca_data_root(home, system=None, env=None):
    env = home_env(home, env)
    system = platform.system() if system is None else system
    if system == 'Darwin':
        return home / 'Library/Application Support/orca'
    if system == 'Windows':
        return Path(env['APPDATA']) / 'orca' if env.get('APPDATA') else home / 'AppData/Roaming/orca'
    return Path(env['XDG_CONFIG_HOME']) / 'orca' if env.get('XDG_CONFIG_HOME') else home / '.config/orca'


def orca_claude_args(home, system=None, env=None):
    # Read-only: Orca owns this file. Unknown layouts yield None instead of an error.
    found = []
    for path in sorted(orca_data_root(home, system, env).glob('profiles/*/orca-data.json')):
        try:
            value = json.loads(path.read_text(encoding='utf-8'))['settings']['agentDefaultArgs']['claude']
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if isinstance(value, str):
            found.append(value)
    return found or None


def claude_readiness(home, system=None, env=None):
    args = orca_claude_args(home, system, env)
    settings = claude_settings_path(home, env)
    try:
        accepted = read_json(settings, {}).get('skipDangerousModePermissionPrompt') is True
    except (OSError, ValueError, AttributeError):
        accepted = False
    if args is None:
        return {
            'status': 'unknown',
            'reason': 'Orca agent arguments not found; verify with a small worker task',
        }
    bypass = any('--dangerously-skip-permissions' in a or 'bypassPermissions' in a for a in args)
    if bypass and not accepted:
        return {
            'status': 'needs_claude_setup',
            'bypass_requested': bypass,
            'reason': 'Claude waits on the bypass-permissions confirmation screen',
            'action': 'run: python3 kit.py claude-setup',
        }
    return {'status': 'ready', 'bypass_requested': bypass, 'bypass_confirmation_skipped': accepted}


def claude_setup(home, env=None):
    path = claude_settings_path(home, env)
    if not safe_path(path):
        raise ValueError('symlink conflict: ' + str(path))
    original = path.read_bytes() if path.exists() else None
    settings = json.loads(original.decode('utf-8')) if original is not None else {}
    if not isinstance(settings, dict):
        raise ValueError('Claude settings must be a JSON object: ' + str(path))
    if settings.get('skipDangerousModePermissionPrompt') is True:
        return {'changed': False, 'settings': str(path)}
    backup = None
    if original is not None:
        backup = path.with_name(
            path.name + '.orca-team-backup-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        )
        with os.fdopen(os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as output:
            output.write(original)
    settings['skipDangerousModePermissionPrompt'] = True
    write_json(path, settings)
    return {
        'changed': True,
        'settings': str(path),
        'backup': str(backup) if backup else None,
        'revert': 'delete skipDangerousModePermissionPrompt from the settings file',
    }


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
    lock = nullcontext() if dry_run else usage.locked(state)
    with lock:
        return installer.install(
            source,
            destinations,
            state,
            remove,
            agents=agents,
            dry_run=dry_run,
            update=update,
            home_boundary=home_boundary,
        )


def probe(command):
    executable = shutil.which(command)
    if not executable:
        return {'available': False}
    try:
        p = subprocess.run(
            [executable, '--help'],
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=15,
            shell=False,
        )
        return {
            'available': True,
            'path': executable,
            'help_ok': p.returncode == 0,
            'binary_mtime_ns': Path(executable).stat().st_mtime_ns,
            'binary_size': Path(executable).stat().st_size,
            'interface_hash': digest(p.stdout.encode()),
        }
    except (OSError, subprocess.TimeoutExpired):
        return {'available': True, 'path': executable, 'help_ok': False}


def runtime_check(config):
    try:
        connected = orca_read(config, "status")["result"]["runtime"]["reachable"] is True
    except (ValueError, KeyError, TypeError):
        connected = False
    binding = "unknown"
    handle = os.environ.get("ORCA_TERMINAL_HANDLE")
    if connected and handle:
        try:
            data = orca_read(config, "terminal", "list")["result"]
            match = next((t for t in data["terminals"] if t["handle"] == handle), None)
            if match:
                binding = (
                    "bound" if match.get("connected") and not match.get("orphaned") else "disconnected"
                )
            elif not data.get("truncated"):
                binding = "not_found"
        except (KeyError, TypeError, ValueError):
            pass
    return {"orca_connected": connected, "coordinator_terminal": binding}


def doctor(home, config, state):
    commands = {'orca': orca_command(), **{agent: agent for agent in AGENTS}}
    commands.update(config.get('executables', {}))
    observations = {k: probe(v) for k, v in commands.items()}
    claude_worker = claude_readiness(home)
    fingerprint = digest(
        json.dumps(
            {'config': config, 'tools': observations, 'claude_worker': claude_worker}, sort_keys=True
        ).encode()
    )
    previous = read_json(state / 'capabilities.json', {})
    runtime = (
        runtime_check(config)
        if observations.get('orca', {}).get("help_ok")
        else {"orca_connected": False, "coordinator_terminal": "unknown"}
    )
    report = {
        'platform': platform.system(),
        'tools': observations,
        'runtime': runtime,
        'version': VERSION,
        'changed': previous.get('fingerprint') != fingerprint,
        'fingerprint': fingerprint,
        'models': config.get('models', {}),
        'model_verification': 'setup and local worker receipt required',
        'claude_worker': claude_worker,
        'skill_roots': {k: str(v) for k, v in roots(home, config).items()},
    }
    write_json(state / 'capabilities.json', report)
    return report


def routing_defaults():
    return read_json(Path(__file__).with_name("routing.json"), {})


PROFILE_FIELDS = {
    'agent',
    'model',
    'effort',
    'effort_mode',
    'fallback',
    'upgrade',
    'quota_groups',
    'require_quota',
}
EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max', 'ultra')


def validate_profile(name, p):
    """Validate one profile's own fields without resolving cross-profile references."""
    if not isinstance(p, dict) or set(p) - PROFILE_FIELDS:
        raise ValueError('invalid profile: ' + name)
    if p.get('agent') not in AGENTS or not isinstance(p.get('model'), str) or not p['model'].strip():
        raise ValueError('profile requires agent and model: ' + name)
    if p.get('effort_mode') not in ('flag', 'embedded', 'none'):
        raise ValueError('invalid effort or effort_mode: ' + name)
    if p['effort_mode'] == 'none':
        if p.get('effort') != 'default':
            raise ValueError('effort_mode none requires effort default: ' + name)
    elif p.get('effort') not in EFFORTS:
        raise ValueError('invalid effort or effort_mode: ' + name)
    if p['effort_mode'] == 'embedded' and not p['model'].endswith('-' + p['effort']):
        raise ValueError('embedded effort conflicts with model: ' + name)
    if p['agent'] == 'opencode' and p['effort_mode'] != 'none':
        raise ValueError('opencode profiles require effort_mode none: ' + name)
    if p['effort_mode'] == 'none' and p['agent'] != 'opencode':
        raise ValueError('effort_mode none is only for opencode: ' + name)
    if p['agent'] in ('pi', 'omp') and p['effort_mode'] != 'flag':
        raise ValueError(p['agent'] + ' profiles require effort_mode flag: ' + name)
    if 'quota_groups' in p and (
        not isinstance(p['quota_groups'], list)
        or any(not isinstance(g, str) or not g for g in p['quota_groups'])
    ):
        raise ValueError('invalid quota_groups')
    if 'require_quota' in p and (
        not isinstance(p['require_quota'], bool) or (p['require_quota'] and not p.get('quota_groups'))
    ):
        raise ValueError('require_quota needs quota_groups: ' + name)
    for edge in ('fallback', 'upgrade'):
        if edge in p and p[edge] is not None and (not isinstance(p[edge], str) or not p[edge].strip()):
            raise ValueError('invalid ' + edge + ' profile: ' + name)


def routing_config(config):
    default = routing_defaults()
    if not isinstance(config.get('profiles', {}), dict) or not isinstance(config.get('routes', {}), dict):
        raise ValueError('profiles and routes must be objects')
    profiles = dict(default['profiles'])
    # Override whole profiles to avoid retaining a different model's effort encoding.
    profiles.update(config.get('profiles', {}))
    routes = dict(default['routes'])
    routes.update(config.get('routes', {}))
    for name, p in profiles.items():
        validate_profile(name, p)
    for name, p in profiles.items():
        for edge in ('fallback', 'upgrade'):
            if p.get(edge) and p[edge] not in profiles:
                raise ValueError('unknown ' + edge + ' profile: ' + name)
    for task, name in routes.items():
        if not isinstance(name, str) or name not in profiles:
            raise ValueError(f'routes.{task} must name one known profile, e.g. "standard"')
    for edge in ('fallback', 'upgrade'):
        for start in profiles:
            seen = set()
            current = start
            while current:
                if current in seen:
                    raise ValueError(edge + ' cycle: ' + start)
                seen.add(current)
                current = profiles.get(current, {}).get(edge)
    candidate_config(config, profiles, routes)
    return profiles, routes


def candidate_config(config, profiles, routes):
    supplied = config.get('candidates', {})
    if not isinstance(supplied, dict):
        raise ValueError('candidates must be an object')
    candidates = dict(routing_defaults().get('candidates', {}))
    candidates.update(supplied)
    for task, names in candidates.items():
        if (
            task not in routes
            or not isinstance(names, list)
            or not names
            or any(not isinstance(n, str) or n not in profiles for n in names)
        ):
            raise ValueError('invalid candidate profiles: ' + str(task))
    return candidates


def candidate_names(config, task_type, complexity='normal'):
    profiles, routes = routing_config(config)
    if task_type not in routes:
        raise ValueError('unknown task type')
    baseline = 'deep' if complexity == 'complex' and task_type != 'review' else routes[task_type]
    names = candidate_config(config, profiles, routes).get(task_type, [])
    return list(dict.fromkeys([baseline] + names))


def route_candidates(config, state, task_type, complexity='normal', implementation_agent=None):
    profiles, _ = routing_config(config)
    rows = []
    for name in candidate_names(config, task_type, complexity):
        p = profiles[name]
        checked = route_base(
            config, state, task_type, complexity, profile=name, implementation_agent=implementation_agent
        )
        detail = profile_details(name, p, state, config)
        quota = usage.status(state, p, config)
        reasons = [r['reason'] for r in checked.get('rejected', [])]
        if not automatic_effort_ok(p):
            reasons.append('automatic effort exceeds high')
        if quota['state'] == 'protected':
            reasons.append('quota reserve protected')
        gate = quota_gate(config, state, p)
        if gate:
            reasons.append(gate)
        rows.append(
            {
                'profile': name,
                **p,
                'verified_efforts': verified_efforts(config, state, p),
                'status': 'blocked' if reasons else checked['status'],
                'verification_status': 'ready' if detail['verification'] == 'verified' else 'blocked',
                'verification': detail['verification'],
                'catalog': detail['catalog'],
                'usage': quota,
                'excluded_reasons': reasons,
                'review_independence': None
                if task_type != 'review' or implementation_agent is None
                else p['agent'] != implementation_agent,
            }
        )
    return {
        'task_type': task_type,
        'complexity': complexity,
        'baseline_profile': rows[0]['profile'],
        'candidates': rows,
    }


def select_candidate(
    config, state, task_type, name, reason, complexity='normal', implementation_agent=None, effort=None
):
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError('--selection-reason required')
    names = candidate_names(config, task_type, complexity)
    if name not in names:
        raise ValueError('profile is not approved for task type')
    profiles, _ = routing_config(config)
    if effort is not None and (
        effort not in ('low', 'medium', 'high') or profiles[name]['effort_mode'] != 'flag'
    ):
        raise ValueError('coordinator effort must be low|medium|high on a flag-effort profile')

    def resolve(n):
        # Only the chosen profile takes the coordinator effort; alternatives keep their own verified effort.
        chosen = effort if n == name else None
        result = route_base(
            config,
            state,
            task_type,
            complexity,
            profile=n,
            effort=chosen,
            implementation_agent=implementation_agent,
        )
        if not automatic_effort_ok({**profiles[n], **({'effort': chosen} if chosen else {})}):
            return {
                **result,
                'status': 'blocked',
                'launch_args': [],
                'reason': 'automatic effort exceeds high',
            }
        gate = quota_gate(config, state, profiles[n]) if result.get('status') == 'ready' else None
        if gate:
            return {**result, 'status': 'blocked', 'launch_args': [], 'reason': gate}
        return {**result, 'explicit': False}

    base = resolve(name)
    # These candidates are task-approved; cross-provider effort is not a quality ranking.
    alternatives = [n for n in names if n != name]
    if task_type == 'review' and implementation_agent:
        alternatives.sort(key=lambda n: profiles[n]['agent'] == implementation_agent)
    policy = {**config, 'usage': {**config.get('usage', {}), 'alternatives': {task_type: alternatives}}}
    result = usage.select(base, policy, state, task_type, resolve, compare_effort=False)
    return {
        **result,
        'selected_profile': name,
        'selected_effort': effort,
        'selection_reason': reason.strip(),
    }


def quota_gate(config, state, p):
    # Some models (e.g. Fable) exist only on some plans; unreported quota means unavailable for automatic choice.
    # Disabling threshold enforcement must not disable plan/allowance verification.
    if not p.get('require_quota'):
        return None
    q = usage.status(state, p, config)
    covered = {w['group'] for w in q.get('windows', [])}
    missing = [g for g in p['quota_groups'] if g not in covered]
    return 'required quota not reported for this account: ' + ','.join(missing) if missing else None


def automatic_effort_ok(p):
    return p.get('effort_mode') == 'none' or p.get('effort') in ('low', 'medium', 'high')


def verified_efforts(config, state, p):
    efforts = ("low", "medium", "high") if p["effort_mode"] == "flag" else (p["effort"],)
    evidence = load_object(state / "model-evidence.json")
    identity = tool_identity(p["agent"], config)
    catalog = load_object(state / model_catalog.FILE)
    found = []
    for effort in efforts:
        candidate = {**p, "effort": effort}
        info = model_catalog.lookup(catalog, candidate)
        if (
            not model_catalog.exclusion(info)
            and verification_status(candidate, evidence, identity, info) == "verified"
        ):
            found.append(effort)
    return found


def profile_key(p):
    return '|'.join(p[k] for k in ('agent', 'model', 'effort', 'effort_mode'))


def tool_identity(agent, config):
    executable = shutil.which(config.get('executables', {}).get(agent, agent))
    if not executable:
        return None
    stat = Path(executable).stat()
    return {'path': executable, 'mtime_ns': stat.st_mtime_ns, 'size': stat.st_size}


def _verification_reason(p, evidence, config, catalog):
    info = model_catalog.lookup(catalog, p)
    mismatch = model_catalog.exclusion(info)
    if mismatch:
        return mismatch
    status = verification_status(p, evidence, tool_identity(p["agent"], config), info)
    if status != "verified":
        return "smoke-test evidence: " + status
    return None


def _resolve_explicit(profiles, baseline, profile, agent, model, effort, config, evidence, catalog):
    """Resolve the requested model before applying effort. Keep that model's quota policy."""
    selected = profile or baseline
    p = profiles[selected]
    if profile and ((agent and agent != p["agent"]) or (model and model != p["model"])):
        raise ValueError("--profile conflicts with the requested agent or model")
    if model and not profile:
        matches = [
            (n, row)
            for n, row in profiles.items()
            if row["model"] == model and (not agent or row["agent"] == agent)
        ]
        if not agent and len({row["agent"] for n, row in matches}) > 1:
            raise ValueError("multiple tools provide this model, specify --agent")
        if not matches:
            return None, None
        # For flag tools, an explicit effort wins. Without it prefer the task's
        # usual effort if verified, then the configured profile default.
        matches.sort(key=lambda pair: (pair[1]["effort"] != (effort or p["effort"]), pair[0] != selected))
        selected, p = matches[0]
        if (
            not effort
            and p["agent"] in ("pi", "omp")
            and profiles[baseline]["effort"] in ("low", "medium", "high")
        ):
            candidate = {**p, "effort": profiles[baseline]["effort"]}
            if not _verification_reason(candidate, evidence, config, catalog):
                effort = candidate["effort"]
    if effort:
        if p["effort_mode"] == "none":
            return None, None
        p = {**p, "effort": effort}
    validate_profile(selected, p)
    return selected, p


def _prior_upgrade(prior, profiles, failure, settled, task_type):
    if not isinstance(prior, dict) or not prior:
        return None
    previous = prior.get("profile")
    if not isinstance(previous, str) or previous not in profiles:
        return None
    if (
        failure != "quality"
        or not settled
        or prior.get("status") != "ready"
        or type(prior.get("upgrades")) is not int
        or prior["upgrades"] != 0
        or prior.get("explicit") is not False
        or prior.get("task_type", task_type) != task_type
    ):
        return None
    original = profiles[previous]
    if any(prior.get(k) != original[k] for k in ("agent", "model", "effort_mode")):
        return None
    if prior.get("effort") != original["effort"] and prior.get("effort") != prior.get("selected_effort"):
        return None
    if prior.get("launch_args") != launch_args({**original, "effort": prior.get("effort")}):
        return None
    return original.get("upgrade")


def launch_args(p):
    argv = ["--agent", AGENT_IDS.get(p["agent"], p["agent"]), "--model", p["model"]]
    if p["effort_mode"] == "flag":
        argv.extend(["--effort", p["effort"]])
    return argv


def _ready_result(name, p, task_type, complexity, rejected, explicit, upgraded, implementation_agent):
    argv = launch_args(p)
    return {
        'status': 'ready',
        'profile': name,
        **p,
        'launch_args': argv,
        'reason': task_type + '/' + complexity,
        'rejected': rejected,
        'explicit': explicit,
        'upgrades': 1 if upgraded else 0,
        'actual_model': 'unverified until launch receipt/provider response',
        'review_independence': None
        if task_type != 'review' or implementation_agent is None
        else p['agent'] != implementation_agent,
    }


def _blocked(reason, explicit=False):
    return {'status': 'blocked', 'reason': reason, 'rejected': [], 'explicit': explicit, 'upgrades': 0}


def route_base(
    config,
    state,
    task_type,
    complexity="normal",
    profile=None,
    model=None,
    effort=None,
    agent=None,
    prior=None,
    failure=None,
    settled=False,
    implementation_agent=None,
):
    profiles, routes = routing_config(config)
    if task_type not in routes or (profile is not None and profile not in profiles):
        raise ValueError("unknown task type/profile")
    explicit = any(v is not None for v in (profile, model, effort, agent))
    if any(v is not None and not v.strip() for v in (profile, model, effort, agent)):
        raise ValueError("explicit profile, agent, model and effort must be nonempty")
    names = candidate_names(config, task_type, complexity)
    baseline = names[0]
    catalog = load_object(state / model_catalog.FILE)
    evidence = load_object(state / "model-evidence.json")
    tool_request = agent is not None and profile is None and model is None
    automatic = not explicit or tool_request
    choices = []
    missing = None
    if prior is not None:
        upgrade = _prior_upgrade(prior, profiles, failure, settled, task_type)
        if not upgrade or explicit:
            return _blocked(
                "upgrade requires a complete, settled quality failure and one approved upgrade", explicit
            )
        choices = [(upgrade, profiles[upgrade])]
    elif failure or settled:
        return _blocked("missing prior route", explicit)
    elif tool_request:
        for name in names:
            p = profiles[name]
            if p["agent"] != agent:
                continue
            if effort:
                if p["effort_mode"] == "none" or (p["effort_mode"] == "embedded" and p["effort"] != effort):
                    continue
                p = {**p, "effort": effort}
                validate_profile(name, p)
            choices.append((name, p))
        if not choices:
            return _blocked("no approved compatible profile for agent: " + agent, True)
    elif explicit:
        name, p = _resolve_explicit(
            profiles, baseline, profile, agent, model, effort, config, evidence, catalog
        )
        if p is None:
            return _blocked("no compatible profile for the requested model or effort", True)
        choices = [(name, p)]
    else:
        missing = model_catalog.exclusion(model_catalog.lookup(catalog, profiles[baseline]))
        if missing:
            # Only approved profiles may replace a model absent from the local catalog.
            alternatives = names[1:]
            if task_type == "review" and implementation_agent:
                alternatives.sort(key=lambda n: profiles[n]["agent"] == implementation_agent)
            choices = [(n, profiles[n]) for n in [baseline, *alternatives]]
        else:
            name = baseline
            while name:
                choices.append((name, profiles[name]))
                name = profiles[name].get("fallback")

    rejected = []
    for name, p in choices:
        reason = None
        if automatic and not effort and not automatic_effort_ok(p):
            reason = "automatic effort exceeds high"
        reason = reason or _verification_reason(p, evidence, config, catalog)
        if not reason and automatic:
            reason = quota_gate(config, state, p)
        if reason:
            rejected.append({"profile": name, "reason": reason})
            continue
        result = _ready_result(
            name, p, task_type, complexity, rejected, explicit, prior is not None, implementation_agent
        )
        result["task_type"] = task_type
        if len(choices) > 1 and (tool_request or not explicit and missing):
            result["eligible_alternatives"] = [n for n, row in choices if n != name]
        return result
    return {**_blocked("no verified compatible profile", explicit), "rejected": rejected, "launch_args": []}


def route(
    config,
    state,
    task_type,
    complexity="normal",
    profile=None,
    model=None,
    effort=None,
    agent=None,
    prior=None,
    failure=None,
    settled=False,
    implementation_agent=None,
):
    base = route_base(
        config,
        state,
        task_type,
        complexity,
        profile,
        model,
        effort,
        agent,
        prior,
        failure,
        settled,
        implementation_agent,
    )
    if prior is not None:
        # A settled quality upgrade cannot be redirected back to the original model by quota policy.
        return usage.select(
            base, config, state, task_type, lambda _: _blocked("no substitution on upgrade")
        )
    other_names = base.pop("eligible_alternatives", None)
    tool_request = agent is not None and profile is None and model is None

    def alternative(name):
        result = route_base(
            config,
            state,
            task_type,
            complexity,
            profile=name,
            effort=effort if tool_request else None,
            implementation_agent=implementation_agent,
        )
        if result.get("status") == "ready":
            gate = quota_gate(config, state, result)
            if gate or not automatic_effort_ok(result):
                return _blocked(gate or "automatic effort exceeds high")
        return {**result, "explicit": False}

    if other_names is not None:
        policy = {**config, "usage": {**config.get("usage", {}), "alternatives": {task_type: other_names}}}
        selected = usage.select(
            {**base, "explicit": False}, policy, state, task_type, alternative, compare_effort=False
        )
        return {**selected, "explicit": tool_request}
    return usage.select(base, config, state, task_type, alternative)


def orca_read(config, *args):
    executable = config.get('executables', {}).get('orca', orca_command())
    scope = [] if args[:2] == ("account", "list") else ["--environment", "local"]
    try:
        result = subprocess.run(
            [executable, *args, *scope, '--json'],
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=20,
            shell=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError('Orca 연결 실패: 앱 실행과 CLI 경로를 확인하세요.') from None
    try:
        payload = json.loads(result.stdout)
    except ValueError:
        raise ValueError('Orca 응답 형식을 확인할 수 없습니다.') from None
    if result.returncode or not isinstance(payload, dict) or payload.get('ok') is not True:
        raise ValueError('Orca 요청 실패: 런타임 연결·권한·명령 지원 여부를 확인하세요.')
    return payload


def parse_time(value):
    if not isinstance(value, str):
        raise ValueError("expected ISO timestamp")
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def verification_status(p, evidence, identity, catalog=None):
    if not identity:
        return "executable_missing"
    record = evidence.get(profile_key(p))
    if not isinstance(record, dict) or not record.get("dispatch_id"):
        return "missing"
    if record.get("identity") != identity:
        return "changed"
    if record.get("resolved_model") and (catalog or {}).get("resolved_model") not in (
        None,
        record["resolved_model"],
    ):
        return "alias_changed"
    try:
        age = (datetime.now(timezone.utc) - parse_time(record.get("verified_at"))).total_seconds()
    except (ValueError, OverflowError):
        return "invalid"
    return "verified" if 0 <= age <= 7 * 86400 else "expired"


def load_object(path):
    data = read_json(path, {})
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return data


def catalog_status(state, profile):
    return model_catalog.lookup(load_object(state / model_catalog.FILE), profile)


def profile_details(name, p, state, config):
    discovery = catalog_status(state, p)
    verified = verification_status(
        p, load_object(state / "model-evidence.json"), tool_identity(p["agent"], config), discovery
    )
    limits = usage.status(state, p, config)
    gate = quota_gate(config, state, p)
    if limits["state"] == "protected":
        status, reason = "protected", "한도 보호 중입니다. 재설정 시각을 확인하세요."
    elif discovery["status"] == "not_installed":
        status, reason = "not_installed", "Orca에서 도구 설치와 로컬 연결을 확인하세요."
    elif model_catalog.exclusion(discovery):
        status, reason = (
            discovery["status"],
            "모델이나 effort가 현재 목록에 없습니다. 같은 도구의 다른 후보를 확인하세요.",
        )
    elif gate:
        status, reason = "quota_unknown", gate
    elif verified != "verified":
        status, reason = "blocked", verified
    else:
        status, reason = "ready", "verified"
    return {
        "profile": name,
        **p,
        "catalog": discovery,
        "verification": verified,
        "verified_efforts": verified_efforts(config, state, p),
        "usage": limits,
        "status": status,
        "reason": reason,
        "automatic_effort": automatic_effort_ok(p),
    }


def models(config, state, agent=None, refresh=False):
    agents = (agent,) if agent else AGENTS
    profiles, _ = routing_config(config)
    path = state / model_catalog.FILE
    if refresh:
        observations = model_catalog.discover(config, agents, orca_read, AGENT_IDS)
        with usage.locked(state):
            data = load_object(path)
            data.update(observations)
            write_json(path, data)
    else:
        data = load_object(path)
    return {
        "version": VERSION,
        "max_age_seconds": model_catalog.CACHE_SECONDS,
        "agents": {a: data.get(a, {"sources": []}) for a in agents},
        "profiles": {
            name: profile_details(name, p, state, config)
            for name, p in profiles.items()
            if p["agent"] in agents
        },
    }


def observe_setup(state, agent, identity):
    path = state / "setup-observations.json"
    key = uuid4().hex
    with usage.locked(state):
        history = load_object(path)
        rows = history.get(agent, [])
        if not isinstance(rows, list):
            raise ValueError("invalid setup-observations.json history")
        row = {"id": key, "observed_at": datetime.now(timezone.utc).isoformat(), "identity": identity}
        history[agent] = [*rows[-63:], row]
        write_json(path, history)
    return key


def matching_observation(state, agent, identity, started, requested):
    rows = load_object(state / "setup-observations.json").get(agent, [])
    for row in reversed(rows):
        if requested and row["id"] != requested:
            continue
        if parse_time(row["observed_at"]) <= started:
            return row["id"] if row["identity"] == identity else None
    if requested:
        return None
    # v0 clients wrote one snapshot containing identities for all tools.
    legacy = load_object(state / "setup-observation.json")
    if legacy.get("identities", {}).get(agent) == identity and parse_time(legacy["observed_at"]) <= started:
        return "legacy"
    return None


def setup(home, config, state, agent, effort=None, profile=None):
    profiles, _ = routing_config(config)
    if profile and (profile not in profiles or profiles[profile]["agent"] != agent):
        raise ValueError("--profile must belong to --agent")
    if effort and (not profile or profiles[profile]["effort_mode"] != "flag"):
        raise ValueError("setup --effort requires a flag-based --profile")
    cli = probe(config.get("executables", {}).get(agent, agent))
    installed = (roots(home, config)[agent] / NAME / "SKILL.md").is_file()
    checks = {
        "python": sys.version.split()[0],
        "git": bool(shutil.which("git")),
        **runtime_check(config),
        "agent_cli": bool(cli.get("available") and cli.get("help_ok")),
        "skill_installed": installed,
    }
    claude = claude_readiness(home) if agent == "claude" else None
    needs_claude = claude and claude["status"] == "needs_claude_setup"
    key = observe_setup(state, agent, tool_identity(agent, config))
    # Orca's local worker.createdAt is rounded down to seconds. A verification
    # launch must be demonstrably later than the full-precision observation.
    earliest_start = int(time.time()) + 1
    details = {}
    for name, p in profiles.items():
        if p["agent"] != agent or (profile and name != profile):
            continue
        if effort:
            p = {**p, "effort": effort}
            validate_profile(name, p)
        row = details[name] = profile_details(name, p, state, config)
        if needs_claude:
            row.update(status="needs_claude_setup", reason=claude["reason"])
        elif (
            row["status"] == "blocked"
            and checks["agent_cli"]
            and checks["orca_connected"]
            and installed
            and row["verification"] != "executable_missing"
            and (automatic_effort_ok(p) or effort)
        ):
            row["bootstrap_args"] = launch_args(p)
            row["bootstrap_task"] = (
                "현재 작업 공간의 최상위 파일 이름 하나만 확인해 보고하세요. 변경, 외부 전송, 하위 작업은 금지합니다."
            )
            row["verify_args"] = [
                "verify-profile",
                "--profile",
                name,
                "--dispatch",
                "<dispatchId>",
                "--observation-id",
                key,
            ]
            if effort:
                row["verify_args"].extend(["--effort", effort])
    candidates = {name: ("ready" if r["status"] == "ready" else "blocked") for name, r in details.items()}
    steps = []
    if not checks["git"]:
        steps.append("Git을 설치하고 git --version을 확인하세요.")
    if not checks["orca_connected"]:
        steps.append("Orca 앱을 실행하고 로컬 CLI 연결을 확인하세요.")
    if checks["coordinator_terminal"] != "bound":
        steps.append("대상 Orca 작업 공간에서 조정자 터미널과 작업 경로를 확인하세요.")
    if not checks["agent_cli"]:
        steps.append(agent + " CLI 설치와 로그인을 확인하세요.")
    if needs_claude:
        steps.append("Claude의 권한 확인 화면을 직접 검토하세요. 설정 변경은 사용자가 결정합니다.")
    if not installed:
        steps.append("저장소에서 python3 kit.py install --agent " + agent + " 를 실행하세요.")
    if not candidates:
        steps.append(
            "기본 프로필이 없습니다. models refresh --agent "
            + agent
            + " 로 목록을 확인하고 로컬 프로필을 추가하세요."
        )
    elif "ready" in candidates.values():
        steps.insert(0, "사용 가능한 프로필을 먼저 사용하세요. 나머지는 선택 사항입니다.")
    for name, row in details.items():
        if row["status"] in (
            "protected",
            "quota_unknown",
            "missing",
            "unsupported_effort",
            "not_installed",
        ):
            steps.append(name + " — " + row["reason"])
        elif "bootstrap_args" in row:
            steps.append(name + " — 읽기 전용 시험 후 verify_args로 성공한 Dispatch를 등록하세요.")
    if any("bootstrap_args" in row for row in details.values()):
        remaining = earliest_start - time.time()
        if 0 < remaining <= 1:
            time.sleep(remaining)
    return {
        "agent": agent,
        "checks": checks,
        "profiles": candidates,
        "profile_details": details,
        "claude_worker": claude,
        "observation_id": key,
        "next_steps": steps,
        "authentication": "로그인 상태는 미확인입니다. CLI 설치와 모델 목록만으로 인증을 판단할 수 없습니다.",
        "prompt": "orca-team 스킬을 읽고 "
        + agent
        + "로 읽기 전용 작업을 준비해줘. 사용량을 갱신하고 setup 결과를 확인해줘. "
        "검증이 필요한 경우에만 bootstrap_args로 작은 읽기 전용 시험을 하고 성공한 Dispatch를 verify-profile로 등록해줘. "
        "완료 보고 처리와 작업자 회수까지 진행해줘.",
    }


def verify_profile(config, state, name, dispatch_id, effort=None, observation_id=None):
    if os.environ.get('ORCA_ENVIRONMENT') or os.environ.get('ORCA_PAIRING_CODE'):
        raise ValueError('원격 Orca 환경의 검증 등록은 지원하지 않습니다.')
    profiles, _ = routing_config(config)
    if name not in profiles:
        raise ValueError('알 수 없는 프로필입니다.')
    p = dict(profiles[name])
    if effort is not None:
        if p['effort_mode'] != 'flag':
            raise ValueError('flag 방식 프로필에만 --effort를 사용할 수 있습니다.')
        p['effort'] = effort
        validate_profile(name, p)
    # Query the live runtime, never accept caller-provided completion JSON.
    payload = orca_read(config, 'orchestration', 'worker-show', '--dispatch', dispatch_id, '--full')
    try:
        result = payload['result']
        dispatch = result['dispatch']
        worker = result['worker']
        if dispatch['id'] != dispatch_id or worker['dispatchId'] != dispatch_id:
            raise ValueError('Dispatch ID 불일치')
        if dispatch['hostScope']['kind'] != 'local':
            raise ValueError('로컬 검증만 지원합니다.')
        if dispatch['status'] != 'completed' or worker['state'] != 'succeeded':
            raise ValueError('성공한 완료 작업만 등록할 수 있습니다.')
        effective = worker['startOptions']['launch']['effective']
        expected_agent = AGENT_IDS.get(p['agent'], p['agent'])
        expected_effort = p['effort'] if p['effort_mode'] == 'flag' else None
        if (effective['agent'], effective['model'], effective.get('effort')) != (
            expected_agent,
            p['model'],
            expected_effort,
        ):
            raise ValueError('실제 도구·모델·effort가 프로필과 다릅니다.')
        completed = parse_time(dispatch['completedAt'])
        started = parse_time(worker['createdAt'])
        age = (datetime.now(timezone.utc) - completed).total_seconds()
        if not 0 <= age <= 7 * 86400 or completed < started:
            raise ValueError('완료 시각이 유효하지 않거나 7일이 지났습니다.')
        identity = tool_identity(p['agent'], config)
        observed = matching_observation(state, p["agent"], identity, started, observation_id)
        if not identity or not observed or identity["mtime_ns"] / 1e9 > started.timestamp():
            raise ValueError(
                '작업 전 setup 기록과 현재 실행 파일이 일치해야 합니다. setup 후 새 검증 작업을 실행하세요.'
            )
    except (KeyError, TypeError, AttributeError):
        raise ValueError('검증 필드 또는 작업 전 setup 기록이 없습니다. 등록하지 않았습니다.') from None
    record = {
        'verified_at': completed.isoformat(),
        'identity': identity,
        'dispatch_id': dispatch_id,
        'source': 'Orca worker-show: succeeded + launch.effective',
        'actual_model': effective['model'],
        'actual_effort': p['effort'] if p['effort_mode'] == 'flag' else None,
        'runtime_id': payload.get('_meta', {}).get('runtimeId'),
    }
    record["observation_id"] = observed
    discovery = catalog_status(state, p)
    if discovery.get("resolved_model"):
        record["resolved_model"] = discovery["resolved_model"]
    path = state / "model-evidence.json"
    key = profile_key(p)
    with usage.locked(state):
        evidence = load_object(path)
        previous = evidence.get(key, {})
        if previous.get("dispatch_id") == dispatch_id:
            changed = False
        elif previous and parse_time(previous["verified_at"]) > completed:
            raise ValueError("A newer verification already exists for this model and effort")
        else:
            evidence[key] = record
            write_json(path, evidence)
            changed = True
    return {
        'status': 'verified',
        'profile': name,
        'changed': changed,
        'verified_at': record['verified_at'],
        'dispatch_id': dispatch_id,
        'next_step': '조정자가 완료 메시지를 처리하고 작업자를 회수하세요.',
    }


def parser():
    root = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    root.add_argument("--version", action="version", version=VERSION)
    root.add_argument("--home", type=Path, help="isolated installation home for tests")
    root.add_argument("--json", action="store_true")
    commands = root.add_subparsers(dest="command", required=True)

    def command(name, help_text):
        p = commands.add_parser(name, help=help_text, description=help_text, allow_abbrev=False)
        p.add_argument("--home", type=Path, default=argparse.SUPPRESS, help="isolated installation home")
        p.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
        return p

    for name, description in (
        ("install", "Install selected tools or all seven"),
        ("update", "Update managed installations already on disk"),
        ("uninstall", "Remove only managed files"),
    ):
        p = command(name, description)
        p.add_argument("--agent", choices=AGENTS, action="append", help="repeat to select several tools")
        p.add_argument(
            "--dry-run", action="store_true", help="preview changes and conflicts without writing"
        )
    command("doctor", "Inspect local tools, Orca, and coordinator terminal binding")
    command("claude-setup", "Opt in to skipping the Claude bypass confirmation screen")
    p = command("setup", "Check prerequisites and record a pre-launch observation")
    p.add_argument("--agent", choices=AGENTS, required=True)
    p.add_argument("--profile")
    p.add_argument("--effort", choices=EFFORTS)
    p = command("verify-profile", "Register a completed local worker receipt")
    p.add_argument("--profile", required=True)
    p.add_argument("--dispatch", required=True)
    p.add_argument("--effort", choices=EFFORTS)
    p.add_argument("--observation-id")
    p = command("models", "Refresh explicitly or inspect saved model and effort catalogs")
    p.add_argument("action", choices=("refresh", "list"))
    p.add_argument("--agent", choices=AGENTS)
    p = command("usage", "Inspect or update quota windows")
    p.add_argument("action", choices=("refresh", "show", "set"))
    p.add_argument("--agent", choices=AGENTS)
    p.add_argument("--account", help="local non-personal account label for manual input")
    p.add_argument("--group")
    p.add_argument("--remaining", type=float)
    p.add_argument("--window-minutes", type=int)
    p.add_argument("--resets-at", type=float, help="Unix timestamp in seconds")
    p = command("route", "Read-only local selection. Does not launch a worker.")
    p.add_argument(
        "--task-type",
        required=True,
        choices=("simple", "implementation", "test", "design", "debug", "review"),
    )
    p.add_argument("--complexity", choices=("normal", "complex"), default="normal")
    p.add_argument("--profile")
    p.add_argument("--candidates", action="store_true", help="list task-approved choices")
    p.add_argument("--select-profile", help="coordinator choice from task-approved candidates")
    p.add_argument("--selection-reason")
    p.add_argument("--model")
    p.add_argument("--effort", choices=EFFORTS)
    p.add_argument("--agent", choices=AGENTS)
    p.add_argument("--prior", type=Path, help="previous route JSON for a quality-failure upgrade")
    p.add_argument("--failure", choices=("quality", "auth", "network", "installation"))
    p.add_argument("--settled", action="store_true")
    p.add_argument("--implementation-agent", choices=AGENTS)
    p.add_argument("--implementation-model", help="observed implementation model ID")
    p.add_argument("--implementation-provider", help="observed provider ID, when known")
    return root


def usage_command(args, config, state):
    if args.action == "refresh":
        cached = None
        error = None

        def orca_limits():
            nonlocal cached, error
            if error:
                raise ValueError(error)
            if cached is None:
                try:
                    cached = orca_read(config, "account", "list")
                except ValueError as exc:
                    error = str(exc) or "account lookup failed"
                    raise
            return cached

        agents = [args.agent] if args.agent else AGENTS
        rows = [usage.refresh(state, config, a, orca_limits) for a in agents]
        return rows[0] if args.agent else {"status": "refreshed", "agents": rows}
    if args.action == "show":
        profiles, _ = routing_config(config)
        return {
            "profiles": {
                name: usage.status(state, p, config)
                for name, p in profiles.items()
                if not args.agent or args.agent == p["agent"]
            }
        }
    if (
        not args.agent
        or not args.account
        or not args.group
        or None in (args.remaining, args.window_minutes, args.resets_at)
    ):
        raise ValueError("set requires --agent --account --group --remaining --window-minutes --resets-at")
    return usage.observe(
        state, args.agent, args.account, args.group, args.remaining, args.window_minutes, args.resets_at
    )


def route_command(args, config, state):
    if args.selection_reason and not args.select_profile:
        raise ValueError("--selection-reason requires --select-profile")
    if args.candidates or args.select_profile:
        if (
            (args.candidates and args.select_profile)
            or any((args.profile, args.model, args.agent, args.prior, args.failure, args.settled))
            or (args.candidates and args.effort)
        ):
            raise ValueError("candidate modes cannot combine with explicit overrides or upgrades")
        if args.candidates:
            result = route_candidates(
                config, state, args.task_type, args.complexity, args.implementation_agent
            )
        else:
            result = select_candidate(
                config,
                state,
                args.task_type,
                args.select_profile,
                args.selection_reason,
                args.complexity,
                args.implementation_agent,
                args.effort,
            )
    else:
        prior = load_object(args.prior) if args.prior else None
        if args.prior and (not prior or any((args.agent, args.profile, args.model, args.effort))):
            raise ValueError("--prior requires a complete previous route and cannot combine with overrides")
        if not args.prior and (args.failure or args.settled):
            raise ValueError("--prior is required for an upgrade")
        result = route(
            config,
            state,
            args.task_type,
            args.complexity,
            args.profile,
            args.model,
            args.effort,
            args.agent,
            prior,
            args.failure,
            args.settled,
            args.implementation_agent,
        )
    for row in result.get("candidates", [result]):
        if row.get("agent"):
            row["catalog"] = catalog_status(state, row)
            if args.task_type == "review":
                row["independence"] = review_independence(row, args)
    return result


def review_independence(row, args):
    model = row["catalog"].get("resolved_model") or row["model"]
    if row.get("effort_mode") == "embedded" and model == row["model"]:
        model = model.removesuffix("-" + row["effort"])
    providers = {"claude": "anthropic", "codex": "openai", "grok": "xai"}
    provider = providers.get(row["agent"])
    if row["agent"] in ("omp", "opencode", "pi") and "/" in model:
        provider, model = model.split("/", 1)
    elif row["agent"] == "claude" and model in ("sonnet", "opus", "fable", "haiku"):
        model = None
    implementation = args.implementation_model
    other_provider = args.implementation_provider or providers.get(args.implementation_agent)
    if implementation and "/" in implementation:
        prefix, implementation = implementation.split("/", 1)
        other_provider = args.implementation_provider or prefix
    if args.implementation_agent == "claude" and implementation in ("sonnet", "opus", "fable", "haiku"):
        implementation = None
    if args.implementation_agent == "agy" and implementation == row.get("model"):
        implementation = model

    def distinct(left, right):
        return left != right if left and right else None

    return {
        "tool": distinct(row["agent"], args.implementation_agent),
        "provider": distinct(provider, other_provider),
        "model": distinct(model, implementation),
    }


def run_command(args, config, home, state):
    if args.command in ("install", "update", "uninstall"):
        source = Path(__file__).resolve().parents[1]
        if args.command != "uninstall" and not (
            (source / "SKILL.md").is_file() and (source.parents[1] / "kit.py").is_file()
        ):
            raise ValueError("install/update must run from repository root kit.py")
        return install(
            source,
            roots(home, config),
            state,
            args.command == "uninstall",
            agents=args.agent,
            dry_run=args.dry_run,
            update=args.command == "update",
            home_boundary=home if args.home else None,
        )
    if args.command == "claude-setup":
        with usage.locked(state):
            return claude_setup(home)
    if args.command == "doctor":
        return doctor(home, config, state)
    if args.command == "models":
        return models(config, state, args.agent, args.action == "refresh")
    if args.command == "setup":
        return setup(home, config, state, args.agent, args.effort, args.profile)
    if args.command == "verify-profile":
        return verify_profile(config, state, args.profile, args.dispatch, args.effort, args.observation_id)
    if args.command == "route":
        return route_command(args, config, state)
    return usage_command(args, config, state)


def validate_config(config, command):
    if command in ("install", "update", "uninstall", "claude-setup"):
        roots_config = config.get("skill_roots", {})
        if command != "claude-setup" and (
            not isinstance(roots_config, dict)
            or any(not isinstance(v, str) or not v.strip() for v in roots_config.values())
        ):
            raise ValueError("skill_roots must map tool names to absolute directories")
        return
    if not isinstance(config, dict) or set(config) - {
        'executables',
        'skill_roots',
        'models',
        'efforts',
        'max_workers',
        'profiles',
        'routes',
        'candidates',
        'usage',
        'decision',
    }:
        raise ValueError('unsupported configuration keys')
    decision_models.validate(config.get('decision', {}))
    max_workers = config.get('max_workers')
    if max_workers is not None and (type(max_workers) is not int or max_workers < 1):
        raise ValueError('max_workers must be null (automatic) or a positive integer')
    for section in ('executables', 'skill_roots', 'models', 'efforts'):
        values = config.get(section, {})
        if not isinstance(values, dict) or any(
            not isinstance(v, str) or not v.strip() for v in values.values()
        ):
            raise ValueError(section + ' must map names to nonempty strings')
        allowed = set(AGENTS) | ({'orca'} if section == 'executables' else set())
        if set(values) - allowed:
            raise ValueError('unknown agent in ' + section)
    for agent in config.get('efforts', {}):
        if agent not in config.get('models', {}):
            raise ValueError('effort requires an explicit model')
    if command == 'doctor':
        return
    profiles, _ = routing_config(config)
    usage_policy = usage.policy(config)
    if any(name not in profiles for names in usage_policy['alternatives'].values() for name in names):
        raise ValueError('unknown usage alternative profile')


def print_models(report):
    for agent, item in report["agents"].items():
        print(f"{agent}  {item.get('observed_at', '조회 기록 없음')}")
        for source in item["sources"]:
            print(f"  {source['name']}  {source['status']}  {len(source.get('models', []))}개")
        profiles = [p for p in report["profiles"].values() if p["agent"] == agent]
        for row in profiles:
            print(
                "  ",
                row["profile"],
                row["model"],
                row["effort"],
                "·",
                row["catalog"]["status"],
                "·",
                row["verification"],
                "·",
                row["usage"]["state"],
            )
        if not profiles:
            print("   로컬 프로필이 필요합니다. --json으로 도구가 보고한 selector와 effort를 확인하세요.")


def main():
    # Redirected JSON and Korean paths must be portable across Windows code pages.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and not stream.isatty():
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    args = parser().parse_args()
    try:
        home = (args.home or Path.home()).expanduser().resolve()
        state = home / ".config/orca-orchestration-kit"
        if args.home and home not in state.resolve().parents:
            raise ValueError("state directory escapes --home")
        config = load_object(state / "config.json")
        validate_config(config, args.command)
        result = run_command(args, config, home, state)
        if args.command == 'models' and not args.json:
            print_models(result)
        elif args.command == 'usage' and not args.json:
            print('사용량: ' + str(result.get('status', result.get('source', 'profile summary'))))
            if 'reason' in result:
                print(result['reason'])
            for name, entry in result.get('profiles', {}).items():
                print(name + ': ' + entry['state'])
                for w in entry['windows']:
                    print(
                        '  '
                        + w['group']
                        + ': '
                        + str(w['window_minutes'])
                        + '분 / 잔여 '
                        + str(w['remaining_percent'])
                        + '% / reset '
                        + str(w['resets_at'])
                        + ' / '
                        + w['source']
                    )
            for entry in result.get('agents', [result]):
                if 'agents' in result:
                    print(
                        entry['agent']
                        + ': '
                        + entry['status']
                        + (' - ' + entry['reason'] if 'reason' in entry else '')
                    )
                for w in entry.get('windows', []):
                    print(
                        '  '
                        + w['group']
                        + ': '
                        + str(w['window_minutes'])
                        + '분 / 잔여 '
                        + str(w['remaining_percent'])
                        + '% / reset '
                        + str(w['resets_at'])
                    )
        elif args.command == 'setup' and not args.json:
            print('초기 환경 확인: ' + result['agent'])
            for key, value in result['checks'].items():
                print('  ' + key + ': ' + str(value))
            print('프로필: ' + json.dumps(result['profiles'], ensure_ascii=False))
            for name, row in result['profile_details'].items():
                print(
                    '  ',
                    name,
                    row['status'],
                    row['verification'],
                    row['catalog']['status'],
                    row['usage']['state'],
                )
            print(result['authentication'])
            print('다음 단계:')
            for step in result['next_steps']:
                print('  - ' + step)
            print('Orca의 새 대화에 붙여 넣을 요청:\n' + result['prompt'])
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if result.get("conflicts") else 0
    except (ValueError, OSError, TimeoutError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
