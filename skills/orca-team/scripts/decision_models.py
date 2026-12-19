"""Opt-in local decision discovery. Read only known loopback catalogues, never infer during discovery."""

import hashlib
import http.client
import json
import math
import re

# Legacy modes stay completely separate from local discovery.
LEGACY = ("auto", "auto-openai", "jev", "openai", "none")
PORTS = {"ollama": 11434, "lmstudio": 1234, "llamacpp": 9931, "vllm": 8000}
DEFAULT_SERVERS = ("ollama", "lmstudio", "llamacpp")
LOCAL = ("auto-local", *PORTS)
PROVIDERS = (*LEGACY, *LOCAL)
MAX_BODY = 32 * 1024
MAX_REPLY = 1024 * 1024
DEFAULT_LOAD_MIB = 2048


class DecisionError(ValueError):
    """Messages are fixed categories. Never include a server's error message."""


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _finite(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("non-finite")
    return value


def parse_json(data):
    return json.loads(data, object_pairs_hook=_unique, parse_constant=_finite, parse_float=_finite)


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def valid_id(name):
    # Exclude absolute paths, URLs, query strings, host aliases and cloud selectors.
    return (
        isinstance(name, str)
        and 0 < len(name) <= 160
        and re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*){0,3}"
            r"(?::[A-Za-z0-9][A-Za-z0-9._-]*)?",
            name,
        )
        is not None
        and not re.search(r"(^|[/:_.-])(cloud|remote)([/:_.-]|$)", name, re.IGNORECASE)
    )


def validate(section):
    """Shared by kit.py and the installed standalone decision client."""
    if (
        not isinstance(section, dict)
        or set(section) - {"provider", "local"}
        or section.get("provider", "auto") not in PROVIDERS
    ):
        raise DecisionError("invalid_config: decision.provider must be one of " + ", ".join(PROVIDERS))
    local = section.get("local", {})
    if not isinstance(local, dict) or set(local) - set(PORTS):
        raise DecisionError("invalid_config: decision.local must map known servers to settings")
    ports = set()
    for server, options in local.items():
        allowed = {"models", "port"}
        if server in ("ollama", "lmstudio"):
            allowed.add("structured_models")
        if server == "ollama":
            allowed.add("max_load_mib")
        if server == "lmstudio":
            allowed.add("local_only_confirmed")
        if not isinstance(options, dict) or set(options) - allowed:
            raise DecisionError("invalid_config: unsupported decision.local setting")
        if type(options.get("local_only_confirmed", False)) is not bool:
            raise DecisionError("invalid_config: local_only_confirmed must be boolean")
        port = options.get("port", PORTS[server])
        if type(port) is not int or not 1024 <= port <= 65535 or port in ports:
            raise DecisionError("invalid_config: use distinct local ports from 1024 to 65535")
        ports.add(port)
        limit = options.get("max_load_mib", DEFAULT_LOAD_MIB)
        if type(limit) is not int or not 0 <= limit <= 65536:
            raise DecisionError("invalid_config: max_load_mib must be an integer from 0 to 65536")
        for field in ("models", "structured_models"):
            names = options.get(field, [])
            if (
                not isinstance(names, list)
                or len(names) > 64
                or not all(map(valid_id, names))
                or len(set(names)) != len(names)
            ):
                raise DecisionError("invalid_config: expected a list of distinct local model IDs")
        if server == "vllm" and not options.get("models"):
            raise DecisionError("invalid_config: vLLM requires explicit local decision model IDs")
        if set(options.get("models", [])) & set(options.get("structured_models", [])):
            raise DecisionError("invalid_config: choose one method for each model")
    # New local-only settings must never silently opt into an existing cloud credential.
    return section.get("provider", "auto-local" if "local" in section else "auto")


def targets(provider, section):
    validate(section)
    if provider not in LOCAL:
        raise DecisionError("invalid_provider: choose a local decision provider")
    servers = section.get("local", {server: {} for server in DEFAULT_SERVERS})
    return {name: options for name, options in servers.items() if provider in ("auto-local", name)}


def structured_override(provider, section, model):
    """Permit one named local chat model without editing the user's configuration."""
    if provider not in ("ollama", "lmstudio") or not valid_id(model):
        raise DecisionError("invalid_model: choose an exact Ollama or LM Studio chat model")
    options = targets(provider, section).get(provider)
    if options is None or model not in options.get("structured_models", [model]):
        raise DecisionError("invalid_model: excluded by local policy")
    return {
        "provider": provider,
        "local": {provider: {**options, "models": [], "structured_models": [model]}},
    }


