"""Catalog and availability policy exercises. No live probes."""

import json
import time
import unittest
from unittest.mock import patch

from test_kit import kit
import test_routing

catalog = kit.model_catalog


def observed(*models):
    return {
        "sources": [
            {"name": "orca agent models", "status": "ok", "fetched_at": time.time(), "models": list(models)}
        ]
    }


class CatalogTests(unittest.TestCase):
    setUp = test_routing.RoutingTests.setUp
    save = test_routing.RoutingTests.save

    def cache(self, data):
        kit.write_json(self.state / catalog.FILE, data)

    def test_agy_discovery_keeps_ids_and_respects_effort(self):
        def read(config, *args):
            if args[:2] == ("agent", "installed"):
                return {"result": {"agents": [{"id": "antigravity"}]}}
            self.assertEqual(args, ("agent", "models", "--agent", "antigravity"))
            return {
                "result": {
                    "origin": "probe",
                    "fetchedAt": time.time() * 1000,
                    "models": [{"id": "gemini-4-neon", "efforts": [{"value": "high"}, {"value": "low"}]}],
                }
            }

        with patch.object(catalog.subprocess, "run") as run:
            run.return_value.stdout = "gemini-4-neon-high\tNeon (High)\n"
            data = catalog.discover({}, ["agy"], read, kit.AGENT_IDS)
        info = catalog.lookup(data, self.profiles["gemini-neon"])
        self.assertEqual(info["status"], "available")
        self.assertEqual(data["agy"]["sources"][1]["models"][0]["id"], "gemini-4-neon-high")
        p = {"agent": "agy", "model": "gemini-4-neon", "effort_mode": "flag", "effort": "low"}
        self.assertEqual(catalog.lookup(data, p)["status"], "unsupported_effort")
        self.assertEqual(catalog.lookup(data, {**p, "model": "gemini-4-neon-high"})["status"], "missing")

    def test_omp_thinking_and_missing_cli(self):
        def read(*args):
            raise ValueError("offline")

        with patch.object(catalog.subprocess, "run") as run:
            run.return_value.stdout = json.dumps(
                {"models": [{"selector": "demo/deep", "thinking": ["low", "high", "max"]}]}
            )
            data = catalog.discover({}, ["omp"], read, kit.AGENT_IDS)
            self.assertIn("--no-extensions", run.call_args.args[0])
        p = {"agent": "omp", "model": "demo/deep", "effort_mode": "flag", "effort": "medium"}
        self.assertEqual(catalog.lookup(data, p)["status"], "unsupported_effort")
        with patch.object(catalog.subprocess, "run", side_effect=OSError("PRIVATE_MARKER")):
            data = catalog.discover({}, ["omp"], read, kit.AGENT_IDS)
        self.assertEqual(catalog.lookup(data, p)["status"], "discovery_failed")
        self.assertNotIn("PRIVATE_MARKER", json.dumps(data))

    def test_missing_default_selects_approved_verified_only(self):
        self.cache({"agy": observed({"id": "gemini-4-neon", "efforts": ["low", "high"]})})
        config = {"candidates": {"review": ["gemini-neon", "deep"]}}
        with (
            patch.object(kit, "orca_read", side_effect=AssertionError("offline only")),
            patch.object(catalog.subprocess, "run", side_effect=AssertionError("offline only")),
        ):
            result = kit.route(config, self.state, "review", implementation_agent="codex")
        self.assertEqual(result["profile"], "gemini-neon")
        self.assertIn("missing", result["rejected"][0]["reason"])
        self.assertFalse(result["explicit"])
        self.assertEqual(kit.route(config, self.state, "review", profile="review")["status"], "blocked")
        self.assertEqual(kit.route(config, self.state, "review", agent="agy")["profile"], "gemini-neon")
        self.evidence.pop(kit.profile_key(self.profiles["gemini-neon"]))
        self.save()
        self.assertEqual(kit.route(config, self.state, "review", agent="agy")["status"], "blocked")
        self.assertEqual(kit.route(config, self.state, "review")["profile"], "deep")
        self.assertEqual(
            kit.route({"candidates": {"review": ["review"]}}, self.state, "review")["status"], "blocked"
        )

    def test_stale_or_unknown_catalog_not_negative_evidence(self):
        old = observed({"id": "another"})
        old["sources"][0]["fetched_at"] -= catalog.CACHE_SECONDS + 10
        self.cache({"agy": old})
        self.assertEqual(kit.route({}, self.state, "review")["profile"], "review")
        self.assertEqual(kit.catalog_status(self.state, self.profiles["review"])["status"], "stale")
        with patch.object(kit, "orca_read", side_effect=ValueError("offline")):
            result = kit.models({}, self.state, "claude", refresh=True)
        self.assertEqual(result["profiles"]["claude-sonnet"]["catalog"]["status"], "discovery_failed")
        with patch.object(kit, "orca_read", side_effect=AssertionError("offline only")):
            self.assertEqual(kit.models({}, self.state, "agy")["agents"]["agy"], old)

    def test_named_agent_quota_and_named_model_preserve_groups(self):
        self.cache({"claude": observed({"id": "sonnet"}, {"id": "opus"})})
        sonnet = self.profiles["claude-sonnet"]
        config = {
            "profiles": {"claude-sonnet": dict(sonnet, quota_groups=["separate"])},
            "candidates": {"review": ["claude-sonnet", "claude-opus"]},
        }
        kit.usage.observe(self.state, "claude", "a", "separate", 3, 300, time.time() + 500)
        kit.usage.observe(self.state, "claude", "a", "claude", 86, 300, time.time() + 500)
        self.assertEqual(kit.route(config, self.state, "review", agent="claude")["profile"], "claude-opus")
        self.assertEqual(
            kit.route(config, self.state, "review", agent="claude", model="sonnet")["status"], "blocked"
        )
        p = dict(sonnet, effort="medium")
        self.evidence[kit.profile_key(p)] = self.evidence[kit.profile_key(sonnet)]
        self.save()
        self.assertEqual(
            kit.route(config, self.state, "review", agent="claude", model="sonnet", effort="medium")[
                "status"
            ],
            "blocked",
        )

    def test_alias_change_requires_smoke_and_overlap_is_reported(self):
        self.cache({"claude": observed({"id": "sonnet", "resolved_model": "claude-sonnet-5-5"})})
        profile = self.profiles["claude-sonnet"]
        row = {**profile, "catalog": kit.catalog_status(self.state, profile)}
        args = kit.parser().parse_args(
            [
                "route",
                "--task-type",
                "review",
                "--implementation-agent",
                "omp",
                "--implementation-model",
                "anthropic/claude-sonnet-5-5",
            ]
        )
        self.assertEqual(
            kit.review_independence(row, args), {"tool": True, "model": False, "provider": False}
        )
        self.evidence[kit.profile_key(profile)]["resolved_model"] = "different-release"
        self.save()
        self.assertEqual(kit.route({}, self.state, "review", profile="claude-sonnet")["status"], "blocked")
        self.assertEqual(kit.verified_efforts({}, self.state, profile), [])

    def test_upgrade_rejects_incomplete_and_conflicting_inputs(self):
        prior = kit.route({}, self.state, "implementation")
        for invalid in (
            {"profile": "standard", "upgrades": 0},
            dict(prior, status="blocked"),
            dict(prior, explicit=None),
            dict(prior, agent="omp"),
        ):
            result = kit.route(
                {}, self.state, "implementation", prior=invalid, settled=True, failure="quality"
            )
            self.assertEqual(result["status"], "blocked")
        result = kit.route(
            {}, self.state, "implementation", prior=prior, settled=True, failure="quality", agent="claude"
        )
        self.assertEqual(result["status"], "blocked")

    def test_omp_default_effort_survives_unverified_or_unsupported_task_effort(self):
        p = {"agent": "omp", "model": "demo/verified", "effort": "high", "effort_mode": "flag"}
        config = {"profiles": {"worker": p}}
        record = self.evidence[kit.profile_key(self.profiles["standard"])]
        self.evidence[kit.profile_key(p)] = record
        self.save()

        def choose(**extra):
            return kit.route(config, self.state, "implementation", agent="omp", model=p["model"], **extra)

        self.assertEqual(choose()["effort"], "high")
        self.assertEqual(choose(effort="medium")["status"], "blocked")
        self.evidence[kit.profile_key(dict(p, effort="medium"))] = record
        self.save()
        self.assertEqual(choose()["effort"], "medium")
        self.cache({"omp": observed({"id": p["model"], "efforts": ["high"]})})
        self.assertEqual(choose()["effort"], "high")
        self.assertEqual(choose(effort="medium")["status"], "blocked")

    def test_empty_efforts_and_uninstalled_are_not_approval(self):
        p = self.profiles["standard"]
        for known, expected in ((True, "unsupported_effort"), (False, "available")):
            row = catalog._orca_models(
                {"models": [{"id": p["model"], "efforts": [], "effortsKnown": known}]}
            )[0]
            self.assertEqual(catalog.lookup({"codex": observed(row)}, p)["status"], expected)
        self.assertEqual(catalog._model("m", [])["efforts"], [])
        self.assertNotIn("efforts", catalog._model("m", None))
        agy = dict(observed({"id": "gemini-4-neon-high"}), orca_installed=False, checked_at=time.time())
        self.cache({"agy": agy})
        result = kit.route({}, self.state, "review", profile="gemini-neon")
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(
            kit.catalog_status(self.state, self.profiles["gemini-neon"])["status"], "not_installed"
        )
        agy["checked_at"] -= catalog.CACHE_SECONDS + 10
        self.assertEqual(catalog.lookup({"agy": agy}, self.profiles["gemini-neon"])["status"], "stale")

    def test_workspace_scoped_catalog_is_not_used_outside_workspace(self):
        cache = observed({"id": "other"})
        cache["sources"][0].update(workspace_specific=True, workspace="different")
        self.cache({"codex": cache})
        self.assertEqual(
            kit.catalog_status(self.state, self.profiles["standard"])["status"], "workspace_changed"
        )
        self.assertEqual(kit.route({}, self.state, "implementation")["status"], "ready")

    def test_upgrade_cannot_switch_back_to_low_effort_on_quota(self):
        policy = {"usage": {"alternatives": {"simple": ["light"]}}}
        kit.usage.observe(self.state, "codex", "a", "codex", 3, 300, time.time() + 300)
        kit.usage.observe(self.state, "agy", "b", "Gemini Models", 99, 300, time.time() + 300)
        prior = kit.route(policy, self.state, "simple")
        result = kit.route(policy, self.state, "simple", prior=prior, failure="quality", settled=True)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["launch_args"], [])

    def test_distinct_tool_can_still_be_same_model(self):
        row = {**self.profiles["gemini-neon"], "catalog": {}}
        args = kit.parser().parse_args(
            [
                "route",
                "--task-type",
                "review",
                "--implementation-agent",
                "omp",
                "--implementation-model",
                "google/gemini-4-neon",
            ]
        )
        self.assertFalse(kit.review_independence(row, args)["model"])
        row = {**self.profiles["claude-sonnet"], "catalog": {}}
        args.implementation_agent = "claude"
        args.implementation_model = None
        self.assertFalse(kit.review_independence(row, args)["provider"])
