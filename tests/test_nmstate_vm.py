"""CLI routing tests; no guest or source checkout required."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "bin/nmstate-vm"


class NmstateVmTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        for name in ("ssh", "cargo", "scp", "rsync"):
            stub = self.path / name
            stub.write_text(
                "#!/usr/bin/env bash\n"
                "printf '%s\\n' \"$0 $*\" >> \"$CALL_LOG\"\n"
                "if [[ ${0##*/} == ssh ]]; then\n"
                "  cat > \"$SSH_INPUT\"\n"
                "  if [[ -n ${SSH_FAIL_ON:-} && $* == *\"$SSH_FAIL_ON\"* ]]; then exit 1; fi\n"
                "fi\n"
            )
            stub.chmod(0o755)
        self.log = self.path / "calls"
        self.script = self.path / "remote"
        self.env = dict(os.environ, PATH=f"{self.path}:{os.environ['PATH']}",
                        CALL_LOG=str(self.log), SSH_INPUT=str(self.script),
                        XDG_RUNTIME_DIR=str(self.path), TESTVM_OWNER="routing-test",
                        NMSTATE_REPO="/nonexistent/nmstate")

    def run_script(self, domain, *args):
        return subprocess.run([str(SCRIPT), *args], env=dict(self.env, TESTVM_DOMAIN=domain),
                              capture_output=True, text=True)

    def test_stream_build_and_deploy_run_in_guest(self):
        for domain, host in (("nm-c9s", "c9-vm"), ("nm-c10s", "c10-vm")):
            for action in ("build", "deploy", "test"):
                with self.subTest(domain=domain, action=action):
                    self.log.unlink(missing_ok=True)
                    self.script.unlink(missing_ok=True)
                    args = ("-k", "foo") if action == "test" else ()
                    result = self.run_script(domain, action, *args)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    calls = self.log.read_text()
                    lease = self.path / "testvm" / f"{domain}.lease"
                    self.assertIn(f"reason=nmstate-vm {action}", lease.read_text().splitlines())
                    self.assertIn(f"ssh {host} mkdir -p /mnt/nmstate", calls)
                    self.assertIn("mount -t virtiofs nmstate /mnt/nmstate", calls)
                    target = f"/mnt/nmstate/rust/vm-target/{domain}"
                    self.assertIn(f"ssh {host} cd /mnt/nmstate && CARGO_TARGET_DIR={target} cargo build", calls)
                    self.assertNotIn("/root/nmstate-target", calls)
                    self.assertNotIn("\ncargo ", calls)
                    self.assertNotIn("\nscp ", calls)
                    if action == "test":
                        self.assertIn("pytest tests/integration -k foo", calls)
                        self.assertIn(f"install -m755 {target}/release/libnmstate.so ", calls)
                    if action in ("deploy", "test"):
                        self.assertIn(f"install -m755 {target}/release/nmstatectl ", calls)

    def test_default_pytest_selection_has_no_empty_path(self):
        (self.path / "rust").mkdir()
        self.env["NMSTATE_REPO"] = str(self.path)
        for domain in ("nm-rawhide", "nm-c9s", "nm-c10s"):
            with self.subTest(domain=domain):
                self.log.unlink(missing_ok=True)
                result = self.run_script(domain, "test")
                self.assertEqual(result.returncode, 0, result.stderr)
                command = shlex.split(self.log.read_text().splitlines()[-1])
                self.assertEqual(command[command.index("pytest") + 1:], ["tests/integration"])

    def test_deps_is_not_a_command(self):
        result = self.run_script("nm-c9s", "deps")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.log.exists())

    def test_missing_guest_source_stops_build(self):
        self.env["SSH_FAIL_ON"] = "findmnt -rn"
        result = self.run_script("nm-c10s", "build")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cannot use /mnt/nmstate", result.stderr)
        self.assertNotIn("cargo build", self.log.read_text())

    def test_rawhide_still_builds_on_host(self):
        result = self.run_script("nm-rawhide", "build")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("cargo build --release --bin nmstatectl", self.log.read_text())
        self.assertNotIn("ssh ", self.log.read_text())

    def test_no_args_prints_usage(self):
        result = self.run_script("nm-rawhide")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Usage:", result.stdout)
        self.assertNotIn("unbound variable", result.stderr)

    def test_state_file_commands_upload_resolved_state(self):
        repo = self.path / "repo"
        (repo / "examples").mkdir(parents=True)
        (repo / "examples" / "bond_up.yml").write_text("interfaces: []\n")
        self.env["NMSTATE_REPO"] = str(repo)
        for cmd in ("apply", "gc", "gr", "policy", "validate"):
            with self.subTest(cmd=cmd):
                self.log.unlink(missing_ok=True)
                result = self.run_script("nm-rawhide", cmd, "bond_up", "--no-verify")
                self.assertEqual(result.returncode, 0, result.stderr)
                calls = self.log.read_text()
                self.assertIn("scp -q", calls)
                self.assertIn(
                    f"ssh nm-vm nmstatectl {cmd} /tmp/nmstate-vm-bond_up.yml --no-verify",
                    calls,
                )

    def test_pass_through_and_alias_commands(self):
        for args, expected in (
            (("show", "eth1"), "ssh nm-vm nmstatectl show eth1"),
            (("commit",), "ssh nm-vm nmstatectl commit"),
            (("statistic",), "ssh nm-vm nmstatectl statistic"),
            (("version",), "ssh nm-vm nmstatectl version"),
            (("s", "-k"), "ssh nm-vm nmstatectl show -k"),
        ):
            with self.subTest(args=args):
                self.log.unlink(missing_ok=True)
                result = self.run_script("nm-rawhide", *args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(expected, self.log.read_text())

    def test_mutating_commands_claim_the_lease(self):
        for cmd in ("apply", "commit", "rollback", "edit", "autoconf",
                    "service", "persist-nic-names"):
            with self.subTest(cmd=cmd):
                self.log.unlink(missing_ok=True)
                result = self.run_script("nm-rawhide", cmd)
                self.assertEqual(result.returncode, 0, result.stderr)
                lease = self.path / "testvm" / "nm-rawhide.lease"
                self.assertIn(f"reason=nmstate-vm {cmd}",
                              lease.read_text().splitlines())

    def test_query_commands_do_not_claim_the_lease(self):
        for cmd in ("show", "statistic", "format", "gc", "gr", "validate",
                    "policy", "version"):
            with self.subTest(cmd=cmd):
                self.log.unlink(missing_ok=True)
                result = self.run_script("nm-rawhide", cmd)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("claim", self.log.read_text())
                self.assertFalse((self.path / "testvm" / "nm-rawhide.lease").exists())

    def test_alias_of_mutating_command_claims_the_lease(self):
        result = self.run_script("nm-rawhide", "a", "nonexistent.yml")
        self.assertEqual(result.returncode, 0, result.stderr)
        lease = self.path / "testvm" / "nm-rawhide.lease"
        self.assertIn("reason=nmstate-vm apply", lease.read_text().splitlines())


if __name__ == "__main__":
    unittest.main()