def offline(provider, section):
    servers = targets(provider, section)
    return {
        "requested_provider": provider,
        "selected_provider": "none",
        "configured": bool(servers),
        "availability": "not_checked",
        "providers": {name: {"status": "not_checked"} for name in servers},
    }


def request(port, path, body=None):
    """Direct IPv4. No URL resolution, proxy, redirects, inherited headers or retries."""
    headers = {"Accept": "application/json", "Connection": "close"}
    if body is not None:
        body = encode(body)
        if len(body) > MAX_BODY:
            raise DecisionError("input_too_large")
        headers["Content-Type"] = "application/json"
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=1 if body is None else 30)
    try:
        connection.request("GET" if body is None else "POST", path, body=body, headers=headers)
        with connection.getresponse() as response:
            if response.status != 200:
                if 300 <= response.status < 400:
                    raise DecisionError("redirect_blocked")
                if response.status in (401, 403):
                    raise DecisionError("access_denied")
                if response.status == 429:
                    raise DecisionError("rate_limited")
                raise DecisionError("server_error" if response.status >= 500 else "api_error")
            data = response.read(MAX_REPLY + 1)
            if len(data) > MAX_REPLY:
                raise DecisionError("response_too_large")
            result = parse_json(data.decode("utf-8"))
            if not isinstance(result, dict) or "error" in result:
                raise DecisionError("invalid_response")
            return result
    except DecisionError:
        raise
    except TimeoutError:
        raise DecisionError("timeout") from None
    except (OSError, http.client.HTTPException):
        raise DecisionError("connection_failed") from None
    except (ValueError, RecursionError, OverflowError):
        raise DecisionError("invalid_response") from None
    finally:
        connection.close()


def _positive(value):
    return type(value) is int and value > 0


def _rows(response, key="models"):
    rows = response.get(key)
    if not isinstance(rows, list) or not all(isinstance(item, dict) for item in rows):
        raise DecisionError("invalid_catalog")
    return rows


def remote(row):
    return any(
        row.get(k)
        for k in (
            "remote_host",
            "remote_model",
            "remote",
            "is_remote",
            "cloud",
            "is_cloud",
            "remoteHost",
            "remoteModel",
            "link",
            "device_id",
        )
    )


def _ollama(port):
    rows = _rows(request(port, "/api/tags"))
    running = _rows(request(port, "/api/ps"))
    loaded = {
        (item.get("model", item.get("name")), item["digest"])
        for item in running
        if not remote(item)
        and valid_id(item.get("model", item.get("name")))
        and isinstance(item.get("digest"), str)
    }
    for row in rows:
        name = row.get("model", row.get("name"))
        caps, details = row.get("capabilities"), row.get("details")
        if (
            remote(row)
            or not valid_id(name)
            or row.get("name", name) != name
            or not isinstance(details, dict)
            or details.get("format") not in ("gguf", "safetensors")
            or not _positive(row.get("size"))
            or not isinstance(row.get("digest"), str)
            or not re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", row["digest"])
            or not isinstance(caps, list)
            or not all(isinstance(c, str) for c in caps)
        ):
            continue
        ready = (name, row["digest"]) in loaded
        if "decision" in caps:
            method = "systemone"
        elif "completion" in caps:
            method = "structured_chat"
        else:
            continue
        yield name, method, ready, row["size"], row["digest"]


def _lmstudio(port):
    for row in _rows(request(port, "/api/v1/models")):
        kind = row.get("type")
        if (
            kind not in ("decision", "llm")
            or remote(row)
            or not valid_id(row.get("key"))
            or not isinstance(row.get("loaded_instances"), list)
        ):
            continue
        for instance in row["loaded_instances"]:
            if isinstance(instance, dict) and valid_id(instance.get("id")) and not remote(instance):
                method = "systemone" if kind == "decision" else "structured_chat"
                identity = [row["key"], row.get("format"), row.get("decision_type"), instance.get("config")]
                yield instance["id"], method, True, row.get("size_bytes"), identity


