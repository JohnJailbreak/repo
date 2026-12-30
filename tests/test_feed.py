import hashlib
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import feed
import releases
import verify

PACKAGE = "com.example.tweak"
NAME = releases.filename(PACKAGE, "1.2.3")
ITEM = {"package": PACKAGE, "project": "example"}
SHA = "f" * 64


def metadata():
    return {
        "published_at": "2026-01-01", "draft": False, "prerelease": False,
        "tag_name": "v1.2.3",
        "assets": [{"name": key, "digest": "sha256:" + SHA, "state": "uploaded", "size": 4}
                   for key in (NAME, "SHA256SUMS", NAME.replace("arm64", "arm"))],
    }


class ReleaseTests(unittest.TestCase):
    def test_only_exact_rootless_asset(self):
        release = releases.select_release(ITEM, metadata())
        self.assertEqual(release["version"], "1.2.3")
        self.assertEqual(set(release["assets"]), {NAME, "SHA256SUMS"})
        for drop in (0, 1):
            invalid = metadata()
            invalid["assets"].pop(drop)
            with self.assertRaises(ValueError):
                releases.select_release(ITEM, invalid)

    def test_reject_unstable_or_incomplete(self):
        for override in ({"draft": True}, {"prerelease": True}, {"published_at": None},
                         {"tag_name": "v1.2.3-beta"}, {"tag_name": "v1.2.3/../x"}):
            with self.subTest(override), self.assertRaises(ValueError):
                releases.select_release(ITEM, metadata() | override)
        for field, value in [("state", "new"), ("digest", None), ("size", 0)]:
            data = metadata()
            data["assets"][0][field] = value
            with self.assertRaises(ValueError):
                releases.select_release(ITEM, data)

    def test_sums_select_exact_name_once(self):
        for prefix in ("", "./", "*", "*./"):
            releases.check_sums(f"{SHA}  {prefix}{NAME}\n".encode(), NAME, SHA)
        valid = f"{SHA}  ./{NAME}\n".encode()
        for bad in (b"", valid + valid, valid.replace(b"arm64", b"arm"),
                    valid.replace(b"ffff", b"aaaa"), valid.replace(b"./", b"../")):
            with self.assertRaises(ValueError):
                releases.check_sums(bad, NAME, SHA)

    def test_changed_download_is_rejected(self):
        release = releases.select_release(ITEM, metadata())
        sums = f"{SHA}  ./{NAME}\n".encode()
        release["assets"]["SHA256SUMS"] = {
            "sha256": hashlib.sha256(sums).hexdigest(), "size": len(sums)}
        with patch("releases.fetch", side_effect=[sums, b"fake"]):
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                releases.download(ITEM, release)

    def test_control_continuation_and_duplicates(self):
        fields = releases.parse_control("Name: Test\nDescription: hi\n there\n")
        self.assertEqual(fields["Description"], "hi\n there")
        with self.assertRaises(ValueError):
            releases.parse_control("Name: Test\nname: Other\n")

    def test_stable_schedule_and_cached_old_deb(self):
        first = {PACKAGE: {"version": "1.2.3", "sha256": SHA}}
        state = feed.plan("head", first, {})
        self.assertEqual(feed.plan("head", first, state), state)
        self.assertNotEqual(feed.plan("new", first, state), state)
        updated = {PACKAGE: {"version": "1.10.0", "sha256": "e" * 64},
                   "second": {"version": "0.3.0", "sha256": "a" * 64}}
        next_state = feed.plan("head", updated, state)
        self.assertEqual(next_state["packages"][PACKAGE]["previous"], first[PACKAGE])
        self.assertEqual(feed.plan("head", updated, next_state), next_state)
        for version in ("1.2.3", "1.2.2"):
            with self.assertRaises(ValueError):
                feed.plan("head", {PACKAGE: {"version": version, "sha256": "0" * 64}}, state)

    def test_unchanged_poll_skips_download(self):
        first = {PACKAGE: {"version": "1.2.3", "sha256": SHA}}
        with patch.dict("os.environ", {"GITHUB_SHA": "head"}), \
             patch("feed.catalog", return_value=[ITEM]), \
             patch("feed.latest", return_value=first[PACKAGE]), \
             patch("feed.deployed_state", return_value=feed.plan("head", first, {})), \
             patch("feed.assemble") as assemble:
            self.assertFalse(feed.build(sync=True, skip_unchanged=True))
            assemble.assert_not_called()


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def deb(self, package=PACKAGE, arch="iphoneos-arm64", prefix="var/jb"):
        stage = self.root / package
        (stage / "DEBIAN").mkdir(parents=True)
        (stage / "DEBIAN").chmod(0o755)
        (stage / "DEBIAN" / "control").write_text(
            f"Package: {package}\nName: Test & Demo\nVersion: 1.2.3\n"
            f"Architecture: {arch}\nDescription: Test only\n"
            "Depends: firmware (>= 16.0)\nMaintainer: Test <test@example.org>\n")
        payload = stage / prefix / "Library"
        payload.mkdir(parents=True)
        (payload / "example").write_text("Test fixture")
        path = self.root / (package + ".deb")
        subprocess.run(["dpkg-deb", "--build", "--root-owner-group", stage, path],
                       check=True, stdout=subprocess.DEVNULL)
        return path

    def test_reject_wrong_control_and_rootful_layout(self):
        path = self.deb()
        with self.assertRaisesRegex(ValueError, "Version"):
            releases.inspect_deb(path, PACKAGE, "1.0.0")
        with self.assertRaisesRegex(ValueError, "Package"):
            releases.inspect_deb(path, "another", "1.2.3")
        with self.assertRaisesRegex(ValueError, "Architecture"):
            releases.inspect_deb(self.deb("wrong", arch="iphoneos-arm"), "wrong", "1.2.3")
        with self.assertRaisesRegex(ValueError, "Non-rootless"):
            releases.inspect_deb(self.deb("bad", prefix=""), "bad", "1.2.3")

    def test_multitweak_build_and_corruption(self):
        icon = releases.catalog()[0]["icon"]
        items = [{"project": name, "package": "com.test." + name, "icon": icon,
                  "summary": "Test <example>", "compatibility": "iOS 16+", "notes": []}
                 for name in ("first", "second")]
        data = {item["package"]: self.deb(item["package"]).read_bytes() for item in items}
        versions = {key: {"version": "1.2.3", "sha256": hashlib.sha256(body).hexdigest()}
                    for key, body in data.items()}
        site = self.root / "site"
        with patch.dict("os.environ", {"GITHUB_SHA": "test"}), \
             patch("feed.catalog", return_value=items), patch("feed.OUTPUT", site), \
             patch("feed.latest", side_effect=lambda item: versions[item["package"]]), \
             patch("feed.download", side_effect=lambda item, _: data[item["package"]]):
            self.assertTrue(feed.build(sync=False, skip_unchanged=False))
        self.assertIn("Test &amp; Demo", (site / "index.html").read_text())
        self.assertIn("Test &lt;example&gt;", (site / "index.html").read_text())
        with patch("verify.catalog", return_value=items):
            verify.verify(lambda name: (site / name).read_bytes(), "test")
            with self.assertRaisesRegex(ValueError, "Deb checksum"):
                verify.verify(lambda name: b"bad" if name.endswith(".deb") else (site / name).read_bytes())
            (site / "Packages.zst").write_bytes(b"bad")
            with self.assertRaisesRegex(ValueError, "SHA256"):
                verify.verify(lambda name: (site / name).read_bytes())
