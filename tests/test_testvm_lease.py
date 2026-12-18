import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

TESTVM = Path(__file__).parents[1] / "bin" / "testvm"


class LeaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        # A fake virsh so a gated command can prove it never got past the claim.
        fake = Path(self.tmp.name, "virsh")
        fake.write_text("#!/bin/sh\ntouch \"$VIRSH_MARK\"\n")
        fake.chmod(0o755)
        self.mark = Path(self.tmp.name, "virsh-ran")

    def run_as(self, owner, *args, **overrides):
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("TESTVM_", "CLAUDE_"))
        }
        env.update(
            XDG_RUNTIME_DIR=self.tmp.name,
            CLAUDE_PID=str(os.getpid()),
            PATH=f"{self.tmp.name}:{os.environ['PATH']}",
            VIRSH_MARK=str(self.mark),
        )
        if owner is not None:
            env["TESTVM_OWNER"] = owner
        env.update(overrides)
        return subprocess.run(
            [TESTVM, "-d", "nm-rawhide", *args], env=env, capture_output=True, text=True
        )

    def lease(self):
        return dict(
            line.split("=", 1)
            for line in Path(self.tmp.name, "testvm", "nm-rawhide.lease").read_text().splitlines()
        )

    def test_second_session_is_refused(self):
        self.assertEqual(self.run_as("a", "claim", "demo").returncode, 0)
        self.assertEqual(self.run_as("b", "claim").returncode, 1)
        self.assertEqual(self.lease()["owner"], "a")
        self.assertEqual(self.lease()["reason"], "demo")

    def test_owner_reclaims_and_releases(self):
        self.run_as("a", "claim", "first")
        lease = Path(self.tmp.name, "testvm", "nm-rawhide.lease")
        lease.write_text(re.sub(r"since=\d+", "since=1", lease.read_text()))
        self.assertEqual(self.run_as("a", "claim", "second").returncode, 0)
        self.assertEqual(self.lease()["reason"], "second")
        self.assertEqual(self.lease()["since"], "1")
        self.assertEqual(self.run_as("b", "release").returncode, 1)
        self.assertEqual(self.lease()["owner"], "a")
        self.assertEqual(self.run_as("a", "release").returncode, 0)
        self.assertEqual(self.run_as("b", "claim").returncode, 0)

    def shell_env(self):
        return dict(PATH=f"{self.tmp.name}:{os.environ['PATH']}", HOME=self.tmp.name,
                    XDG_RUNTIME_DIR=self.tmp.name, VIRSH_MARK=str(self.mark))

    def test_dead_session_is_taken_over(self):
        subprocess.run(["bash", "-c", '"$1" claim && true', "bash", TESTVM],
                       env=self.shell_env(), check=True)
        self.assertFalse(Path("/proc", self.lease()["pid"]).exists())
        self.assertEqual(self.run_as("b", "claim").returncode, 0)
        self.assertEqual(self.lease()["owner"], "b")

    def test_shell_lease_survives_wrappers_and_blocks_another_shell(self):
        env = self.shell_env()
        for name in ("ssh", "scp"):
            stub = Path(self.tmp.name, name)
            stub.write_text("#!/bin/sh\nexit 0\n")
            stub.chmod(0o755)
        state = Path(self.tmp.name, "state.yml")
        state.touch()
        subprocess.run([TESTVM, "claim"], env=env, check=True)
        original = self.lease()
        self.assertEqual(original["pid"], str(os.getpid()))
        for tool, args in (("nm-vm", ["build"]), ("nmstate-vm", ["apply", state]),
                           ("vm-test", ["-s", "none", "--", "true"])):
            with self.subTest(tool=tool):
                subprocess.run([TESTVM.with_name(tool), *args], env=env, check=True,
                               capture_output=True)
                for key in ("owner", "pid", "start", "since"):
                    self.assertEqual(self.lease()[key], original[key])
        for action in ("claim", "release"):
            result = subprocess.run(["bash", "-c", '"$1" "$2" && true', "bash", TESTVM, action],
                                    env=env, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
        subprocess.run([TESTVM, "release"], env=env, check=True)

    def test_pid_reuse_and_legacy_leases(self):
        self.assertEqual(self.run_as("a", "claim").returncode, 0)
        path = Path(self.tmp.name, "testvm", "nm-rawhide.lease")
        current = path.read_text()
        path.write_text(re.sub(r"start=\d+\n", "", current))
        self.assertNotEqual(self.run_as("b", "claim").returncode, 0)
        path.write_text(re.sub(r"start=\d+", "start=1", current))
        self.assertEqual(self.run_as("b", "claim").returncode, 0)
        self.assertEqual(self.lease()["owner"], "b")

    def test_detached_vm_test_keeps_the_lease_through_rollback(self):
        # Let the launching shell exit while the fake guest is paused.
        root = Path(self.tmp.name)
        env = self.shell_env()
        env["TESTVM_DOMAIN"] = "nm-rawhide"
        ssh = root / "ssh"
        ssh.write_text("""#!/bin/sh
case "$*" in
  *"command -v"*) exit 0 ;;
  *guest-barrier*)
    touch "$HOME/running"
    for n in $(seq 1 250); do
      test ! -f "$HOME/finish" || exit 0
      sleep 0.02
    done
    exit 1 ;;
esac
""")
        ssh.chmod(0o755)
        (root / "virsh").write_text('#!/bin/sh\necho "$*" >> "$VIRSH_MARK"\n')
        shell = '''"$@" &
for n in $(seq 1 250); do
  test ! -f "$HOME/running" || exit 0
  sleep 0.02
done
exit 1'''
        with subprocess.Popen(["bash", "-c", shell, "launcher", TESTVM.with_name("vm-test"),
                               "-o", root / "out", "--", "guest-barrier"],
                              env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as launcher:
            self.assertEqual(launcher.wait(timeout=10), 0)
            other = self.run_as("other", "claim")
            (root / "finish").touch()
            _, errors = launcher.communicate(timeout=10)
        self.assertNotEqual(other.returncode, 0)
        self.assertEqual(self.mark.read_text().count("snapshot-revert"), 2, errors)
        self.assertEqual(self.run_as("other", "claim").returncode, 0)

    def test_vm_test_rejects_unknown_domain_before_allocating_evidence(self):
        root = Path(self.tmp.name)
        env = dict(self.shell_env(), TESTVM_DOMAIN="nm-c10")
        for flags in ([], ["-m", root / "missing", "-r", "backend.acceptance"]):
            with self.subTest(flags=flags):
                result = subprocess.run([TESTVM.with_name("vm-test"), "-o", root / "evidence",
                                         *flags, "--", "true"], env=env, capture_output=True)
                self.assertEqual(result.returncode, 2)
                self.assertFalse((root / "evidence").exists())
                self.assertFalse((root / "testvm").exists())
                self.assertFalse(self.mark.exists())

    def test_invalid_lease_metadata_blocks_mutations(self):
        self.assertEqual(self.run_as("a", "claim").returncode, 0)
        path = Path(self.tmp.name, "testvm", "nm-rawhide.lease")
        damaged = "owner=a\npid=\n"
        path.write_text(damaged)
        for action in ("claim", "release"):
            self.assertNotEqual(self.run_as("b", action).returncode, 0)
            self.assertEqual(path.read_text(), damaged)

    def test_force_overrides(self):
        self.run_as("a", "claim")
        self.assertEqual(self.run_as("b", "claim", TESTVM_FORCE="1").returncode, 0)
        self.assertEqual(self.lease()["owner"], "b")
        self.assertEqual(self.run_as("a", "release", TESTVM_FORCE="1").returncode, 0)
        self.assertEqual(self.run_as("a", "claim").returncode, 0)

    def test_gated_commands_stop_before_virsh(self):
        self.run_as("a", "claim")
        for cmd in ("up", "down", "rollback", "snapshot"):
            self.assertEqual(self.run_as("b", cmd, "x").returncode, 1)
            self.assertFalse(self.mark.exists())
        self.run_as("b", "snapshots")
        self.assertTrue(self.mark.exists())

    def test_owner_defaults_to_session_id(self):
        self.run_as(None, "claim", CLAUDE_CODE_SESSION_ID="sess")
        self.assertEqual(self.lease()["owner"], "sess")

    def test_reason_stays_on_one_line(self):
        self.run_as("a", "claim", "two\nlines")
        self.assertEqual(self.lease()["reason"], "two lines")

    def test_failed_lock_leaves_lease_unchanged(self):
        self.assertEqual(self.run_as("a", "claim", "original").returncode, 0)
        lock = Path(self.tmp.name, "flock")
        lock.write_text("#!/bin/sh\nexit 1\n")
        lock.chmod(0o755)
        for action in ("claim", "release"):
            with self.subTest(action=action):
                self.assertNotEqual(self.run_as("a", action).returncode, 0)
                self.assertEqual(self.lease()["reason"], "original")

    def test_unknown_guest_stops_before_lease_or_ssh(self):
        for name in ("ssh", "scp", "cargo"):
            stub = Path(self.tmp.name, name)
            stub.write_text('#!/bin/sh\ntouch "$CONTACT"\nexit 1\n')
            stub.chmod(0o755)
        env = dict(os.environ, TESTVM_DOMAIN="nm-c10", XDG_RUNTIME_DIR=self.tmp.name,
                   PATH=f"{self.tmp.name}:{os.environ['PATH']}", CONTACT=str(self.mark))
        for tool, action in (("testvm", "host"), ("nm-vm", "build"), ("nmstate-vm", "deploy")):
            with self.subTest(tool=tool):
                result = subprocess.run([TESTVM.with_name(tool), action], env=env, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.mark.exists())
                self.assertFalse(Path(self.tmp.name, "testvm").exists())

    def test_codex_session_owns_the_lease(self):
        # The kernel names a shebang script's process after the file, so this
        # stands in for the codex process two levels above testvm.
        codex = Path(self.tmp.name, "codex")
        pidfile = Path(self.tmp.name, "codex.pid")
        codex.write_text(f'#!/bin/sh\necho $$ > {pidfile}\nsh -c \'"$@"; true\' sh "$@"\ntrue\n')
        codex.chmod(0o755)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("TESTVM_", "CLAUDE_"))}
        env.update(XDG_RUNTIME_DIR=self.tmp.name, CODEX_THREAD_ID="thread")
        subprocess.run([codex, TESTVM, "-d", "nm-rawhide", "claim"], env=env, check=True)
        self.assertEqual(self.lease()["owner"], "thread")
        self.assertEqual(self.lease()["pid"], pidfile.read_text().strip())


class DomstateTest(unittest.TestCase):
    def domains(self, virsh_body):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "virsh").write_text("#!/bin/sh\n" + virsh_body)
            Path(tmp, "virsh").chmod(0o755)
            env = dict(os.environ, XDG_RUNTIME_DIR=tmp, PATH=f"{tmp}:{os.environ['PATH']}")
            r = subprocess.run([TESTVM, "domains"], env=env, capture_output=True, text=True)
        return r.returncode, [line.split()[1] for line in r.stdout.splitlines()]

    def test_missing_domain_is_undefined(self):
        rc, states = self.domains("echo \"error: failed to get domain 'x'\" >&2; exit 1\n")
        self.assertEqual(rc, 0)
        self.assertEqual(set(states), {"undefined"})

    def test_connection_failure_is_an_error(self):
        rc, states = self.domains(
            "echo 'error: failed to connect to the hypervisor' >&2\n"
            "echo \"error: Failed to connect socket to '/var/run/libvirt/libvirt-sock': Permission denied\" >&2\n"
            "exit 1\n"
        )
        self.assertEqual(rc, 1)
        self.assertEqual(set(states), {"error"})


if __name__ == "__main__":
    unittest.main()
