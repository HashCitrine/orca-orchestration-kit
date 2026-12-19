"""No live services needed. Test eligibility, provider boundaries and the wire contracts."""

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_decision import decision
from test_kit import kit

models = decision.decision_models
checks = decision.decision_checks
answers = checks.answers

PAYLOAD = {
    "state": {"ticket": "user-only-text"},
    "questions": {
        "kind": {"type": "choice", "instructions": "분류", "criteria": {"작음": "minor", "큼": "major"}},
        "clear": {"type": "noul", "instructions": "명확한가?"},
        "level": {"type": "score", "instructions": ["등급"], "criteria": ["small", "large"]},
    },
}


def ollama(name="nimble:latest", *, method="decision", **fields):
    return dict(
        {
            "name": name,
            "model": name,
            "digest": "a" * 64,
            "size": 1024,
            "details": {"format": "gguf"},
            "capabilities": [method],
        },
        **fields,
    )


def lmstudio(name="clef", kind="decision", **fields):
    return dict({"type": kind, "key": "vendor/model", "loaded_instances": [{"id": name}]}, **fields)


def llama(name="julia-1", **fields):
    return dict(
        {
            "id": name,
            "owned_by": "llamacpp",
            "meta": {"size": 512},
            "architecture": {"input_modalities": ["text"], "output_modalities": ["decisions"]},
        },
        **fields,
    )


