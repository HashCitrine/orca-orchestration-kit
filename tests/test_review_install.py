"""Installer integration boundaries and interrupted rollback."""

import json
import subprocess
import sys
from unittest.mock import patch

from test_installer import Base, installer, sha, ROOT


class InstallerReviewTests(Base):
    def test_home_isolates_copied_manifest(self):
        home = self.root / "isolated"
        external = self.root / "external/orca-team/SKILL.md"
        external.parent.mkdir(parents=True)
        external.write_bytes(b"user")
        state = home / ".config/orca-orchestration-kit"
        state.mkdir(parents=True)
        (state / "manifest.json").write_text(json.dumps({str(external): sha(b"user")}))
        cmd = [sys.executable, "-B", str(ROOT / "kit.py"), "uninstall", "--home", str(home)]
        result = subprocess.run(cmd, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(external.read_bytes(), b"user")

    def test_manifest_only_owns_skill_files(self):
        self.state.mkdir()
        file = self.root / "unrelated.txt"
        file.write_bytes(b"test")
        (self.state / "manifest.json").write_text(json.dumps({str(file): sha(b"test")}))
        with self.assertRaises(ValueError):
            self.install(remove=True)
        self.assertEqual(file.read_bytes(), b"test")

    def test_rollback_preserves_edit_to_already_published_file(self):
        self.install()
        self.write_source({"SKILL.md": "v2", "scripts/run.py": "v2"})
        files = []
        publish = installer._publish

        def interrupt(tmp, path):
            if files:
                files[0].write_bytes(b"edited during update")
                raise OSError("write failed")
            publish(tmp, path)
            files.append(path)

        with patch.object(installer, "_publish", interrupt), self.assertRaises(OSError):
            self.install()
        self.assertEqual(files[0].read_bytes(), b"edited during update")
        with self.assertRaises(ValueError):
            self.install()

    def test_unsafe_journal_name_does_not_delete_neighbor(self):
        self.install()
        victim = self.target("codex").with_name("user-note")
        victim.write_bytes(b"mine")
        manifest = self.manifest()
        entry = manifest["files"][str(self.target("codex"))]
        entry["next"] = {"tmp": victim.name, "sha256": entry["sha256"], "agents": entry["agents"]}
        (self.state / "manifest.json").write_text(json.dumps(manifest))
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual(victim.read_bytes(), b"mine")

    def test_v0_root_alias_and_same_content_duplicates_migrate(self):
        dest = self.dest["codex"]
        dest.mkdir(parents=True)
        alias = self.root / "account-skills"
        alias.symlink_to(dest, target_is_directory=True)
        old = self.target("codex")
        old.parent.mkdir()
        old.write_bytes(b"old")
        self.state.mkdir()
        data = {str(alias / "orca-team" / "SKILL.md"): sha(b"old")}
        path = self.state / "manifest.json"
        path.write_text(json.dumps(data))
        self.assertEqual(self.install(update=True, dry_run=True)["conflicts"], [])
        data[str(old)] = sha(b"other")
        path.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            self.install(update=True)
        data[str(old)] = sha(b"old")
        path.write_text(json.dumps(data))
        self.install(update=True)
        self.assertEqual(old.read_bytes(), b"v1")
        self.assertEqual(self.manifest()["files"][str(old)]["agents"], ["codex"])
        self.assertNotIn(str(alias / "orca-team" / "SKILL.md"), self.manifest()["files"])

    def test_v0_moved_root_is_deferred_on_default_update(self):
        self.state.mkdir()
        old = self.root / "old" / "orca-team/SKILL.md"
        old.parent.mkdir(parents=True)
        old.write_bytes(b"keep")
        (self.state / "manifest.json").write_text(json.dumps({str(old): sha(b"keep")}))
        for _ in range(2):
            result = self.install(update=True)
            self.assertEqual(result["removed"], [])
            self.assertEqual(result["deferred"], [str(old)])
            self.assertEqual(old.read_bytes(), b"keep")
            self.assertIn(str(old), self.manifest()["files"])

    def test_edit_while_staging_preserved(self):
        self.install(agents=["omp"])
        self.write_source({"SKILL.md": "new"})
        target = self.target("omp")
        original = installer._stage

        def stage(tmp, data, mode):
            original(tmp, data, mode)
            if data == b"new":
                target.write_bytes(b"keep concurrent change")

        with patch.object(installer, "_stage", stage), self.assertRaises((ValueError, OSError)):
            self.install(update=True)
        self.assertEqual(target.read_bytes(), b"keep concurrent change")
