import hashlib
from pathlib import Path
import tempfile
import unittest

from materialize import DEMOS, RELEASE, assemble


class AssemblyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        self.project = self.repo / "field-control-center"
        (self.project / "demos").mkdir(parents=True)
        for name in DEMOS:
            (self.project / "demos" / name).write_bytes(name.encode())
        (self.project / "src").mkdir()
        (self.project / "src/local.py").write_bytes(b"print(1)\n")
        (self.project / "src/temp.key").write_bytes(b"not part of the release")
        (self.repo / "shared.md").write_bytes(b"a\nb\n")
        self.digest = hashlib.sha256(b"a\r\nb\r\n").hexdigest()
        (self.project / "sources.tsv").write_text(
            f"docs/guide.md\tshared.md\tcrlf\t644\t{self.digest}\n"
            "local.py\t-\traw\t755\t-\n", encoding="utf-8")
        self.output = self.repo / "output"

    def test_shared_and_local_sources_form_one_release(self):
        release = assemble(self.project, self.output) / RELEASE
        self.assertEqual((release / "docs/guide.md").read_bytes(), b"a\r\nb\r\n")
        self.assertEqual((release / "local.py").read_bytes(), b"print(1)\n")
        self.assertFalse((release / "temp.key").exists())
        self.assertIn(f"{self.digest}  docs/guide.md\n", (release / "SHA256SUMS").read_text())
        for name in DEMOS:
            self.assertEqual((self.output / name).read_bytes(), name.encode())
        with self.assertRaises(FileExistsError):
            assemble(self.project, self.output)

    def test_modified_shared_source_aborts_without_publishing(self):
        (self.repo / "shared.md").write_bytes(b"different snapshot")
        with self.assertRaisesRegex(ValueError, "Shared source differs"):
            assemble(self.project, self.output)
        self.assertFalse(self.output.exists())

    def test_traversal_in_manifest_cannot_escape_build(self):
        (self.project / "sources.tsv").write_text(
            "../outside\tshared.md\tcrlf\t644\t" + self.digest, encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "relative file"):
            assemble(self.project, self.output)
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
