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
