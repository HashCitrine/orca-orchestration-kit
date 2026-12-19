"""Test the repository entry point, installed interface and local documentation."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import unquote

import kit

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "orca-team"


class DistributionTests(unittest.TestCase):
    def test_relative_links_and_anchors(self):
        sources = [ROOT / "README.md", *(ROOT / "docs").glob("*.md"), *SKILL.rglob("*.md")]
        for source in sources:
            body = source.read_text(encoding="utf-8")
            for link in re.findall(r"\]\(([^)]+)\)", body):
                if "://" in link:
                    continue
                with self.subTest(source=source.name, link=link):
                    path, _, fragment = unquote(link).partition("#")
                    dest = (source.parent / path).resolve() if path else source
                    self.assertTrue(dest.is_file() or dest.is_dir(), dest)
                    if SKILL in source.parents:
                        self.assertIn(SKILL, dest.parents, "installed reference must be self-contained")
                    if fragment:
                        headings = re.findall(r"^#+ (.*)$", dest.read_text(encoding="utf-8"), re.M)
                        anchors = {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headings}
                        self.assertIn(fragment, anchors)

    def test_config_example_and_builtin_routes(self):
        example = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        kit.validate_config(example, "route")
        for config in (example, {}):
            profiles, routes = kit.routing_config(config)
            for task, baseline in routes.items():
                with self.subTest(task=task):
                    self.assertEqual(kit.candidate_names(config, task)[0], baseline)
                    for name in kit.candidate_names(config, task):
                        self.assertTrue(kit.automatic_effort_ok(profiles[name]))

    def test_korean_json_on_restricted_encoding_and_command_scoping(self):
        with tempfile.TemporaryDirectory(prefix="orca 한글 ") as tmp:
            home = Path(tmp) / "trial"

            def run(*args):
                return subprocess.run(
                    [sys.executable, "-B", str(ROOT / "kit.py"), *args, "--home", str(home)],
                    capture_output=True,
                    cwd=tmp,
                    env={**os.environ, "PYTHONIOENCODING": "ascii"},
                )

            for args in (
                ("install", "--agent", "codex", "--dry-run"),
                ("route", "--task-type", "review", "--candidates"),
            ):
                result = run(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(json.loads(result.stdout.decode("utf-8")))
            self.assertFalse(home.exists())
            for args in (
                ("doctor", "--agent", "omp"),
                ("install", "--profile", "standard"),
                ("uninstall", "--task-type", "design"),
                ("route", "--task-type", "design", "--dry-run"),
            ):
                result = run(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn(b"Traceback", result.stderr)
            self.assertFalse(home.exists())

    def test_readonly_model_list_and_route_do_not_change_legacy_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            state = home / ".config/orca-orchestration-kit"
            state.mkdir(parents=True)
            old = state / "setup-observation.json"
            old.write_text('{"identities": {}}', encoding="utf-8")
            before = {f.name: f.read_bytes() for f in state.iterdir()}
            for args in (("models", "list", "--agent", "agy"), ("route", "--task-type", "simple")):
                subprocess.run(
                    [sys.executable, "-B", str(ROOT / "kit.py"), *args, "--home", tmp],
                    capture_output=True,
                    cwd=tmp,
                    check=True,
                )
            self.assertEqual(before, {f.name: f.read_bytes() for f in state.iterdir()})
