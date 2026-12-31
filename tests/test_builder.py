"""Tests for pinned upstream verification and deterministic ZIP output."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
import zipfile

spec = importlib.util.spec_from_file_location("builder", Path(__file__).resolve().parents[1] / "tools/build_release.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)

class BuilderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.name = builder.COMPONENT + "manifest.json"
        self.data = b'{"version":"2026.12.2"}\n'
        self.entry = {"path": self.name, "size": len(self.data), "sha": builder.blob_sha(self.data)}

    def test_exact_hash(self):
        self.assertEqual(builder.verified(self.name, self.data, self.entry), self.data)
        with self.assertRaises(ValueError):
            builder.verified(self.name, self.data.replace(b"2", b"3"), self.entry)

    def test_archive_root(self):
        path = self.base / "upstream.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("source/" + self.name, self.data)
        self.assertEqual(dict(builder.from_zip(path, [self.entry])), {self.name:self.data})

    def test_directory(self):
        path = self.base / "source" / self.name
        path.parent.mkdir(parents=True)
        path.write_bytes(self.data)
        self.assertEqual(dict(builder.from_directory(self.base, [self.entry])), {self.name:self.data})

    def test_deterministic_archive_and_path_validation(self):
        one, two = self.base / "one.zip", self.base / "two.zip"
        builder.write_archive(one, {self.name:self.data})
        builder.write_archive(two, {self.name:self.data})
        self.assertEqual(one.read_bytes(), two.read_bytes())
        with self.assertRaises(ValueError):
            builder.write_archive(two, {"../escape":b""})

if __name__ == "__main__":
    unittest.main()
