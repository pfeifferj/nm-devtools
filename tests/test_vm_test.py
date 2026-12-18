import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VM_TEST = ROOT / "bin" / "vm-test"

# The guest is the local machine: ssh and scp act on local paths under the
# test's temporary directory, and testvm only logs what it was asked to do.
FAKES = {
    "node": """#!/usr/bin/env python3
import json, sys
from pathlib import Path
snapshot = Path(sys.argv[-1])
if snapshot.read_bytes() != (Path(__file__).parent.parent / 'task.manifest.json').read_bytes():
    sys.exit(1)
sys.stdout.write(json.loads(snapshot.read_bytes())['id'])
""",
    "testvm": """#!/bin/sh
if [ "$1" = host ]; then echo guest; exit 0; fi
echo "$*" >> "$FAKE_LOG"
if [ "$1" = rollback ] && [ -e "$FAKE_FAIL_ROLLBACK_AFTER" ]; then exit 1; fi
""",
    "ssh": """#!/bin/sh
while [ "$1" != guest ]; do shift; done
shift
case "$*" in
    "date -u -s "*) exit 0 ;;
    journalctl*) exit "${FAKE_JOURNAL_EXIT:-0}" ;;
esac
exec sh -c "$*"
""",
    "scp": '#!/bin/sh\ncp -p "$3" "${4#guest:}"\n[ -z "$FAKE_CORRUPT" ] || echo x >> "${4#guest:}"\n',
    "timedatectl": "#!/bin/sh\n",
    "chronyc": "#!/bin/sh\n",
}


class VmTestTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        fakes = self.tmp / "fakes"
        fakes.mkdir()
        for name, body in FAKES.items():
            (fakes / name).write_text(body)
            (fakes / name).chmod(0o755)
        # vm-test runs the testvm in its own directory
        self.vm_test = fakes / "vm-test"
        shutil.copy(VM_TEST, self.vm_test)
        self.log = self.tmp / "testvm.log"
        self.out = self.tmp / "evidence"
        self.guest = self.tmp / "guest"
        self.exe = self.tmp / "probe"
        self.exe.write_text(
            f'#!/bin/sh\necho ran\necho done > {self.guest}/result\nexit 3\n'
        )
        self.exe.chmod(0o755)
        cli = self.tmp / "cli"
        (cli / "bin").mkdir(parents=True)
        (cli / "bin/specdoc.js").touch()
        (cli / "package.json").write_text('{"name":"specdoc-cli"}')
        self.env = dict(
            os.environ,
            SPECDOC_CLI=str(cli / "bin/specdoc.js"),
            PATH=f"{fakes}:{os.environ['PATH']}",
            FAKE_LOG=str(self.log),
            TESTVM_DOMAIN="dom",
            NM_DEVTOOLS=str(ROOT),
        )

    def run_vm_test(self, *args, cwd=None, **env):
        return subprocess.run(
            [self.vm_test, "-o", str(self.out), *args],
            env={**self.env, **env},
            cwd=cwd,
            capture_output=True,
            text=True,
        )

    def meta(self):
        return dict(
            line.split("=", 1) for line in (self.out / "meta").read_text().splitlines()
        )

    def calls(self):
        return self.log.read_text().splitlines()

    def test_runs_and_collects_evidence(self):
        dst = self.guest / "bin" / "probe"
        r = self.run_vm_test(
            "-s", "none",
            "-f", f"{self.exe}:{dst}",
            "-e", str(self.guest / "result"),
            "--", str(dst),
        )
        self.assertEqual(r.returncode, 3)
        self.assertEqual(self.meta()["exit"], "3")
        self.assertEqual(self.meta()["domain"], "dom")
        self.assertEqual(self.meta()["journal_status"], "success")
        self.assertEqual(self.meta()["files_status"], "success")
        self.assertEqual(self.meta()["rollback_status"], "skipped")
        self.assertEqual((self.out / "stdout").read_text(), "ran\n")
        want = hashlib.sha256(self.exe.read_bytes()).hexdigest()
        self.assertIn(f"{want}  {dst}", (self.out / "hashes.sha256").read_text())
        self.assertTrue(os.access(dst, os.X_OK))
        collected = self.out / "files" / str(self.guest / "result").lstrip("/")
        self.assertEqual(collected.read_text(), "done\n")
        self.assertFalse(any(c.startswith("rollback") for c in self.calls()))

    def test_partial_collection_preserves_command_status_and_available_files(self):
        self.guest.mkdir()
        present = self.guest / "result"
        result = self.run_vm_test("-e", str(present), "-e", str(self.guest / "missing"),
                                  "--", str(self.exe), FAKE_JOURNAL_EXIT="1")
        self.assertEqual(result.returncode, 3)
        self.assertEqual(self.meta()["exit"], "3")
        self.assertEqual(self.meta()["journal_status"], "failed")
        self.assertEqual(self.meta()["files_status"], "failed")
        self.assertEqual(self.meta()["rollback_status"], "success")
        self.assertEqual((self.out / "files" / str(present).lstrip("/")).read_text(), "done\n")

    def test_final_rollback_failure_is_separate_from_command_exit(self):
        result = self.run_vm_test("--", "/usr/bin/true",
                                  FAKE_FAIL_ROLLBACK_AFTER=str(self.out / "stdout"))
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.meta()["exit"], "0")
        self.assertEqual(self.meta()["files_status"], "skipped")
        self.assertEqual(self.meta()["rollback_status"], "failed")

    def test_unwritable_metadata_cannot_prevent_rollback(self):
        self.exe.write_text('#!/bin/sh\nmv "$META" "$META.saved" && mkdir "$META" || exit 1\nexit 3\n')
        result = self.run_vm_test("--", str(self.exe), META=str(self.out / "meta"))
        self.assertEqual(result.returncode, 3)
        self.assertTrue((self.out / "meta").is_dir())
        self.assertEqual(self.calls().count("rollback baseline-known-good"), 2)

    def test_hash_mismatch_stops_before_the_command(self):
        dst = self.guest / "probe"
        self.guest.mkdir()
        r = self.run_vm_test("-f", f"{self.exe}:{dst}", "--", str(dst), FAKE_CORRUPT="1")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.meta()["exit"], "setup-failed")
        self.assertEqual(self.meta()["journal_status"], "skipped")
        self.assertEqual(self.meta()["files_status"], "skipped")
        self.assertEqual(self.meta()["rollback_status"], "success")
        self.assertFalse((self.guest / "result").exists())
        rollbacks = [c for c in self.calls() if c.startswith("rollback")]
        self.assertEqual(rollbacks, ["rollback baseline-known-good"] * 2)

    def test_failed_deploy_stops_before_the_command(self):
        self.guest.mkdir()
        r = self.run_vm_test("-s", "none", "-f", f"{self.tmp}/missing:{self.guest}/x",
                             "--", str(self.exe))
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.meta()["exit"], "setup-failed")
        self.assertFalse((self.guest / "result").exists())

    def test_keep_skips_the_final_rollback(self):
        self.guest.mkdir()
        r = self.run_vm_test("-s", "snap", "-k", "--", str(self.exe))
        self.assertEqual(r.returncode, 3)
        rollbacks = [c for c in self.calls() if c.startswith("rollback")]
        self.assertEqual(rollbacks, ["rollback snap"])
        self.assertEqual(self.calls()[0].split()[0], "claim")

    def task_manifest(self):
        value = {"schemaVersion": 1, "kind": "specdoc-task-context",
                 "implementation": {"repository": str(self.tmp), "revision": "a" * 40, "scope": ["."]},
                 "selection": {"dependenciesComplete": True, "requirementsComplete": True},
                 "declaredGaps": [],
                 "sources": [{"id": "requirement", "path": "requirements.md", "repository": str(self.tmp),
                              "role": "governing", "authority": "caller-selected-merged", "namespace": "owner/specs",
                              "dependencies": [], "requirements": [], "revision": "b" * 40, "blob": "d" * 40, "sha256": "c" * 64}],
                 "requiredGaps": []}
        value["id"] = hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()
        path = self.tmp / "task.manifest.json"
        path.write_text(json.dumps(value, indent=2) + "\n")
        return path, value

    def test_manifest_is_retained_and_joined_to_existing_evidence(self):
        manifest, value = self.task_manifest()
        self.guest.mkdir()
        result = self.run_vm_test("-s", "none", "-m", str(manifest), "-r", "backend.acceptance", "--", str(self.exe))
        self.assertEqual(result.returncode, 3)
        self.assertEqual(self.meta()["oracle_id"], "backend.acceptance")
        self.assertEqual(self.meta()["task_manifest_id"], value["id"])
        self.assertEqual(self.meta()["task_manifest_verification"], "specdoc")
        self.assertEqual(self.meta()["task_manifest_validator"], self.env["SPECDOC_CLI"])
        self.assertEqual(self.meta()["task_manifest_sha256"], hashlib.sha256(manifest.read_bytes()).hexdigest())
        self.assertEqual((self.out / "task.manifest.json").read_bytes(), manifest.read_bytes())
        self.assertEqual(self.meta()["exit"], "3")

    def test_manifest_rejection_or_unavailable_validator_stops_before_claim(self):
        manifest, _ = self.task_manifest()
        node = self.tmp / "fakes/node"
        for case, body in (("invalid", "exit 1"), ("mismatch", "echo unexpected"), ("unavailable", "exit 2")):
            with self.subTest(case=case):
                node.write_text("#!/bin/sh\n" + body + "\n")
                self.out = self.tmp / case
                result = self.run_vm_test("-m", str(manifest), "-r", "backend.acceptance", "--", str(self.exe))
                self.assertEqual(result.returncode, 2)
                self.assertFalse(self.log.exists())
                self.assertFalse((self.out / "task.manifest.json").exists())

    def test_manifest_and_oracle_flags_override_optional_environment(self):
        manifest, _ = self.task_manifest()
        self.guest.mkdir()
        result = self.run_vm_test("-s", "none", "-m", str(manifest), "-r", "backend.acceptance", "--", str(self.exe),
                                  VM_TEST_TASK_MANIFEST="/missing", VM_TEST_ORACLE_ID="bad ID")
        self.assertEqual(result.returncode, 3)
        self.assertEqual(self.meta()["oracle_id"], "backend.acceptance")
        self.assertEqual(self.meta()["task_manifest_id"], self.task_manifest()[1]["id"])

    def test_manifest_and_oracle_from_environment(self):
        manifest, value = self.task_manifest()
        self.guest.mkdir()
        result = self.run_vm_test("-s", "none", "--", str(self.exe),
                                  VM_TEST_TASK_MANIFEST=str(manifest), VM_TEST_ORACLE_ID="backend.acceptance")
        self.assertEqual(result.returncode, 3)
        self.assertEqual(self.meta()["task_manifest_id"], value["id"])

    def test_preflight_ignores_modules_in_working_directory(self):
        manifest, _ = self.task_manifest()
        marker = self.tmp / "shadowed"
        (self.tmp / "re.py").write_text(f"open({str(marker)!r}, 'w').close()\n")
        self.guest.mkdir()
        result = self.run_vm_test("-s", "none", "-m", str(manifest), "-r", "backend.acceptance", "--", str(self.exe), cwd=self.tmp)
        self.assertEqual(result.returncode, 3)
        self.assertFalse(marker.exists())

    def test_catalog_restricts_manifest_linkage_to_guest_checks(self):
        manifest, _ = self.task_manifest()
        self.guest.mkdir()
        for oracle in ("core.rust", "unknown.oracle", "engine.acceptance"):
            with self.subTest(oracle=oracle):
                self.out = self.tmp / oracle
                result = self.run_vm_test("-s", "none", "-m", str(manifest), "-r", oracle, "--", str(self.exe))
                if oracle == "engine.acceptance":
                    self.assertEqual(result.returncode, 3, result.stderr)
                    self.assertEqual(self.meta()["oracle_id"], oracle)
                else:
                    self.assertEqual(result.returncode, 2)
                    self.assertFalse(self.log.exists())

    def test_manifest_linkage_validates_the_entire_catalog_before_vm_contact(self):
        manifest, _ = self.task_manifest()
        self.guest.mkdir()
        source = Path(self.env["NM_DEVTOOLS"]) / "tools"
        tools = self.tmp / "tools"
        tools.mkdir()
        for module in source.glob("*.py"):
            (tools / module.name).symlink_to(module)
        for case in ("duplicate", "schema", "wrong_id", "host", "unsupported", "valid"):
            with self.subTest(case=case):
                catalog = json.loads((source / "oracles.json").read_text())
                entry = next(e for e in catalog["oracles"] if e["id"] == "backend.acceptance")
                context = entry["evidence"]["task_context"]
                if case == "duplicate":
                    catalog["oracles"].append(entry)
                elif case == "schema":
                    catalog["schema_version"] = 2
                elif case == "wrong_id":
                    context["oracle_id"] = "engine.acceptance"
                elif case == "host":
                    entry["context"] = "host"
                elif case == "unsupported":
                    context["runner_support"] = "not-integrated"
                (tools / "oracles.json").write_text(json.dumps(catalog))
                self.out = self.tmp / case
                log = self.tmp / f"calls-{case}"
                result = self.run_vm_test("-s", "none", "-m", str(manifest), "-r", entry["id"],
                                          "--", str(self.exe), NM_DEVTOOLS=str(self.tmp), FAKE_LOG=str(log))
                if case == "valid":
                    self.assertEqual(result.returncode, 3, result.stderr)
                    self.assertEqual(self.meta()["oracle_id"], entry["id"])
                else:
                    self.assertEqual(result.returncode, 2)
                    self.assertFalse(log.exists())
                    self.assertFalse((self.out / "task.manifest.json").exists())

    def test_bad_manifest_fails_before_any_vm_contact(self):
        manifest, _ = self.task_manifest()
        manifest.write_text("{}")
        result = self.run_vm_test("-m", str(manifest), "-r", "backend.acceptance", "--", str(self.exe))
        self.assertEqual(result.returncode, 2)
        self.assertFalse(self.log.exists())
        self.assertFalse((self.out / "task.manifest.json").exists())

    def test_missing_tampered_or_unpaired_manifest_never_contacts_vm(self):
        valid, _ = self.task_manifest()
        manifest, value = self.tmp / "tampered.json", json.loads(valid.read_text())
        value["requiredGaps"] = ["tampered"]
        manifest.write_text(json.dumps(value))
        cases = [
            ("-m", str(manifest), "-r", "backend.acceptance"),
            ("-m", str(self.tmp / "missing"), "-r", "backend.acceptance"),
            ("-m", "task.manifest.json", "-r", "backend.acceptance"),
            ("-m", str(manifest)), ("-r", "backend.acceptance"),
            ("-m", str(valid), "-r", "bad ID"),
            ("-m", str(valid), "-r", "no.such.oracle"),
            ("-m", str(valid), "-r", "executor.saved"),
        ]
        for index, flags in enumerate(cases):
            with self.subTest(flags=flags):
                self.out = self.tmp / f"evidence-{index}"
                result = self.run_vm_test(*flags, "--", str(self.exe))
                self.assertEqual(result.returncode, 2)
                self.assertTrue(self.out.is_dir())
                self.assertEqual(list(self.out.iterdir()), [])
                self.assertFalse(self.log.exists())

    def test_existing_retained_manifest_is_never_overwritten(self):
        manifest, _ = self.task_manifest()
        self.out.mkdir()
        retained = self.out / "task.manifest.json"
        retained.write_text("previous evidence")
        result = self.run_vm_test("-m", str(manifest), "-r", "backend.acceptance", "--", str(self.exe))
        self.assertEqual(result.returncode, 2)
        self.assertFalse(self.log.exists())
        self.assertEqual(retained.read_text(), "previous evidence")

    def test_run_without_manifest_cannot_reuse_task_evidence(self):
        manifest, _ = self.task_manifest()
        self.guest.mkdir()
        first = self.run_vm_test("-s", "none", "-m", str(manifest), "-r", "backend.acceptance", "--", str(self.exe))
        self.assertEqual(first.returncode, 3)
        before = {path.name: path.read_bytes() for path in self.out.iterdir() if path.is_file()}
        calls = self.calls()

        second = self.run_vm_test("-s", "none", "--", "true")

        self.assertEqual(second.returncode, 2)
        self.assertEqual(self.calls(), calls)
        self.assertEqual({path.name: path.read_bytes() for path in self.out.iterdir() if path.is_file()}, before)


if __name__ == "__main__":
    unittest.main()
