# SPDX-License-Identifier: MIT
"""Module library guards: malformed manifests, the fork size limit and metadata-only hooks."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

from harness_core.studio import module_library  # noqa: E402


class ModuleLibraryGuardTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(os.path.realpath(self.temporary.name))

    def test_a_manifest_kind_that_is_not_an_object_reads_as_no_manifest(self):
        root = self.base / "team"
        root.mkdir()
        (root / "manifests.json").write_text(json.dumps({
            "schema_version": 1, "skills": ["example"],
            "rules": {"kept": {"summary": "kept"}}}), encoding="utf-8")
        self.assertIsNone(module_library._manifest(root, "skills", "example"))
        self.assertEqual(module_library._manifest(root, "rules", "kept"), {"summary": "kept"})

    def test_a_rule_over_the_fork_byte_limit_is_not_forkable(self):
        primitives = self.base / "primitives"
        (primitives / "rules").mkdir(parents=True)
        (primitives / "rules" / "small.md").write_text("# Small\n", encoding="utf-8")
        (primitives / "rules" / "large.md").write_bytes(
            b"x" * (module_library.MAX_FORK_FILE_BYTES + 1))
        self.assertIsNotNone(module_library.module_files(primitives, "rules", "small"))
        self.assertIsNone(module_library.module_files(primitives, "rules", "large"))
        self.assertIsNone(module_library.module_bytes(primitives, "rules", "large"))

    def test_a_module_file_removed_during_the_read_is_a_missing_module(self):
        primitives = self.base / "primitives"
        rule = primitives / "rules" / "gone.md"
        asset = primitives / "skills" / "going" / "asset.txt"
        for path in (rule, asset, asset.with_name("SKILL.md")):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("text\n", encoding="utf-8")
        real = Path.is_file

        def removed_once_seen(path):
            seen = real(path)
            if path in (rule, asset):
                path.unlink()
            return seen

        with mock.patch.object(Path, "is_file", removed_once_seen):
            self.assertIsNone(module_library.module_bytes(primitives, "rules", "gone"))
            self.assertIsNone(module_library.module_bytes(primitives, "skills", "going"))
        self.assertFalse(rule.exists() or asset.exists())

    def test_metadata_only_inventory_does_not_read_hook_source(self):
        home = self.base / "home"
        path = home / ".config" / "agent-harness" / "config.json"
        path.parent.mkdir(parents=True)
        path.write_text((ROOT / "config.example.json").read_text(encoding="utf-8"),
                        encoding="utf-8")
        original = Path.read_text
        hooks = ROOT / "policy" / "hooks"

        def refusing(target, *args, **kwargs):
            if target.suffix == ".py" and hooks in target.parents:
                raise PermissionError("refused")
            return original(target, *args, **kwargs)

        with mock.patch.dict(os.environ, {"HARNESS_HOME": str(home)}), \
                mock.patch.object(Path, "read_text", refusing):
            payload = module_library.inventory(ROOT, metadata_only=True)
        found = [item for item in payload["modules"] if item["kind"] == "hooks"]
        self.assertTrue(found)
        self.assertTrue(all(item["source"]["text"] == "" for item in found))
        with mock.patch.dict(os.environ, {"HARNESS_HOME": str(home)}):
            full = module_library.inventory(ROOT)
        self.assertTrue(all(item["source"]["text"] for item in full["modules"]
                            if item["kind"] == "hooks"))


if __name__ == "__main__":
    unittest.main()
