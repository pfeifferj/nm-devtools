"""Exercise the release helpers offline with an inert checkout and staged files."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "release" / "release-container.sh"
PROJECT = "NetworkManager/NetworkManager"
HOST = "gitlab.freedesktop.org"
API = f"https://{HOST}/api/v4/projects/411"
CURL = r'''
curl() {
    local url=${!#}
    echo "$url" >> requests
    [[ -f ${url##*/}.json ]] || return 22
    cat "${url##*/}.json"
}
'''


class ReleaseContainerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "built"
        self.out = self.root / "release out"
        self.source.mkdir()
        self.out.mkdir()
        release = self.root / "contrib/fedora/rpm/release.sh"
        release.parent.mkdir(parents=True)
        release.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > arguments\nexit "$RESULT"\n')
        release.chmod(0o755)

    def invoke(self, command, *args, **kwargs):
        env = dict(PATH=os.defpath, HOME=str(self.root), NM_RELEASE_TOKEN="fixture", RESULT="0")
        return subprocess.run(
            ["/bin/bash", "-euc", 'source "$1"; shift\n' + CURL + command, "_", str(SCRIPT), *args],
            cwd=self.root, env={**env, **kwargs}, capture_output=True, text=True, timeout=10,
        )

    def test_target(self):
        for project, host, args, expected in (
            (PROJECT, HOST, ["minor", "--no-test"], 0),
            ("example/fork", HOST, ["minor"], 0),
            ("example/fork", HOST, ["minor", "--no-check-news", "--no-test"], 1),
            ("example/fork", HOST, ["--no-test", "rc1"], 1),
            (PROJECT, "other.example", ["minor"], 1),
            (PROJECT, "other.example", ["minor", "--no-test"], 1),
        ):
            with self.subTest(project=project, host=host, args=args):
                result = self.invoke('check_target "$@"', *args, NM_RELEASE_HOST=host,
                                     NM_RELEASE_PROJECT=project)
                self.assertEqual(result.returncode, expected, result.stderr)

    def test_checkout_populates_local_stable_heads_only_for_stable_releases(self):
        for branch in ("", "nm-1-56"):
            with self.subTest(branch=branch):
                result = self.invoke("""
                    git() { printf '%s\\n' "$@"; }
                    checkout_release
                """, BRANCH=branch)
                self.assertEqual(result.returncode, 0, result.stderr)
                expected = ["fetch", "-q", "origin", "refs/notes/*:refs/notes/*"]
                if branch:
                    expected.extend(["refs/heads/nm-*:refs/heads/nm-*", "checkout", branch])
                self.assertEqual(result.stdout.splitlines(), expected)

    def build(self, version):
        name = f"NetworkManager-{version}.tar.xz"
        archive = self.source / name
        checksum = self.source / (name + ".sha256sum")
        archive.write_bytes(b"release")
        checksum.write_bytes(b"checksum")
        return archive, checksum

    def export(self, status=0, mode="minor", setup=""):
        return self.invoke(setup + '\nrun_release "$@"', str(self.source), str(self.out), mode,
                           RESULT=str(status))

    def release_record(self, version):
        url = f"{API}/packages/generic/NetworkManager/{version}/NetworkManager-{version}.tar.xz"
        return {"tag_name": version, "assets": {"links": [{"url": url}, {"url": url + ".sha256sum"}]}}

    def test_unconfirmed_publication_preserves_exports_and_does_not_repeat_writes(self):
        archive, checksum = self.build("1.56.2")
        self.assertEqual(self.export().returncode, 0)
        self.assertFalse((self.root / "requests").exists())
        missing = self.release_record("1.56.2")
        missing["assets"]["links"].pop()
        for record in (None, "", "{}", json.dumps(missing), json.dumps(self.release_record("1.56.3"))):
            with self.subTest(record=record):
                if record is not None:
                    (self.root / "1.56.2.json").write_text(record)
                result = self.invoke('run_release "$@"', str(self.source), str(self.out), "--no-test", "minor")
                self.assertEqual(result.returncode, 1)
                self.assertEqual((self.root / "arguments").read_text().splitlines()[:2], ["--no-test", "minor"])
                self.assertEqual((self.root / "requests").read_text().splitlines(), [f"{API}/releases/1.56.2"])
                (self.root / "requests").unlink()
                for file in (archive, checksum):
                    self.assertEqual((self.out / file.name).read_bytes(), file.read_bytes())

    def test_post_push_failure_preserves_both_rc1_builds_and_status(self):
        files = self.build("1.58-rc1") + self.build("1.59.0-dev")
        result = self.export(42, mode="rc1")
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertEqual((self.root / "arguments").read_text().splitlines(),
                         ["rc1", "--gitlab-token", "fixture"])
        for file in files:
            self.assertEqual((self.out / file.name).read_bytes(), file.read_bytes())

    def test_rc1_needs_both_builds_and_keeps_the_first_on_failure(self):
        first = self.build("1.58-rc1")
        for status in (0, 38):
            with self.subTest(status=status):
                result = self.export(status, mode="rc1")
                self.assertEqual(result.returncode, status or 1)
                for file in first:
                    self.assertEqual((self.out / file.name).read_bytes(), file.read_bytes())
        second = self.build("1.59.0-dev")
        for version in ("1.58-rc1", "1.59.0-dev"):
            (self.root / f"{version}.json").write_text(json.dumps(self.release_record(version)))
        result = self.invoke('run_release "$@"', str(self.source), str(self.out),
                             "--no-check-news", "rc1", "--no-test")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertCountEqual((self.root / "requests").read_text().splitlines(),
                              [f"{API}/releases/1.58-rc1", f"{API}/releases/1.59.0-dev"])
        self.assertEqual((self.root / "arguments").read_text().splitlines(),
                         ["--no-check-news", "rc1", "--no-test", "--gitlab-token", "fixture"])
        self.assertTrue((self.out / "release-rc1.log").is_file())
        for file in first + second:
            self.assertEqual((self.out / file.name).read_bytes(), file.read_bytes())

    def test_two_unrelated_builds_do_not_satisfy_rc1_or_minor(self):
        self.build("1.58-rc1")
        self.build("1.56.2")
        for mode in ("rc1", "minor"):
            with self.subTest(mode=mode):
                self.assertNotEqual(self.export(mode=mode).returncode, 0)

    def test_no_build_is_an_error_and_preserves_upstream_failure(self):
        self.assertNotEqual(self.export().returncode, 0)
        self.assertEqual(self.export(19).returncode, 19)

    def test_export_collision_does_not_replace_one_member(self):
        archive, checksum = self.build("1.56.2")
        (self.out / archive.name).write_bytes(b"older")
        (self.out / checksum.name).mkdir()
        self.assertNotEqual(self.export().returncode, 0)
        self.assertEqual((self.out / archive.name).read_bytes(), b"older")

    def test_log_failure_keeps_archive_and_upstream_status(self):
        pair = self.build("1.56.2")
        (self.out / "release-minor.log").mkdir()
        for status in (0, 17):
            with self.subTest(status=status):
                self.assertEqual(self.export(status).returncode, status or 1)
                for file in pair:
                    self.assertEqual((self.out / file.name).read_bytes(), file.read_bytes())

    def test_missing_member_keeps_other_complete_pairs(self):
        pair = self.build("1.58-rc1")
        for index in (0, 1):
            with self.subTest(missing=index):
                incomplete = self.build("1.59.0-dev")
                incomplete[index].unlink()
                result = self.export(mode="rc1")
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(all((self.out / file.name).is_file() for file in pair))
                self.assertFalse(any((self.out / file.name).exists() for file in incomplete))

    def test_interrupted_copy_preserves_previous_build(self):
        files = self.build("1.56.2")
        self.assertEqual(self.export().returncode, 0)
        original = {file.name: file.read_bytes() for file in files}
        for status in (0, 37):
            with self.subTest(status=status):
                result = self.export(status, setup="""
                    cp() { printf partial > "$4/${2##*/}"; return 130; }
                """)
                self.assertEqual(result.returncode, status or 1)
                self.assertFalse(list(self.out.glob(".release.*")))
                for name, contents in original.items():
                    self.assertEqual((self.out / name).read_bytes(), contents)


if __name__ == "__main__":
    unittest.main()
