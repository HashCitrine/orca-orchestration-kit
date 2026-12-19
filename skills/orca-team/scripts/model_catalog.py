"""Explicit local discovery. Routes only consult the saved, sanitized snapshot."""

from datetime import datetime, timezone
import hashlib
import json
import os
import subprocess
import time


CACHE_SECONDS = 24 * 3600
FILE = "model-catalog.json"


def workspace_key():
    key = os.environ.get("ORCA_WORKTREE_ID") or os.environ.get("ORCA_WORKSPACE_ID") or os.getcwd()
    return hashlib.sha256(os.fsencode(key)).hexdigest()


def _id(value):
    return (
        isinstance(value, str)
        and bool(value.strip())
        and not any(char.isspace() or not char.isprintable() for char in value)
    )


def _model(identifier, efforts, resolved=None):
    if not _id(identifier):
        raise ValueError("invalid model ID")
    result = {"id": identifier}
    if _id(resolved):
        result["resolved_model"] = resolved
    if efforts is not None:
        if not isinstance(efforts, list) or not all(map(_id, efforts)):
            raise ValueError("invalid effort list")
        result["efforts"] = list(dict.fromkeys(efforts))
    return result


def _orca_models(data):
    rows = []
    for row in data["models"]:
        efforts = None
        if row.get("effortsKnown") is not False and (row.get("efforts") or row.get("effortsKnown") is True):
            efforts = [e["value"] for e in row["efforts"]]
        rows.append(_model(row["id"], efforts, row.get("resolvedModel")))
    return rows


def _cli_models(agent, executable):
    args = ["models"] if agent == "agy" else ["models", "--json", "--no-extensions"]
    output = subprocess.run(
        [executable, *args],
        timeout=30,
        check=True,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    ).stdout
    if agent == "agy":
        return [_model(line.split("\t", 1)[0], None) for line in output.splitlines() if "\t" in line]
    return [_model(row["selector"], row.get("thinking")) for row in json.loads(output)["models"]]


DISCOVERY_ERRORS = (ValueError, KeyError, TypeError, AttributeError, OSError, subprocess.SubprocessError)


def discover(config, agents, read, agent_ids):
    """Return only model and effort metadata. Never cache raw CLI output or stderr."""
    try:
        installed = {row["id"] for row in read(config, "agent", "installed")["result"]["agents"]}
    except DISCOVERY_ERRORS:
        installed = None
    results = {}
    for agent in agents:
        remote_id = agent_ids.get(agent, agent)
        item = results[agent] = {
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "checked_at": time.time(),
            "orca_installed": remote_id in installed if installed is not None else None,
            "sources": [],
        }
        sources = item["sources"]
        source = {"name": "orca agent models", "status": "discovery_failed"}
        sources.append(source)
        if item["orca_installed"] is False:
            source["status"] = "not_installed"
        else:
            try:
                data = read(config, "agent", "models", "--agent", remote_id)["result"]
                rows = _orca_models(data)
                stamp = data.get("fetchedAt")
                if rows and isinstance(stamp, (float, int)) and stamp > 0:
                    source.update(
                        status="ok" if data.get("origin") == "probe" else "unconfirmed",
                        fetched_at=stamp / 1000,
                        models=rows,
                        workspace_specific=data.get("modelsDifferByWorkspace") is True,
                        workspace=workspace_key(),
                    )
            except DISCOVERY_ERRORS:
                pass
        if agent in ("agy", "omp"):
            source = {"name": agent + " models", "status": "discovery_failed"}
            sources.append(source)
            try:
                rows = _cli_models(agent, config.get("executables", {}).get(agent, agent))
                if rows:
                    source.update(
                        status="ok",
                        fetched_at=time.time(),
                        models=rows,
                        workspace_specific=True,
                        workspace=workspace_key(),
                    )
            except DISCOVERY_ERRORS:
                pass
    return results


def _match(agent, profile, rows):
    """Only translate a known AGY pair. Never drop a suffix from an arbitrary ID."""
    model = profile["model"]
    effort = profile["effort"]
    match = next((row for row in rows if row["id"] == model), None)
    if match or agent != "agy":
        return match
    if profile["effort_mode"] == "embedded":
        return next((row for row in rows if row["id"] + "-" + effort == model), None)
    supported = [
        e
        for e in ("low", "medium", "high", "xhigh", "max", "ultra")
        if any(row["id"] == model + "-" + e for row in rows)
    ]
    return _model(model, supported) if supported else None


def lookup(catalog, profile, now=None):
    """Separate a failed/stale probe from a fresh observation of absence."""
    now = time.time() if now is None else now
    agent = profile["agent"]
    item = catalog.get(agent, {})
    result = {"status": "unknown"}
    if item.get("orca_installed") is False:
        fresh = 0 <= now - item.get("checked_at", 0) <= CACHE_SECONDS
        return {"status": "not_installed" if fresh else "stale"}
    applicable = []
    for source in item.get("sources", []):
        if source.get("workspace_specific") and source.get("workspace") != workspace_key():
            result["status"] = "workspace_changed"
            continue
        if source.get("status") != "ok":
            continue
        if not 0 <= now - source["fetched_at"] <= CACHE_SECONDS:
            result["status"] = "stale"
            continue
        applicable.append(source)
    if not applicable:
        if item and result["status"] == "unknown":
            result["status"] = (
                "not_installed" if item.get("orca_installed") is False else "discovery_failed"
            )
        return result
    result.update(status="available", sources=[s["name"] for s in applicable])
    supported = None
    for source in applicable:
        match = _match(agent, profile, source["models"])
        if not match:
            result.update(status="missing", missing_from=source["name"])
            return result
        if match.get("resolved_model"):
            result["resolved_model"] = match["resolved_model"]
        if "efforts" in match:
            options = match["efforts"]
            supported = options if supported is None else [e for e in supported if e in options]
    if supported is not None:
        result["supported_efforts"] = supported
        if profile["effort_mode"] != "none" and profile["effort"] not in supported:
            result["status"] = "unsupported_effort"
    return result


def exclusion(info):
    return {
        "not_installed": "agent not installed in the local Orca runtime",
        "missing": "model missing from a fresh local catalog",
        "unsupported_effort": "effort unsupported by a fresh local catalog",
    }.get(info["status"])