def native(body):
    output = {}
    for key, item in body["questions"].items():
        kind = item["type"]
        if kind == "noul":
            answer = {"noul": 0.75}
        else:
            labels = (
                list(item["criteria"]) if kind == "choice" else list(map(str, range(len(item["criteria"]))))
            )
            answer = {
                kind: labels[0] if kind == "choice" else 0,
                "confidence": 1,
                "probabilities": {name: float(i == 0) for i, name in enumerate(labels)},
            }
        output[key] = {"type": kind, **answer, "extra": "do-not-echo"}
    return {"model": body["model"], "answers": output, "usage": {"input_tokens": 4, "raw": "do-not-echo"}}


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.responses = {
            (11434, "/api/tags"): {"models": []},
            (11434, "/api/ps"): {"models": []},
            (1234, "/api/v1/models"): {"models": []},
            (9931, "/v1/models"): {"data": []},
        }
        mock = patch.object(models, "request", side_effect=self.request)
        self.network = mock.start()
        self.addCleanup(mock.stop)

    def request(self, port, path, body=None):
        self.assertIsNone(body, "catalogue sent a prompt")
        return self.responses[port, path]

    def test_legacy_and_offline_status_never_probe_local(self):
        with patch.object(decision.jev, "credential", return_value=("S", "environment")) as key:
            for mode in models.LOCAL:
                info = decision.status(mode)
                self.assertEqual(info["selected_provider"], "none")
                self.assertEqual(info["availability"], "not_checked")
            key.assert_not_called()
            for mode in models.LEGACY:
                decision.status(mode)
            self.assertEqual(decision.evaluate(PAYLOAD, "none")["reason"], "disabled")
        self.network.assert_not_called()

    def test_default_does_not_probe_vllm_and_never_posts(self):
        info = checks.discover("auto-local", {})
        self.assertEqual(info["status"], "unavailable")
        self.assertEqual(
            [call.args for call in self.network.call_args_list], [k for k in self.responses if k[0] != 1234]
        )
        self.assertEqual(info['providers']['lmstudio']['reason'], 'local_only_confirmation_required')

    def test_no_expansion_of_configured_scope(self):
        for provider, config in (
            ("auto-local", {"local": {}}),
            ("ollama", {"local": {"lmstudio": {}}}),
            ("vllm", {}),
        ):
            self.assertEqual(checks.discover(provider, config)["selected_provider"], "none")
        self.network.assert_not_called()

    def test_local_configuration_is_shared_and_strict(self):
        for section in [
            {"provider": "none"},
            {"provider": "auto-local", "local": {}},
            {
                "local": {
                    "ollama": {
                        "port": 9001,
                        "models": ["a:1b"],
                        "max_load_mib": 0,
                        "structured_models": ["foo/bar:1b"],
                    },
                    "lmstudio": {"structured_models": ["a"]},
                    "llamacpp": {},
                    "vllm": {"models": ["vendor/d3"]},
                }
            },
        ]:
            self.assertEqual(
                decision.configured_provider({"decision": section}),
                section.get("provider", "auto-local" if "local" in section else "auto"),
            )
            kit.validate_config({"decision": section}, "route")
        invalid = [
            None,
            [],
            {"url": {}},
            {"vllm": {}},
            {"vllm": {"models": []}},
            {"lmstudio": {"max_load_mib": 5}},
            {"lmstudio": {"local_only_confirmed": 1}},
            {"llamacpp": {"structured_models": ["chat"]}},
            {"lmstudio": {"port": 11434}, "ollama": {}},
        ]
        for option, values in {
            "port": [0, True, "1234", 65536, 22, 1.1],
            "models": [
                None,
                "foo",
                [[]],
                [1],
                ["duplicate", "duplicate"],
                ["https://domain"],
                ["foo/../bar"],
                ["/path/model"],
                ["bad\nname"],
                ["x:cloud"],
                ["x-cloud:1b"],
                ["x@computer"],
                [f"id{i}" for i in range(65)],
            ],
            "structured_models": ["x", ["bad?id"]],
            "max_load_mib": [True, 0.1, 65537, -1],
            "api_key": ["secret"],
            "host": ["127.0.0.1"],
        }.items():
            invalid.extend({"ollama": {option: v}} for v in values)
        invalid.append({"ollama": {"models": ["a"], "structured_models": ["a"]}})
        for local in invalid:
            config = {"decision": {"provider": "auto-local", "local": local}}
            with self.subTest(local=local):
                with self.assertRaisesRegex(ValueError, "invalid_config"):
                    kit.validate_config(config, "route")
                with self.assertRaisesRegex(decision.DecisionError, "invalid_config"):
                    decision.configured_provider(config)
        self.network.assert_not_called()

    def test_ollama_excludes_unsupported_and_remote_aliases(self):
        self.responses[11434, "/api/tags"]["models"] = [
            ollama("not-native", method="embedding"),
            ollama("a", remote_host="private"),
            ollama("b", remote_model="secret"),
            ollama("some:cloud"),
            ollama("alias-cloud:tag"),
            ollama("no-digest", digest=""),
            ollama("other", capabilities="decision"),
            ollama("unknown", details={}),
            ollama("empty", size=0),
            ollama("id", model="mismatch"),
            ollama("chat", method="completion"),
            ollama("unsupported", capabilities=None),
            ollama("vision", method="image"),
            ollama("model", is_remote=True),
        ]
        info = checks.discover("ollama", {})
        self.assertEqual(info["selected_provider"], "none")
        self.assertNotIn("private", json.dumps(info))
        self.assertEqual(info["providers"]["ollama"]["excluded"], {"structured_not_allowed": 1})

    def test_lmstudio_only_loaded_local_instances(self):
        self.responses[1234, "/api/v1/models"]["models"] = [
            lmstudio("a", "embedding"),
            lmstudio("b", "llm"),
            lmstudio("c", remote=True),
            lmstudio("d", loaded_instances=[]),
            lmstudio("e", loaded_instances=[{"id": "id", "link": True}]),
            lmstudio("f", loaded_instances=[{"id": "f@remote"}]),
            lmstudio("clef-1"),
        ]
        self.assertEqual(checks.discover("lmstudio", {})["selected_provider"], "none")
        self.network.assert_not_called()
        info = checks.discover("lmstudio", {"local": {"lmstudio": {"local_only_confirmed": True}}})
        self.assertEqual(
            (info["selected_model"], info["method"], info["loaded"]), ("clef-1", "systemone", True)
        )
        self.assertEqual(len(info["providers"]["lmstudio"]["candidates"]), 1)

    def test_llama_needs_loaded_native_text_model(self):
        self.responses[9931, "/v1/models"]["data"] = [
            llama("chat", architecture={"input_modalities": ["text"], "output_modalities": ["text"]}),
            llama("a", owned_by="other"),
            llama("b", meta=None),
            llama("c", architecture=None),
            llama("d", architecture={"output_modalities": ["decisions"]}),
            llama("/Users/private/one.gguf"),
        ]
        self.assertEqual(checks.discover("llamacpp", {})["selected_provider"], "none")
        self.responses[9931, "/v1/models"]["data"].append(llama())
        self.assertEqual(checks.discover("llamacpp", {})["selected_model"], "julia-1")

    def test_vllm_needs_explicit_ids_and_server_identity(self):
        row = {"object": "model", "owned_by": "vllm", "max_model_len": 1024}
        self.responses[8000, "/v1/models"] = {
            "data": [
                dict(row, id="unapproved"),
                dict(row, id="wrong", owned_by="openai"),
                dict(row, id="bad", parent="adapter"),
                dict(row, id="vendor/d3", root="/private/weights"),
            ]
        }
        info = checks.discover("auto-local", {"local": {"vllm": {"models": ["bad", "wrong", "vendor/d3"]}}})
        self.assertEqual(info["selected_model"], "vendor/d3")
        self.assertEqual(info["verification"], "required")
        self.assertNotIn("/private", json.dumps(info))
        self.assertEqual(self.network.call_count, 1)

    def test_native_precedes_verified_chat_loaded_then_allow_list_order(self):
        self.responses[11434, "/api/tags"]["models"] = [
            ollama("chat", method="completion"),
            ollama("first"),
            ollama("small", size=128),
        ]
        self.responses[11434, "/api/ps"]["models"] = [ollama("chat")]
        local = {
            "ollama": {"models": ["first", "small"], "structured_models": ["chat"]},
            "lmstudio": {"local_only_confirmed": True},
        }
        find = lambda: checks.discover("auto-local", {"local": local})["selected_model"]
        self.assertEqual(find(), "first")
        self.responses[1234, "/api/v1/models"]["models"] = [lmstudio()]
        self.assertEqual(find(), "clef")
        self.responses[11434, "/api/ps"]["models"].append(ollama("small"))
        self.assertEqual(find(), "small")
        self.assertEqual(checks.discover("ollama", {"local": local}, "first")["selected_model"], "first")
        local["ollama"]["models"] = []
        local["lmstudio"]["models"] = []
        self.assertEqual(find(), "chat")

    def test_default_order_is_independent_of_catalogue_order(self):
        rows = [ollama("b", size=55), ollama("a", size=55), ollama("c", size=110)]
        for order in (rows, rows[::-1]):
            self.responses[11434, "/api/tags"]["models"] = order
            self.assertEqual(checks.discover("ollama", {})["selected_model"], "a")

    def test_load_budget_and_digest(self):
        big = ollama("large", size=3 * 1024**3)
        self.responses[11434, "/api/tags"]["models"] = [big]
        self.assertEqual(checks.discover("ollama", {})["selected_provider"], "none")
        options = {"local": {"ollama": {"max_load_mib": 3072}}}
        self.assertEqual(checks.discover("ollama", options)["selected_model"], "large")
        options["local"]["ollama"]["max_load_mib"] = 0
        self.responses[11434, "/api/ps"]["models"] = [dict(big, digest="b" * 64)]
        self.assertEqual(checks.discover("ollama", options)["selected_provider"], "none")
        self.responses[11434, "/api/ps"]["models"] = [big]
        self.assertTrue(checks.discover("ollama", options)["loaded"])

    def test_invalid_catalogue_and_duplicates_do_not_hide_independent_servers(self):
        self.responses[1234, "/api/v1/models"]["models"] = [lmstudio()]
        for bad in [{}, {"models": None}, {"models": [1]}, {"models": [ollama(), ollama()]}]:
            self.responses[11434, "/api/tags"] = bad
            info = checks.discover(
                "auto-local", {"local": {"ollama": {}, "lmstudio": {"local_only_confirmed": True}}}
            )
            self.assertEqual(info["selected_provider"], "lmstudio")
            self.assertEqual(info["providers"]["ollama"]["status"], "unavailable")


class VerificationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name).resolve()
        self.tags = [ollama()]
        self.sent = []
        self.respond = native
        self.config = {"provider": "auto-local", "local": {"ollama": {}}}
        mock = patch.object(models, "request", side_effect=self.request)
        self.network = mock.start()
        self.addCleanup(mock.stop)

    def request(self, port, path, body=None):
        if path == "/api/tags":
            return {"models": self.tags}
        if path == "/api/ps":
            return {"models": []}
        self.assertEqual(path, "/v1/systemone")
        self.sent.append(body)
        return self.respond(body)

    def evaluate(self, payload=None, **kwargs):
        return decision.evaluate(
            copy.deepcopy(PAYLOAD if payload is None else payload),
            "auto-local",
            section=self.config,
            state=self.state,
            **kwargs,
        )

    def test_first_use_recency_and_cache_privacy(self):
        payload = copy.deepcopy(PAYLOAD)
        announcements = []
        with (
            patch.object(decision.jev, "credential") as key,
            patch.object(decision, "openai_evaluate") as cloud,
        ):
            first = self.evaluate(announce=lambda *args: announcements.append(args))
            self.assertEqual(first["status"], "succeeded")
            self.assertEqual(first["verification"], "checked")
            self.assertEqual(first["verification_usage"], {"input_tokens": 4})
            self.assertEqual(len(first["attempts"]), 1)
            self.assertEqual(len(announcements), 2)
            self.assertEqual(len(self.sent), 2)
            self.assertNotIn("user-only-text", json.dumps(self.sent[0]))
            self.assertEqual(json.loads(self.sent[1]["state"]), PAYLOAD["state"])
            self.assertEqual(self.sent[0]["keep_alive"], "30s")
            self.assertEqual(self.sent[1]["keep_alive"], 0)
            self.assertEqual(first["answers"]["kind"]["choice"], "작음")
            self.assertEqual(first["answers"]["clear"]["noul"], 0.75)
            self.assertEqual(first["answers"]["level"]["score"], 0)
            self.assertNotIn("do-not-echo", json.dumps(first))
            self.assertNotIn("user-only-text", json.dumps(first))
            self.assertNotIn("raw", first)
            self.assertEqual(self.evaluate()["verification"], "cached")
            self.assertEqual(len(self.sent), 3)
            self.assertEqual(PAYLOAD, payload)
            key.assert_not_called()
            cloud.assert_not_called()
        path = self.state / checks.CACHE
        text = path.read_text(encoding="utf-8")
        for label in ("user-only-text", "nimble", "state", "questions", "do-not-echo", "apple"):
            self.assertNotIn(label, text)
        self.assertEqual(len(json.loads(text)), 1)
        if os.name == "posix":
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_manual_verify_is_reused_and_no_user_payload(self):
        def verify():
            return checks.run("ollama", self.config, state=self.state)

        self.assertEqual(verify()["status"], "verified")
        self.assertEqual(verify()["verification"], "cached")
        self.assertEqual(self.sent[0]["keep_alive"], 0)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(
            checks.discover("auto-local", self.config, state=self.state)["verification"], "verified"
        )
        self.assertEqual(self.evaluate()["verification"], "cached")
        self.assertEqual(len(self.sent), 2)
        self.tags.clear()
        self.assertEqual(self.evaluate()["attempts"], [])
        self.assertEqual(len(self.sent), 2)

    def test_expiry_clock_rewind_model_and_port_changes(self):
        with patch.object(checks.time, "time", return_value=10000) as now:
            self.assertEqual(self.evaluate()["verification"], "checked")
            now.return_value += checks.SUCCESS_SECONDS - 1
            self.assertEqual(self.evaluate()["verification"], "cached")
            now.return_value += 1
            self.assertEqual(self.evaluate()["verification"], "checked")
            now.return_value = 5000
            self.assertEqual(self.evaluate()["verification"], "checked")
            self.tags[0]["digest"] = "d" * 64
            self.assertEqual(self.evaluate()["verification"], "checked")
            self.config["local"]["ollama"]["port"] = 13777
            self.assertEqual(self.evaluate()["verification"], "checked")
            self.tags[:] = [ollama("new")]
            self.assertEqual(self.evaluate()["verification"], "checked")

    def test_changed_model_after_probe_never_receives_user_state(self):
        def swap(body):
            self.tags[0]["digest"] = "c" * 64
            return native(body)

        self.respond = swap
        result = self.evaluate()
        self.assertEqual(result["reason"], "local_model_changed")
        self.assertEqual(result["attempts"], [])
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn("user-only-text", json.dumps(self.sent))
        self.assertFalse((self.state / checks.CACHE).exists())

    def test_no_fallback_or_retransmission_on_probe_failure_and_cooldown(self):
        self.tags.append(ollama("spare"))
        self.respond = lambda body: {"error": "private"}
        with (
            patch.object(checks.time, "time", return_value=10000) as now,
            patch.object(decision.jev, "evaluate") as jev,
            patch.object(decision, "openai_evaluate") as gpt,
        ):
            result = self.evaluate()
            self.assertEqual(result["reason"], "local_verification_failed")
            self.assertEqual(result["attempts"], [])
            self.assertNotIn("private", json.dumps(result))
            self.assertEqual(len(self.sent), 1)
            self.assertNotIn("user-only-text", json.dumps(self.sent))
            self.assertEqual(self.evaluate(dict(PAYLOAD, model="nimble:latest"))["attempts"], [])
            self.assertEqual(len(self.sent), 1)
            info = checks.discover("auto-local", self.config, state=self.state)
            self.assertEqual(info["selected_model"], "spare")
            self.assertEqual(info["providers"]["ollama"]["excluded"], {"check_failed_recently": 1})
            now.return_value += checks.FAILURE_SECONDS
            self.respond = native
            self.assertEqual(self.evaluate(dict(PAYLOAD, model="nimble:latest"))["status"], "succeeded")
            self.assertEqual(len(self.sent), 3)
            jev.assert_not_called()
            gpt.assert_not_called()

    def test_invalid_real_reply_or_refusal_blocks_future_attempts(self):
        for reason in ("timeout", "server_error", "refused", "rate_limited", "invalid_response"):
            with self.subTest(reason=reason):
                self.sent.clear()
                self.tags[:] = [ollama(reason), ollama("zz-spare")]

                def reply(body, reason=reason):
                    if len(self.sent) == 1:
                        return native(body)
                    if reason == "refused":
                        out = native(body)
                        out["answers"]["kind"] = {"type": "refusal"}
                        return out
                    if reason == "invalid_response":
                        return dict(native(body), model="wrong")
                    raise models.DecisionError(reason)

                self.respond = reply
                result = self.evaluate()
                self.assertEqual(result["status"], "coordinator_required")
                self.assertEqual(
                    result["attempts"], [{"provider": "ollama", "status": "failed", "reason": reason}]
                )
                self.assertEqual(self.evaluate(dict(PAYLOAD, model=reason))["attempts"], [])
                self.assertEqual(len(self.sent), 2)

    def test_empty_candidate_or_wrong_model_never_evaluates(self):
        result = self.evaluate(dict(PAYLOAD, model="absent"))
        self.assertEqual(result["reason"], "no_eligible_local_model")
        self.assertEqual(self.sent, [])
        self.assertFalse((self.state / checks.CACHE).exists())

    def test_cost_and_validation_before_discovery(self):
        question = PAYLOAD["questions"]["clear"]
        for bad in [
            dict(PAYLOAD, state="가" * 5500),
            dict(PAYLOAD, model="/a/path"),
            dict(PAYLOAD, questions={str(i): question for i in range(13)}),
            dict(PAYLOAD, questions={"q": dict(question, extra="private")}),
            dict(
                PAYLOAD, questions={"q": dict(PAYLOAD["questions"]["kind"], criteria={"": "x", "y": "z"})}
            ),
            dict(PAYLOAD, questions={"q": dict(PAYLOAD["questions"]["kind"], criteria={"one": "a"})}),
            dict(
                PAYLOAD,
                questions={
                    "q": dict(PAYLOAD["questions"]["kind"], criteria={str(i): i for i in range(27)})
                },
            ),
        ]:
            with self.assertRaises(decision.DecisionError):
                self.evaluate(bad)
        self.network.assert_not_called()
        self.assertEqual(list(self.state.iterdir()), [])

    def test_post_encoding_budget_checked_before_synthetic_call(self):
        self.tags = [ollama("chat", method="completion")]
        self.config["local"]["ollama"]["structured_models"] = ["chat"]
        payload = dict(PAYLOAD, state='"' * 8030)
        self.assertLess(len(models.encode(payload)), 16384)
        with self.assertRaisesRegex(models.DecisionError, "input_too_large"):
            self.evaluate(payload)
        self.assertEqual(self.sent, [])

    def test_invalid_cache_fails_closed_and_never_accepts_user_paths(self):
        for content in ('[]', '{}{}', '{"raw":"something"}', '{"raw":true,"raw":false}'):
            (self.state / checks.CACHE).write_text(content, encoding="utf-8")
            with self.assertRaisesRegex(models.DecisionError, "invalid_verification_cache"):
                self.evaluate()
        self.network.assert_not_called()
        self.assertEqual(self.sent, [])

    def test_cache_bounded_to_recent_64(self):
        with patch.object(checks.time, "time", return_value=500) as now:
            for i in range(70):
                now.return_value += 1
                self.tags = [ollama("id" + str(i))]
                checks.run("ollama", self.config, state=self.state)
            stored = checks._recent(self.state)
            self.assertEqual(len(stored), 64)
            self.assertEqual(min(v["at"] for v in stored.values()), 507)


