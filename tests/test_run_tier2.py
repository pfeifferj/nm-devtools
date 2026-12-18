"""Drive the tier 2 helper against ordered, offline GitLab jobs responses."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "release/run-tier2.sh"
GET = "GET /pipelines/42/jobs?per_page=100&page="
STUB = """
from pathlib import Path
import sys

args = sys.argv
method = args[args.index("-X") + 1]
path = args[-1].split("NetworkManager%2FNetworkManager", 1)[1]
with open("requests", "a+") as history:
    history.seek(0)
    step = len(history.readlines())
    print(method, path, file=history)
response = Path(str(step))
if not response.exists():
    sys.exit(22)
print(response.read_text())
"""


def image(status):
    return {"name": "tier2:fedora:rawhide@prep", "stage": "prep", "id": 1, "status": status}


def check(status, job_id=2):
    return {"name": "t_fedora:rawhide", "stage": "tier2", "id": job_id, "status": status}


class Tier2Test(unittest.TestCase):
    def run_helper(self, responses, *, timeout=20):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "python3").symlink_to(sys.executable)
            curl = root / "curl"
            curl.write_text(f"#!{sys.executable}\n" + STUB)
            curl.chmod(0o755)
            for step, response in enumerate(responses):
                (root / str(step)).write_text(json.dumps(response))
            env = {"PATH": tmp, "NM_RELEASE_TOKEN": "fixture", "NM_TIER2_TIMEOUT": str(timeout),
                   "NM_TIER2_POLL_SECONDS": "1"}
            result = subprocess.run([str(SCRIPT), "42"], cwd=tmp, env=env, timeout=timeout + 3,
                                    capture_output=True, text=True)
            return result, (root / "requests").read_text().splitlines()

    def test_waits_for_prep_and_retries_only_skipped_tier2_tests_once(self):
        unrelated = [
            {"name": "t_fedora:43", "stage": "tier3", "id": 3, "status": "skipped"},
            {"name": "tier3:fedora:43@prep", "stage": "prep", "id": 4, "status": "manual"},
            {"name": "t_fedora:44: [meson+clang]", "stage": "tier1", "id": 6, "status": "skipped"},
        ]
        result, calls = self.run_helper([
            [image("manual"), check("skipped"), *unrelated], {},
            [image("running"), check("skipped"), *unrelated],
            [image("success"), check("skipped"), *unrelated], {},
            [image("success"), check("skipped"), *unrelated],
            [image("success"), check("pending", 5), *unrelated],
            [image("success"), check("success", 5), *unrelated],
        ])
        self.assertEqual(result.returncode, 0, result.stderr)
        page = GET + "1"
        self.assertEqual(calls, [page, "POST /jobs/1/play", page, page, "POST /jobs/2/retry", page, page, page])

    def test_checks_image_test_pairs_across_pages(self):
        first = [image("success"), check("success"),
                 dict(image("success"), name="tier2:centos:stream10@prep", id=3)]
        first.extend(dict(check("success", n), name=f"job{n}", stage="tier1") for n in range(4, 101))
        for status in ("success", "failed"):
            with self.subTest(status=status):
                second = [dict(check(status, 101), name="t_centos:stream10")]
                result, calls = self.run_helper([first, second])
                self.assertEqual(result.returncode == 0, status == "success", result.stderr)
                self.assertEqual(calls, [GET + "1", GET + "2"])

    def test_mismatched_images_and_tests_stop_before_any_submission(self):
        for build, test in (("success", "success"), ("manual", "skipped"), ("success", "skipped")):
            with self.subTest(build=build, test=test):
                result, calls = self.run_helper([[image(build), dict(check(test), name="t_centos:stream9")]])
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(calls, [GET + "1"])

    def test_other_tier2_jobs_must_succeed_but_are_never_retried(self):
        for status in ("success", "skipped"):
            with self.subTest(status=status):
                extra = dict(check(status, 3), name="check-artifacts")
                result, calls = self.run_helper([[image("success"), check("success"), extra]])
                self.assertEqual(result.returncode == 0, status == "success", result.stderr)
                self.assertEqual(calls, [GET + "1"])

    def test_rejects_empty_selection_and_failed_jobs(self):
        for jobs in ([], [image("success")], [check("success")],
                     [image("failed"), check("skipped")],
                     [image("success"), check("canceled")],
                     [image("success"), check("failed")]):
            with self.subTest(jobs=jobs):
                result, calls = self.run_helper([jobs])
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(calls, [GET + "1"])

    def test_missing_job_after_retry_cannot_look_successful(self):
        done = [dict(check("success", 3), name="t_centos:stream9"),
                dict(image("success"), name="tier2:centos:stream9@prep", id=4)]
        result, calls = self.run_helper([[image("success"), *done, check("skipped")], {}, done])
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls, [GET + "1", "POST /jobs/2/retry", GET + "1"])

    def test_submission_error_is_not_replayed(self):
        result, calls = self.run_helper([[image("manual"), check("skipped")]])
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls, [GET + "1", "POST /jobs/1/play"])

    def test_running_build_reaches_deadline_without_retrying(self):
        result, calls = self.run_helper([[image("running"), check("skipped")]], timeout=1)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls, [GET + "1"])


if __name__ == "__main__":
    unittest.main()