def _llamacpp(port):
    for row in _rows(request(port, "/v1/models"), "data"):
        arch = row.get("architecture")
        # A router can advertise unloaded models too. Only use the loaded server representation.
        if (
            row.get("owned_by") != "llamacpp"
            or remote(row)
            or not valid_id(row.get("id"))
            or not isinstance(row.get("meta"), dict)
            or not _positive(row["meta"].get("size"))
            or not isinstance(arch, dict)
            or not isinstance(arch.get("input_modalities"), list)
            or not isinstance(arch.get("output_modalities"), list)
            or "text" not in arch["input_modalities"]
            or "decisions" not in arch["output_modalities"]
        ):
            continue
        yield row["id"], "systemone", True, row["meta"]["size"], row["meta"]


def _vllm(port):
    # /v1/models alone cannot establish support for a decision read strategy.
    # Require a configured ID, a vLLM-owned loaded model and a synthetic check.
    for row in _rows(request(port, "/v1/models"), "data"):
        if (
            row.get("owned_by") == "vllm"
            and row.get("object") == "model"
            and not remote(row)
            and valid_id(row.get("id"))
            and _positive(row.get("max_model_len"))
            and not row.get("parent")
        ):
            yield row["id"], "systemone", True, None, [row.get("root"), row["max_model_len"]]


_CATALOGS = {"ollama": _ollama, "lmstudio": _lmstudio, "llamacpp": _llamacpp, "vllm": _vllm}


def _key(server, options, row):
    name, method, _, size, identity = row
    # Omit loaded flag and volatile timestamps. Never persist raw server metadata or paths.
    data = [1, server, options.get("port", PORTS[server]), name, method, size, identity]
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def select(provider, section, model, checks, *, show_structured=False):
    """Choose deterministically from fresh metadata. A listing does not prove successful inference."""
    if model is not None and not valid_id(model):
        raise DecisionError("invalid_model: expected an exact local model ID")
    servers = targets(provider, {} if section is None else section)
    info = {
        "requested_provider": provider,
        "selected_provider": "none",
        "selected_model": None,
        "status": "unavailable",
        "availability": "catalog_only",
        "providers": {},
    }
    ranked = []
    for index, (server, options) in enumerate(servers.items()):
        report = {"candidates": [], "excluded": {}}
        info["providers"][server] = report
        # LM Link can transparently forward even loopback requests to another device.
        if server == "lmstudio" and not options.get("local_only_confirmed"):
            report.update(status="unavailable", reason="local_only_confirmation_required")
            continue
        try:
            rows = list(_CATALOGS[server](options.get("port", PORTS[server])))
            if len({row[0] for row in rows}) != len(rows):
                raise DecisionError("ambiguous_catalog")
        except DecisionError as error:
            report.update(status="unavailable", reason=str(error))
            continue
        for row in rows:
            name, method, loaded, size, _ = row
            allowed = (
                options.get("models") if method == "systemone" else options.get("structured_models", [])
            )
            over_budget = not loaded and size > options.get("max_load_mib", DEFAULT_LOAD_MIB) * 1024 * 1024
            if show_structured and method == "structured_chat" and model in (None, name):
                report.setdefault("structured_models", []).append(
                    {
                        "model": name,
                        "loaded": loaded,
                        "size_bytes": size if _positive(size) else None,
                        "allowed": name in allowed,
                        "within_load_limit": not over_budget,
                    }
                )
            reason = None
            if model is not None and name != model:
                reason = "model_mismatch"
            elif allowed is not None and name not in allowed:
                reason = "not_allowed" if method == "systemone" else "structured_not_allowed"
            elif over_budget:
                reason = "load_limit"
            key = _key(server, options, row)
            previous = checks.get(key)
            if reason is None and previous and not previous["ok"]:
                reason = "check_failed_recently"
            if reason:
                report["excluded"][reason] = report["excluded"].get(reason, 0) + 1
                continue
            size = size if _positive(size) else None
            verified = bool(previous and previous["ok"])
            candidate = {
                "model": name,
                "method": method,
                "loaded": loaded,
                "size_bytes": size,
                "verification": "verified" if verified else "required",
            }
            order = allowed.index(name) if allowed is not None else 0
            rank = (method != "systemone", not verified, not loaded, index, order, size or math.inf, name)
            ranked.append((rank, server, candidate, key))
            report["candidates"].append(candidate)
        report["status"] = "candidate" if report["candidates"] else "no_eligible_model"
    if not ranked:
        return info, None
    _, server, candidate, key = min(ranked, key=lambda item: item[0])
    info.update(
        status="candidate",
        selected_provider=server,
        selected_model=candidate["model"],
        method=candidate["method"],
        loaded=candidate["loaded"],
        verification=candidate["verification"],
    )
    return info, key
