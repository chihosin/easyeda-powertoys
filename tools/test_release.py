"""Exercise the local release gates without creating tags or touching an index."""

import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import release as R


class TagTests(unittest.TestCase):
    def test_versions(self):
        for suffix in ("", "rc1"):
            versions = {
                R.SDK: "0.5.0" + suffix,
                R.WORKFLOW: "0.5.0" + suffix,
                R.THERMAL: "0.1.0" + suffix,
                R.EM: "0.1.0" + suffix,
            }
            tag = "v" + versions[R.SDK]
            R.check_tag(tag, versions)
            for invalid in ("v0.4.9", tag + "-extra", "refs/heads/main", ""):
                with self.assertRaises(ValueError):
                    R.check_tag(invalid, versions)
            for name in versions:
                with self.assertRaises(ValueError):
                    R.check_tag(tag, {**versions, name: "0.1.0.dev1"})
            with self.assertRaises(ValueError):
                R.check_tag(
                    tag, {**versions, R.THERMAL: "0.1.0" if suffix else "0.1.0rc1"}
                )


class DistributionTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        bundle = self.root / "bundle"
        self.downloads = self.root / "downloads"
        self.assets = self.root / "assets"
        for sub in R.ADDONS.values():
            (bundle / sub).mkdir(parents=True)
        for name in R.NATIVE_FILES:
            (bundle / name).write_text(name)
        for name, version in R.versions().items():
            base = bundle / R.ADDONS.get(name, "")
            for f in R.filenames(name, version):
                (base / f).write_text(f)
        R.stage(bundle, self.downloads, "linux-x86_64")
        R.stage(bundle, self.downloads, "macos-arm64")

    def test_exact_contents(self):
        R.assemble(self.downloads, self.assets)
        self.assertEqual(len(list(self.assets.iterdir())), 11)
        for name, version in R.versions().items():
            files = (self.downloads / name / "dist").iterdir()
            self.assertEqual({p.name for p in files}, set(R.filenames(name, version)))
        for p in self.assets.glob("easyeda-cruncher-cli-*.tar.gz"):
            with tarfile.open(p) as tar:
                self.assertEqual(set(tar.getnames()), set(R.NATIVE_FILES))
                for info in tar:
                    self.assertEqual(
                        (info.uid, info.gid, info.uname, info.gname), (0, 0, "", "")
                    )
                    self.assertEqual(
                        bool(info.mode & 0o111), info.name == R.NATIVE_FILES[0]
                    )

    def test_corruption_or_extra_file(self):
        folder = self.downloads / R.SDK
        (folder / "dist" / "other.whl").touch()
        (folder / "SHA256SUMS").write_text(R.checksums(folder))
        with self.assertRaises(ValueError):
            R.assemble(self.downloads, self.assets)
        (folder / "dist" / "other.whl").unlink()
        (folder / "SHA256SUMS").write_text(R.checksums(folder))
        next((folder / "dist").glob("*.whl")).write_text("changed")
        with self.assertRaises(ValueError):
            R.assemble(self.downloads, self.root / "retry")

    def test_index_round_trip(self):
        R.assemble(self.downloads, self.assets)

        def index(url, timeout):
            if not url.endswith("/json"):
                return io.BytesIO((self.assets / url.split("/")[-1]).read_bytes())
            name, version = url.split("/")[-3:-1]
            files = [
                {
                    "filename": f,
                    "url": "https://test-files.pythonhosted.org/" + f,
                    "digests": {"sha256": R.sha256(self.assets / f)},
                }
                for f in R.filenames(name, version)
            ]
            return io.BytesIO(
                json.dumps(
                    {"info": {"name": name, "version": version}, "urls": files}
                ).encode()
            )

        with patch.object(R, "urlopen", index), patch("builtins.print"):
            R.fetch("testpypi", self.assets, self.root / "verified")
        self.assertEqual(len(list((self.root / "verified").iterdir())), 8)

    def test_index_mismatch(self):
        data = {
            "info": {"name": R.SDK, "version": "0.5.0"},
            "urls": [{"filename": "a.whl", "digests": {"sha256": "wrong"}}],
        }
        with (
            patch.object(
                R, "urlopen", return_value=io.BytesIO(json.dumps(data).encode())
            ),
            self.assertRaisesRegex(ValueError, "conflicting"),
        ):
            R.indexed_files("test.pypi.org", R.SDK, "0.5.0", {"a.whl": "expected"})
