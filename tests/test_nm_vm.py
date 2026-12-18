"""Exercise the guest deployment script with an isolated fake command path."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "bin/nm-vm"


class NmVmTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.active = self.root / "active"
        self.active.write_text("1")
        self.build = self.root / "build"
        (self.build / "meson-logs").mkdir(parents=True)
        (self.root / "usr/sbin").mkdir(parents=True)
        (self.root / "usr/local/sbin").mkdir(parents=True)
        self.stub("ssh", """
shift
case "$1" in
  findmnt*|"[ -f "*) exit 0 ;;
  bash)
    [[ $4 == /root/nm-build && $6 == /usr/sbin/NetworkManager ]] || exit 2
    PATH="$PWD" exec /bin/bash -s -- "$PWD/build" "$5" "$PWD$6" ;;
  *) exit 2 ;;
esac
""")
        self.stub("ninja", '[[ $FAIL != build ]] && : > built')
        self.stub("meson", """
if [[ $* == 'install --help' ]]; then
    if [[ $FAIL != old ]]; then echo --tags; fi
    exit 0
fi
[[ -f built && $FAIL != install ]] || exit 3
printf '%s\\n' "$@" > installed
dest=$PWD/usr/sbin
if [[ $FAIL == prefix ]]; then dest=$PWD/usr/local/sbin; fi
if [[ -d $PWD/usr/bin ]]; then dest=$PWD/usr/bin; fi
printf '%s\\n' "$dest/NetworkManager" > "$3/meson-logs/install-log.txt"
""")
        self.stub("NetworkManager", "exit 8")
        self.stub("usr/local/sbin/NetworkManager", "exit 0")
        self.stub("usr/sbin/NetworkManager", """
[[ -f installed && $1 == --version && $FAIL != version ]] && : > verified
""")
        self.stub("systemctl", """
case "$1" in
  is-active) [[ $(< active) == 1 ]] ;;
  restart)
    : > restarted
    printf 0 > active
    [[ -f verified && $FAIL != restart ]] || exit 4
    if [[ $FAIL != inactive ]]; then printf 1 > active; fi ;;
  start) printf 1 > active ;;
  *) exit 5 ;;
esac
""")

    def stub(self, name, body):
        script = self.root / name
        script.write_text("#!/bin/bash\n" + body + "\n")
        script.chmod(0o755)

    def invoke(self, action="deploy", fail=""):
        env = dict(os.environ, PATH=f"{self.root}:{os.environ['PATH']}",
                   XDG_RUNTIME_DIR=str(self.root), TESTVM_DOMAIN="nm-rawhide",
                   TESTVM_OWNER="deployment-test", FAIL=fail)
        return subprocess.run([SCRIPT, action], cwd=self.root, env=env,
                              capture_output=True, text=True)

    def test_deploy_uses_runtime_targets(self):
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        args = (self.root / "installed").read_text().splitlines()
        self.assertEqual(args, ["install", "-C", str(self.build), "--no-rebuild",
                                "--tags", "runtime"])
        self.assertTrue((self.root / "restarted").exists())
        self.assertEqual(self.active.read_text(), "1")

    def test_older_meson_requires_explicit_full_install(self):
        self.assertNotEqual(self.invoke(fail="old").returncode, 0)
        self.assertFalse((self.root / "installed").exists())
        result = self.invoke("install", fail="old")
        self.assertEqual(result.returncode, 0, result.stderr)
        args = (self.root / "installed").read_text().splitlines()
        self.assertEqual(args, ["install", "-C", str(self.build), "--no-rebuild"])

    def test_merged_bin_and_sbin_use_the_same_daemon(self):
        (self.root / "usr/sbin").rename(self.root / "usr/bin")
        (self.root / "usr/sbin").symlink_to("bin")
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.root / "verified").exists())

    def test_unrelated_installed_daemon_cannot_trigger_restart(self):
        for action in ("install", "deploy"):
            with self.subTest(action=action):
                self.assertNotEqual(self.invoke(action, fail="prefix").returncode, 0)
                self.assertFalse((self.root / "verified").exists())
                self.assertFalse((self.root / "restarted").exists())
                self.assertEqual(self.active.read_text(), "1")

    def test_build_install_or_binary_failure_leaves_service_alone(self):
        for fail in ("build", "install", "version"):
            with self.subTest(fail=fail):
                self.assertNotEqual(self.invoke(fail=fail).returncode, 0)
                self.assertFalse((self.root / "restarted").exists())
                self.assertEqual(self.active.read_text(), "1")

    def test_restart_failure_recovers_only_a_running_service(self):
        for fail in ("restart", "inactive"):
            for initial in ("0", "1"):
                with self.subTest(fail=fail, initial=initial):
                    self.active.write_text(initial)
                    self.assertNotEqual(self.invoke(fail=fail).returncode, 0)
                    self.assertTrue((self.root / "restarted").exists())
                    self.assertEqual(self.active.read_text(), initial)


if __name__ == "__main__":
    unittest.main()
