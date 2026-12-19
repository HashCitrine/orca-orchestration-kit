"""Exercise actual HTTP, subprocess and installed CLI boundaries with disposable loopback servers."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from test_decision import SCRIPTS
from test_decision_local import PAYLOAD, checks, lmstudio, models, native, ollama

SECRET = "private_value_that_must_never_leave_the_environment"


class LocalServer:
    def __init__(self, case):
        self.calls = []
        self.on_get = lambda: {"models": [ollama()]}
        self.on_post = native
        self.redirect = None
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.handle_req(None)

            def do_POST(self):
                self.handle_req(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))

            def handle_req(self, body):
                fixture.calls.append((self.path, dict(self.headers), body))
                if fixture.redirect is not None and self.path == fixture.redirect[0]:
                    code, value = 307, {"error": SECRET}
                    self.send_response(code)
                    self.send_header("Location", fixture.redirect[1])
                else:
                    if body is None and self.path == "/api/ps":
                        data = {"models": []}
                    else:
                        data = fixture.on_get() if body is None else fixture.on_post(body)
                    code, value = data if isinstance(data, tuple) else (200, data)
                    self.send_response(code)
                result = value if isinstance(value, bytes) else json.dumps(value).encode()
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(result)))
                self.end_headers()
                try:
                    self.wfile.write(result)
                except OSError:
                    pass

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = server.server_port
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        worker.start()
        case.addCleanup(server.server_close)
        case.addCleanup(worker.join, 3)
        case.addCleanup(server.shutdown)

    def posts(self):
        return [(path, body) for path, _, body in self.calls if body is not None]


class LoopbackTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="고래 ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.state = self.home / ".config/orca-orchestration-kit"
        self.state.mkdir(parents=True)
        self.path = self.state / "config.json"
        self.entry = SCRIPTS / "decision.py"
        self.host = LocalServer(self)
        self.configure()
        safe = {
            k: v
            for k, v in os.environ.items()
            if k.upper() in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMPDIR", "LANG", "LC_ALL")
        }
        self.env = {
            **safe,
            "PYTHONIOENCODING": "ascii",
            "OPENAI_API_KEY": SECRET,
            "TYPESAFE_API_KEY": SECRET,
            "OLLAMA_API_KEY": SECRET,
            "LM_API_TOKEN": SECRET,
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
        }

    def configure(self, provider="auto-local", server="ollama", **options):
        if server == "lmstudio":
            options.setdefault("local_only_confirmed", True)
        config = {
            "decision": {"provider": provider, "local": {server: {"port": self.host.port, **options}}}
        }
        self.path.write_text(json.dumps(config), encoding="utf-8")

    def cli(self, *args, body=None, rc=0):
        data = (
            body
            if isinstance(body, bytes)
            else (json.dumps(body, ensure_ascii=False).encode() if body else b"")
        )
        proc = subprocess.run(
            [sys.executable, "-B", str(self.entry), *args, "--home", str(self.home)],
            input=data,
            capture_output=True,
            cwd=self.home,
            env=self.env,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, rc, (proc.stdout[:250], proc.stderr[:250]))
        for secret in [SECRET, "user-only-text", "Traceback", "do-not-echo"]:
            self.assertNotIn(secret.encode(), proc.stdout + proc.stderr)
        return json.loads(proc.stdout) if proc.stdout else proc.stderr.decode("utf-8")

    def test_installed_client_default_offline_disabled_and_override(self):
        repo = SCRIPTS.parents[2]
        before = self.path.read_bytes()
        subprocess.run(
            [
                sys.executable,
                "-B",
                str(repo / "kit.py"),
                "install",
                "--agent",
                "codex",
                "--home",
                str(self.home),
            ],
            capture_output=True,
            cwd=self.home,
            env=self.env,
            check=True,
        )
        self.entry = self.home / ".codex/skills/orca-team/scripts/decision.py"
        self.assertTrue(self.entry.is_file())
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.cli("status")["availability"], "not_checked")
        self.assertEqual(self.cli("status", "--provider", "auto")["selected_provider"], "jev")
        self.assertEqual(self.cli("status", "--provider", "auto-openai")["selected_provider"], "openai")
        self.configure("none")
        self.assertEqual(self.cli("discover")["status"], "disabled")
        self.assertEqual(self.cli("evaluate", body=PAYLOAD, rc=1)["reason"], "disabled")
        self.assertIn("invalid_provider", self.cli("verify", rc=1))
        self.assertEqual(self.host.calls, [])
        self.assertEqual(self.cli("discover", "--provider", "ollama")["verification"], "required")
        self.assertEqual(self.host.posts(), [])
        self.assertEqual(self.cli("verify", "--provider", "auto-local")["status"], "verified")
        self.assertEqual(len(self.host.posts()), 1)
        self.assertEqual(
            self.cli("evaluate", "--provider", "auto-local", body=PAYLOAD)["verification"], "cached"
        )
        self.assertEqual(len(self.host.posts()), 2)
        self.assertEqual(self.cli("status")["selected_provider"], "none")

    def test_legacy_settings_never_trigger_implicit_local_discovery(self):
        self.configure("auto")
        self.env.update(OPENAI_API_KEY="", TYPESAFE_API_KEY="")
        self.assertEqual(self.cli("evaluate", body=PAYLOAD, rc=1)["attempts"], [])
        self.assertIn("invalid_provider", self.cli("verify", rc=1))
        self.assertEqual(self.host.calls, [])
        self.assertEqual(self.cli("discover")["selected_provider"], "ollama")
        self.assertEqual(self.host.posts(), [])
        self.assertEqual(list(self.state.iterdir()), [self.path])

    def test_host_proxy_and_cloud_keys_ignored(self):
        proxy = LocalServer(self)
        url = f"http://127.0.0.1:{proxy.port}"
        for var in (
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "ALL_PROXY",
            "OLLAMA_HOST",
            "OPENAI_BASE_URL",
            "LM_STUDIO_HOST",
        ):
            self.env[var] = self.env[var.lower()] = url
        self.env["NO_PROXY"] = self.env["no_proxy"] = ""
        out = self.cli("evaluate", body=PAYLOAD)
        self.assertEqual(out["status"], "succeeded")
        self.assertEqual(proxy.calls, [])
        self.assertEqual(len(self.host.posts()), 2)
        self.assertNotIn(SECRET, repr(self.host.calls))
        self.assertNotIn("user-only-text", repr(self.host.calls[:-1]))
        self.assertIn("user-only-text", repr(self.host.calls[-1]))
        for _, headers, _ in self.host.calls:
            self.assertEqual(headers["Host"], f"127.0.0.1:{self.host.port}")
            self.assertFalse(
                {"authorization", "proxy-authorization", "cookie", "x-api-key"}
                & {name.lower() for name in headers}
            )
        self.assertEqual(self.cli("discover")["verification"], "verified")

    def test_catalogue_probe_and_real_redirects_are_not_followed(self):
        other = LocalServer(self)
        url = f"http://127.0.0.1:{other.port}/echo"
        self.host.redirect = ("/api/tags", url)
        info = self.cli("discover")
        self.assertEqual(info["providers"]["ollama"]["reason"], "redirect_blocked")
        self.host.redirect = ("/v1/systemone", url)
        res = self.cli("evaluate", body=PAYLOAD, rc=1)
        self.assertEqual(res["verification_error"], "redirect_blocked")
        self.assertEqual(res["attempts"], [])
        self.assertNotIn("user-only-text", repr(self.host.calls))
        self.host.redirect = None
        self.host.on_get = lambda: {"models": [ollama("new")]}
        self.assertEqual(self.cli("verify")["status"], "verified")
        self.host.redirect = ("/v1/systemone", url)
        res = self.cli("evaluate", body=PAYLOAD, rc=1)
        self.assertEqual(res["attempts"][0]["reason"], "redirect_blocked")
        self.assertEqual(len(self.host.posts()), 3)
        self.assertEqual(other.calls, [])

    def test_failure_categories_bounded_and_no_error_body_leak(self):
        for code, reason in [
            (401, "access_denied"),
            (403, "access_denied"),
            (413, "api_error"),
            (429, "rate_limited"),
            (500, "server_error"),
            (503, "server_error"),
        ]:
            self.host.on_get = lambda code=code: (code, {"error": SECRET})
            with self.subTest(code=code), self.assertRaisesRegex(models.DecisionError, "^" + reason + "$"):
                models.request(self.host.port, "/api/tags")
        for bad in [
            b'[]',
            b'{',
            b'{"a":1,"a":2}',
            b'{"n":1e1000}',
            b'{"n":NaN}',
            b'{"n":Infinity}',
            b'{"n":-Infinity}',
            b'\x80',
            b'{"error":"secret"}',
            b"[" * 1100 + b"]" * 1100,
        ]:
            self.host.on_get = lambda bad=bad: bad
            with self.assertRaisesRegex(models.DecisionError, "^invalid_response$"):
                models.request(self.host.port, "/api/tags")
        self.host.on_get = lambda: b"x" * (models.MAX_REPLY + 1)
        with self.assertRaisesRegex(models.DecisionError, "response_too_large"):
            models.request(self.host.port, "/api/tags")
        with self.assertRaisesRegex(models.DecisionError, "input_too_large"):
            models.request(self.host.port, "/v1/systemone", {"state": "x" * models.MAX_BODY})
        self.assertEqual(self.host.posts(), [])

    def test_timeout_and_broken_connection_sanitized(self):
        for error, reason in [
            (TimeoutError(SECRET), "timeout"),
            (ConnectionError(SECRET), "connection_failed"),
        ]:
            simulate = patch.object(models.http.client.HTTPConnection, "request", side_effect=error)
            with simulate, self.assertRaisesRegex(models.DecisionError, "^" + reason + "$"):
                models.request(self.host.port, "/api/tags")

    def test_vllm_unsupported_strategy_never_receives_real_input(self):
        self.configure(server="vllm", models=["vendor/d3"])
        self.host.on_get = lambda: {
            "data": [{"id": "vendor/d3", "object": "model", "owned_by": "vllm", "max_model_len": 2048}]
        }
        self.host.on_post = lambda body: (501, {"detail": SECRET})
        res = self.cli("evaluate", body=PAYLOAD, rc=1)
        self.assertEqual(res["reason"], "local_verification_failed")
        self.assertEqual(res["attempts"], [])
        self.assertEqual(len(self.host.posts()), 1)
        self.assertEqual(self.host.posts()[0][0], "/v1/systemone")
        self.assertNotIn("user-only-text", repr(self.host.calls))

    def test_lmstudio_native_loaded_instance_and_explicit_model(self):
        self.configure(server="lmstudio")
        self.host.on_get = lambda: {"models": [lmstudio("one"), lmstudio("two")]}
        self.assertEqual(self.cli("discover", "--model", "two")["selected_model"], "two")
        out = self.cli("evaluate", "--model", "two", body=PAYLOAD)
        self.assertEqual((out["model"], out["method"]), ("two", "systemone"))
        self.assertEqual([body["model"] for _, body in self.host.posts()], ["two", "two"])
        self.assertEqual(self.cli("evaluate", "--model", "three", body=PAYLOAD, rc=1)["attempts"], [])
        self.assertIn(
            "invalid_model", self.cli("evaluate", "--model", "one", body=dict(PAYLOAD, model="two"), rc=1)
        )
        self.assertEqual(len(self.host.posts()), 2)

    def test_concurrent_first_use_charges_one_synthetic_probe(self):
        with ThreadPoolExecutor(max_workers=3) as workers:
            results = list(workers.map(lambda _: self.cli("evaluate", body=PAYLOAD), range(3)))
        self.assertEqual(sorted(r["verification"] for r in results), ["cached", "cached", "checked"])
        self.assertEqual(len(self.host.posts()), 4)
        self.assertEqual(sum("user-only-text" in str(body) for _, body in self.host.posts()), 3)
        self.assertEqual(len(checks._recent(self.state)), 1)

    def test_malformed_or_oversize_input_never_probes(self):
        for bad in (
            b'{"x":1,"x":2}',
            b'{"state":"\\ud800","questions":{"q":{"type":"noul","instructions":"check"}}}',
            b"x" * (models.MAX_BODY + 1),
            b"[",
            b"{}",
        ):
            self.cli("evaluate", body=bad, rc=1)
        self.cli("discover", "--input", "omitted", rc=1)
        self.cli("status", "--model", "unsupported", rc=1)
        self.path.write_text('{"decision":{"provider":"none","provider":"auto-local"}}', encoding="utf-8")
        self.cli("evaluate", body=PAYLOAD, rc=1)
        self.assertEqual(self.host.calls, [])

    def test_structured_chat_for_ollama_and_lmstudio_never_renders_raw(self):
        for server, name, expected in [
            ("ollama", "small:1b", "/api/chat"),
            ("lmstudio", "loaded-1", "/v1/chat/completions"),
        ]:
            with self.subTest(server=server):
                self.host.calls.clear()
                self.configure(server=server, models=[], structured_models=[name])
                is_ollama = server == "ollama"
                row = ollama(name, method="completion") if is_ollama else lmstudio(name, kind="llm")
                self.host.on_get = lambda row=row: {"models": [row]}

                def reply(body, name=name, is_ollama=is_ollama):
                    msg = {
                        "role": "assistant",
                        "content": '{"q0":"B","q1":"false","q2":"A"}',
                        "thinking": SECRET,
                    }
                    if is_ollama:
                        return {
                            "model": name,
                            "message": msg,
                            "done": True,
                            "done_reason": "stop",
                            "prompt_eval_count": 42,
                            "eval_count": 16,
                        }
                    return {
                        "model": name,
                        "choices": [{"message": msg, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 42, "completion_tokens": 16, "raw": SECRET},
                    }

                self.host.on_post = reply
                out = self.cli("evaluate", body=PAYLOAD)
                self.assertEqual(out["method"], "structured_chat")
                self.assertEqual(
                    out["answers"],
                    {
                        "kind": {"type": "choice", "choice": "큼"},
                        "level": {"type": "score", "score": 0},
                        "clear": {"type": "noul", "value": False},
                    },
                )
                self.assertEqual(out["usage"], {"input_tokens": 42, "output_tokens": 16})
                self.assertEqual([path for path, _ in self.host.posts()], [expected] * 2)
                data = self.host.posts()[1][1]
                self.assertFalse(data["stream"])
                self.assertNotIn("tools", data)
                if is_ollama:
                    self.assertEqual(data["options"]["num_predict"], 256)
                    self.assertEqual(data["keep_alive"], 0)
                    schema = data["format"]
                else:
                    self.assertEqual(data["max_tokens"], 256)
                    self.assertTrue(data["response_format"]["json_schema"]["strict"])
                    schema = data["response_format"]["json_schema"]["schema"]
                self.assertEqual(schema["required"], ["q0", "q1", "q2"])
                self.assertFalse(schema["additionalProperties"])
                self.assertEqual(schema["properties"]["q2"]["enum"], ["A", "B", "abstain"])
                self.assertNotIn("user-only-text", json.dumps(schema))

    def test_structured_model_is_a_one_command_permission(self):
        self.host.on_get = lambda: {
            "models": [ollama("chat", method="completion"), ollama("other", method="completion")]
        }
        before = self.path.read_bytes()
        info = self.cli("discover")
        self.assertNotIn("structured_models", info["providers"]["ollama"])
        info = self.cli("discover", "--show-structured")
        self.assertEqual(info["selected_provider"], "none")
        self.assertEqual(
            [c["model"] for c in info["providers"]["ollama"]["structured_models"]], ["chat", "other"]
        )
        info = self.cli("discover", "--provider", "ollama", "--structured-model", "chat")
        self.assertEqual((info["selected_model"], info["method"]), ("chat", "structured_chat"))
        self.assertEqual(self.cli("discover")["selected_provider"], "none")
        self.assertEqual(before, self.path.read_bytes())
        self.configure(structured_models=["other"])
        self.assertIn(
            "invalid_model", self.cli("verify", "--provider", "ollama", "--structured-model", "chat", rc=1)
        )
        self.assertIn("invalid_model", self.cli("verify", "--structured-model", "chat", rc=1))
        self.assertIn("invalid_input", self.cli("evaluate", "--show-structured", body=PAYLOAD, rc=1))
        self.assertEqual(self.host.posts(), [])

    def test_lm_link_unconfirmed_does_not_even_read_the_catalogue(self):
        self.configure(server="lmstudio", local_only_confirmed=False)
        info = self.cli("discover", "--show-structured")
        self.assertEqual(info["providers"]["lmstudio"]["reason"], "local_only_confirmation_required")
        self.assertEqual(self.cli("evaluate", body=PAYLOAD, rc=1)["attempts"], [])
        self.assertEqual(self.host.calls, [])

    def test_local_settings_without_mode_cannot_default_to_cloud(self):
        self.path.write_text('{"decision":{"local":{}}}', encoding="utf-8")
        self.assertEqual(self.cli("status")["requested_provider"], "auto-local")
        self.assertEqual(self.cli("evaluate", body=PAYLOAD, rc=1)["attempts"], [])
        self.assertEqual(self.host.calls, [])
