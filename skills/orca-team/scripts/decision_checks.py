"""Gate local decisions on a fresh catalogue and a successful synthetic capability check."""

import re
import time
from contextlib import nullcontext

from . import decision_answers as answers
from . import decision_models as models
from . import usage

CACHE = "decision-checks.json"
SUCCESS_SECONDS = 3600
FAILURE_SECONDS = 300
PROBE = {
    "state": "A red apple is on the table.",
    "questions": {
        "color": {
            "type": "choice",
            "instructions": "What color is the apple?",
            "criteria": {"red": "The apple is red", "green": "The apple is green"},
        },
        "fruit": {"type": "noul", "instructions": "Is an apple mentioned?"},
        "count": {"type": "score", "instructions": "How many apples?", "criteria": ["None", "One", "Many"]},
    },
}


def _recent(state):
    if state is None:
        return {}
    path = state / CACHE
    if path.is_symlink():
        raise models.DecisionError("invalid_verification_cache")
    try:
        with path.open("rb") as stream:
            data = models.parse_json(stream.read(16385))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError, OverflowError):
        raise models.DecisionError("invalid_verification_cache") from None
    if not isinstance(data, dict) or len(data) > 64:
        raise models.DecisionError("invalid_verification_cache")
    now = time.time()
    recent = {}
    for key, row in data.items():
        if (
            not re.fullmatch("[0-9a-f]{64}", key)
            or not isinstance(row, dict)
            or set(row) != {"ok", "at"}
            or type(row["ok"]) is not bool
            or type(row["at"]) is not int
        ):
            raise models.DecisionError("invalid_verification_cache")
        if 0 <= now - row["at"] < (SUCCESS_SECONDS if row["ok"] else FAILURE_SECONDS):
            recent[key] = row
    return recent


def _record(state, checks, key, ok):
    if state is None:
        return
    checks.pop(key, None)
    latest = sorted(checks.items(), key=lambda pair: pair[1]["at"])[-63:]
    updated = dict(latest)
    updated[key] = {"ok": ok, "at": int(time.time())}
    usage.atomic_json(state / CACHE, updated, mode=0o600)


def discover(provider, section, model=None, state=None, *, show_structured=False):
    return models.select(provider, section, model, _recent(state), show_structured=show_structured)[0]


def _stop(reason, attempts=None):
    return {
        "status": "coordinator_required",
        "provider": "none",
        "reason": reason,
        "attempts": attempts or [],
    }


def run(provider, section, *, state=None, model=None, payload=None, announce=None):
    """Verify at most one candidate. Only one inference may carry user input."""
    if payload is not None:
        answers.validate_local(payload)
        model = payload.get("model")
    # Serialize first use separately from worker quota and installation locks.
    lock = usage.locked(state, name=".decision.lock", timeout=2) if state is not None else nullcontext()
    try:
        with lock:
            return _run(provider, section, state, model, payload, announce)
    except models.DecisionError:
        raise
    except TimeoutError:
        return _stop("local_decision_busy")
    except (OSError, ValueError):
        return _stop("verification_state_unavailable")


def _run(provider, section, state, model, payload, announce):
    checks = _recent(state)
    selection, key = models.select(provider, section, model, checks)
    if key is None:
        return _stop("no_eligible_local_model")
    server, name = selection["selected_provider"], selection["selected_model"]
    result = {"provider": server, "model": name, "method": selection["method"]}
    # Reject oversized encoded user requests before spending even a synthetic check.
    prepared = answers.prepare(payload, selection, section) if payload is not None else None
    if selection["verification"] == "verified":
        result["verification"] = "cached"
    else:
        try:
            probe = answers.prepare(PROBE, selection, section, reuse=payload is not None)
            _, costs = answers.infer(PROBE, selection, probe, announce, probe=True)
        except models.DecisionError as error:
            _record(state, checks, key, False)
            return dict(
                _stop("local_verification_failed"), verification="failed", verification_error=str(error)
            )
        # Never transfer the check to a new model, a different server or a changed digest.
        _, current = models.select(server, section, name, {})
        if key != current:
            return _stop("local_model_changed")
        _record(state, checks, key, True)
        result.update(verification="checked", verification_usage=costs)
    if payload is None:
        return dict(result, status="verified", attempts=[])
    try:
        values, costs = answers.infer(payload, selection, prepared, announce)
    except models.DecisionError as error:
        attempts = [{"provider": server, "status": "failed", "reason": str(error)}]
        _record(state, checks, key, False)
        return _stop("local_decision_failed", attempts)
    return dict(
        result,
        status="succeeded",
        answers=values,
        usage=costs,
        attempts=[{"provider": server, "status": "succeeded"}],
    )
