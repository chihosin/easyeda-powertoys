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
        self.bundle = bundle

    def test_exact_contents(self):
        R.assemble(self.downloads, self.assets)
        native = R.native_archive("linux-x86_64")
        expected = {
            "SHA256SUMS",
            native,
            "install.sh",
            "install.ps1",
            "constraints.txt",
        }
        for name, version in R.versions().items():
            expected.update(R.filenames(name, version))
        self.assertEqual({p.name for p in self.assets.iterdir()}, expected)
        self.assertEqual(
            (self.assets / "SHA256SUMS").read_text(), R.checksums(self.assets)
        )
        windows = (self.assets / "install.ps1").read_text(encoding="ascii")
        self.assertIn(f"$Version = '{R.versions()[R.SDK]}'", windows)
        self.assertIn(
            (R.ROOT / "src/py/easyeda_powertoys/_manage.py").read_text(), windows
        )
        self.check_native(self.assets / native)

    def test_manual_macos_build_is_separate(self):
        output = self.root / "manual"
        R.stage(self.bundle, output, "macos-arm64")
        archive = R.native_archive("macos-arm64")
        folder = output / "native-macos-arm64"
        self.assertEqual(list(output.iterdir()), [folder])
        self.assertEqual({p.name for p in folder.iterdir()}, {archive, "SHA256SUMS"})
        self.assertEqual((folder / "SHA256SUMS").read_text(), R.checksums(folder))
        self.check_native(folder / archive)
        folder.rename(self.downloads / folder.name)
        R.assemble(self.downloads, self.assets)
        self.assertFalse((self.assets / archive).exists())
        (self.downloads / "native-linux-x86_64").rename(self.root / "missing")
        with self.assertRaisesRegex(ValueError, "native-linux-x86_64"):
            R.assemble(self.downloads, self.root / "retry")

    def check_native(self, path):
        with tarfile.open(path) as tar:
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
