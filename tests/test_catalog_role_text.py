"""A role projection renders the already-read text it is given, not a fresh read of the file."""
import unittest
from pathlib import Path

from test_harness import REPO  # noqa: F401 - adds lib/ to the test import path
from harness_core import catalog
from harness_core.studio import module_library

MARKER = "Pre-read body marker for this test."


class PreReadRoleTextTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(REPO) / "primitives" / "roles" / "builder.md"
        original = self.path.read_text(encoding="utf-8")
        head, _sep, _body = original.partition("\n---\n")
        self.text = head + "\n---\n\n" + MARKER + "\n"

    def test_role_projection_renders_the_supplied_text(self):
        for runtime in ("claude-code", "codex"):
            with self.subTest(runtime=runtime):
                supplied = catalog.role_projection(REPO, runtime, self.path, text=self.text)
                from_file = catalog.role_projection(REPO, runtime, self.path)
                self.assertIn(MARKER, supplied)
                self.assertNotIn(MARKER, from_file)

    def test_role_contract_and_frontmatter_use_the_supplied_text(self):
        fields, body = catalog.role_contract(REPO, "builder", self.text)
        self.assertEqual(fields["name"], "builder")
        self.assertEqual(body.strip(), MARKER)
        self.assertEqual(catalog.frontmatter(self.path, self.text)[1].strip(), MARKER)

    def test_the_library_renders_a_core_role_from_its_read_memo(self):
        rendered = module_library._rendered(Path(REPO), "roles", self.path, "builder",
                                            {self.path: self.text})
        self.assertIn(MARKER, rendered)
        self.assertTrue(rendered.startswith("---\nname: builder\n"))


if __name__ == "__main__":
    unittest.main()