class ResponseContractTests(unittest.TestCase):
    def test_native_answers_require_exact_ids_types_ranges_and_complete_probabilities(self):
        base = native(dict(PAYLOAD, model="nimble"))
        bad = [
            None,
            {},
            dict(base, answers={}),
            dict(base, usage={"input_tokens": True}),
            dict(base, usage={"output_tokens": -1}),
            dict(base, answers={**base["answers"], "extra": {}}),
        ]
        for key, field, value in [
            ("kind", "type", "refusal"),
            ("kind", "type", "score"),
            ("kind", "choice", "x"),
            ("kind", "confidence", False),
            ("kind", "probabilities", {"작음": 1}),
            ("kind", "probabilities", {"작음": 0.7, "큼": 0.8}),
            ("level", "score", -1),
            ("level", "score", 2),
            ("level", "probabilities", {"0": 1, "2": 0}),
            ("level", "confidence", float("nan")),
            ("clear", "noul", True),
            ("clear", "noul", float("inf")),
            ("clear", "noul", -0.2),
            ("clear", "noul", 1.1),
        ]:
            variant = copy.deepcopy(base)
            variant["answers"][key][field] = value
            bad.append(variant)
        for raw in bad:
            with self.subTest(raw=raw), self.assertRaises(models.DecisionError):
                answers._native_answers(raw, PAYLOAD["questions"])

    def test_chat_only_accepts_exact_codes_no_partial_or_free_text(self):
        codes = {"q0": "A", "q1": "true", "q2": "B"}
        message = {"role": "assistant", "content": json.dumps(codes)}
        base = {"done": True, "done_reason": "stop", "message": message}
        bad = [
            dict(base, done=False),
            dict(base, done_reason="length"),
            dict(base, message=None),
            dict(base, message=dict(message, role="tool")),
            dict(base, message=dict(message, refusal="Declined")),
            dict(base, message=dict(message, tool_calls=[{}])),
            dict(base, message=dict(message, function_call=True)),
        ]
        for content in [
            "",
            "declined",
            '["A","true","B"]',
            '{"q0":"A","q0":"B","q1":"true","q2":"B"}',
            json.dumps(dict(codes, q0="Z")),
            json.dumps(dict(codes, q1=True)),
            json.dumps(dict(codes, q2=1)),
            json.dumps(dict(codes, q1="abstain")),
            json.dumps(dict(codes, q2=None)),
            json.dumps(dict(codes, extra="explanation")),
            json.dumps({"q0": "A", "q1": "true"}),
        ]:
            bad.append(dict(base, message=dict(message, content=content)))
        for raw in bad:
            with self.subTest(raw=raw), self.assertRaises(models.DecisionError):
                answers._chat_answers("ollama", raw, PAYLOAD["questions"])
        choice = {"message": message, "finish_reason": "stop"}
        for choices in [[], [choice, choice], [{"finish_reason": "length", "message": message}]]:
            with self.assertRaises(models.DecisionError):
                answers._chat_answers("lmstudio", {"choices": choices}, PAYLOAD["questions"])

    def test_load_policy_does_not_unload_a_preexisting_resident(self):
        for loaded, cold_flag in ((True, None), (False, 0)):
            selected = {
                "selected_provider": "ollama",
                "selected_model": "nimble",
                "method": "systemone",
                "loaded": loaded,
            }
            with patch.object(
                models, "request", return_value=dict(native(dict(PAYLOAD, model="nimble")), model="nimble")
            ) as post:
                answers.infer(PAYLOAD, selected, answers.prepare(PAYLOAD, selected, {}), None)
            self.assertEqual(post.call_args.args[2].get("keep_alive"), cold_flag)

    def test_mismatching_or_remote_reply_is_rejected(self):
        selected = {
            "selected_provider": "ollama",
            "selected_model": "nimble",
            "method": "systemone",
            "loaded": True,
        }
        for info in (
            {"model": "wrong"},
            {"model": "nimble", "remote_host": "other"},
            {"model": "nimble", "cloud": True},
        ):
            with (
                patch.object(
                    models, "request", return_value=dict(native(dict(PAYLOAD, model="nimble")), **info)
                ),
                self.assertRaises(models.DecisionError),
            ):
                answers.infer(PAYLOAD, selected, answers.prepare(PAYLOAD, selected, {}), None)
