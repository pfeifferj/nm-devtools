import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock
import zlib


ROOT = Path(__file__).resolve().parents[1]


class DoctorTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="workspace doctor ")
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        self.checkout = self.tmp / "chosen ; $(literal)"
        self.checkout.mkdir()
        self.git = shutil.which("git")
        self.run_git(self.checkout, "init", "--initial-branch=main")
        (self.checkout / "requirements.md").write_text("# Pinned requirement\n")
        blob = self.fixture_object("blob", b"# Pinned requirement\n")
        tree = self.fixture_object("tree", b"100644 requirements.md\0" + bytes.fromhex(blob))
        self.revision = self.fixture_object("commit", f"tree {tree}\nauthor Fixture <fixture@example.invalid> 1 +0000\ncommitter Fixture <fixture@example.invalid> 1 +0000\n\nFixture baseline\n".encode())
        (self.checkout / ".git/refs/heads/main").write_text(self.revision + "\n")
        self.run_git(self.checkout, "read-tree", "HEAD")
        self.config = self.tmp / "workspace.json"
        self.data = {"schema_version": 1, "checkouts": {"selected": {"path": str(self.checkout), "required": True}},
                     "merged_specs": {"checkout": "selected", "ref": "refs/heads/main", "paths": ["requirements.md"]}}
        self.main = runpy.run_path(str(ROOT / "bin/nm-tools"))["main"]

    def fixture_object(self, kind, content):
        # Static fixture objects avoid creating commits through user hooks/signers.
        encoded = f"{kind} {len(content)}\0".encode() + content
        oid = hashlib.sha1(encoded).hexdigest()
        path = self.checkout / ".git/objects" / oid[:2] / oid[2:]
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(zlib.compress(encoded))
        return oid

    def run_git(self, root, *args):
        return subprocess.run([self.git, "-C", str(root), *args], check=True, capture_output=True, text=True).stdout

    def invoke(self, data=None, config=None, env=None, *, text=False, verify=False):
        self.config.write_text(json.dumps(self.data if data is None else data))
        output = io.StringIO()
        args = ["doctor", "--config", str(config or self.config)]
        if verify:
            args.append("--verify-manifest")
        with mock.patch.dict(os.environ, {"NM_DEVTOOLS": str(ROOT), **(env or {})}), contextlib.redirect_stdout(output):
            status = self.main(args if text else args + ["--json"])
        return status, output.getvalue() if text else json.loads(output.getvalue())

    def test_text_summary_distinguishes_missing_sources_from_unknown_comparisons(self):
        self.data["merged_specs"]["ref"] = "refs/heads/absent"
        self.data["task_manifest"] = str(self.tmp / "missing.json")
        self.data["specdoc"] = {"checkout": "selected", "require_mcp": False}
        status, text = self.invoke(text=True)
        self.assertEqual(status, 1)
        self.assertIn("commit=unknown sources=0/1", text)
        self.assertIn("task_manifest: missing", text)
        self.assertNotIn("required_gaps=", text)
        self.assertIn("mcp_engine=unknown", text)

    def test_identity_dirty_and_untracked_paths(self):
        (self.checkout / "requirements.md").write_text("edited\n")
        (self.checkout / "untracked\nname").write_text("never indexed\n")
        status, result = self.invoke()
        self.assertEqual(status, 0)
        checkout = result["checkouts"][0]
        self.assertEqual(checkout["head"], self.revision)
        self.assertEqual(checkout["branch"], "main")
        self.assertTrue(checkout["dirty"])
        self.assertEqual(checkout["untracked"], ["untracked\nname"])
        self.assertEqual(checkout["tracked_changes"], [{"status": " M", "path": "requirements.md"}])
        source = result["merged_specs"]["sources"][0]
        self.assertEqual(source["sha256"], hashlib.sha256(b"# Pinned requirement\n").hexdigest())
        self.assertEqual(result["merged_specs"]["revision"], self.revision)
        self.assertEqual(result["status"], "unknown")

    def test_linked_worktree_is_explicit(self):
        worktree = self.tmp / "linked"
        worktree.mkdir()
        administrative = self.checkout / ".git/worktrees/linked"
        administrative.mkdir(parents=True)
        (administrative / "commondir").write_text("../..\n")
        (administrative / "HEAD").write_text(self.revision + "\n")
        (administrative / "gitdir").write_text(str(worktree / ".git") + "\n")
        (worktree / ".git").write_text("gitdir: " + str(administrative) + "\n")
        (worktree / "requirements.md").write_bytes((self.checkout / "requirements.md").read_bytes())
        self.run_git(worktree, "read-tree", "HEAD")
        self.data["checkouts"]["selected"]["path"] = str(worktree)
        self.data.pop("merged_specs")
        status, result = self.invoke()
        self.assertEqual(status, 0)
        self.assertEqual(result["checkouts"][0]["path"], str(worktree))
        self.assertIsNone(result["checkouts"][0]["branch"])
        self.assertEqual(result["checkouts"][0]["head"], self.revision)

    def test_no_implicit_fallback_for_missing_or_nested_checkout(self):
        self.data["checkouts"]["selected"]["path"] = str(self.tmp / "absent")
        status, result = self.invoke()
        self.assertEqual(status, 1)
        self.assertIsNone(result["checkouts"][0]["head"])
        (self.checkout / "nested").mkdir()
        self.data["checkouts"]["selected"]["path"] = str(self.checkout / "nested")
        status, result = self.invoke()
        self.assertEqual(status, 1)
        self.assertEqual(result["checkouts"][0]["status"], "missing")

    def test_alternate_checker_paths_do_not_relax_other_prerequisites(self):
        names = ["spec-refs.py", "check-spec-ref.sh"]
        cap = {"id": "checker", "required": True, "checkout": "selected",
               "files": ["requirements.md"], "any_files": names}
        self.data["capabilities"] = [cap]
        self.assertEqual(self.invoke()[0], 1)
        for name in names:
            with self.subTest(name=name):
                path = self.checkout / name
                path.touch()
                status, result = self.invoke()
                self.assertEqual(status, 0)
                checks = result["capabilities"][0]["checks"]
                self.assertEqual([c["name"] for c in checks if c.get("alternative") and c["status"] == "found"], [name])
                path.unlink()
        (self.checkout / names[0]).touch()
        cap["files"] = ["missing"]
        self.assertEqual(self.invoke()[0], 1)
        for invalid in ([], ["../outside"], ["/absolute"], "not-a-list"):
            cap["any_files"] = invalid
            self.assertEqual(self.invoke()[0], 2)

    def test_required_and_optional_capabilities(self):
        self.data["capabilities"] = [
            {"id": "available", "required": True, "checkout": "selected", "files": ["requirements.md"]},
            {"id": "optional", "required": False, "checkout": "selected", "files": ["missing"]}]
        status, result = self.invoke()
        self.assertEqual(status, 0)
        self.assertEqual([c["status"] for c in result["capabilities"]], ["unknown", "missing"])
        self.data["capabilities"][1]["required"] = True
        status, result = self.invoke()
        self.assertEqual(status, 1)
        self.assertIn("capability:optional", result["missing_required"])

    def test_invalid_sources_cannot_be_reported_as_pinned(self):
        self.data["merged_specs"]["expected_commit"] = "0" * 40
        status, result = self.invoke()
        self.assertEqual(status, 1)
        self.assertFalse(result["merged_specs"]["expected_commit_matches"])
        self.data["merged_specs"].pop("expected_commit")
        self.data["merged_specs"]["paths"] = ["missing.md"]
        status, result = self.invoke()
        self.assertEqual(status, 1)
        self.assertIsNone(result["merged_specs"]["sources"][0]["sha256"])

    def test_replacement_objects_cannot_change_pinned_requirements(self):
        blob = self.fixture_object("blob", b"replacement requirement\n")
        tree = self.fixture_object("tree", b"100644 requirements.md\0" + bytes.fromhex(blob))
        replacement = self.fixture_object("commit", f"tree {tree}\nauthor Fixture <fixture@example.invalid> 1 +0000\ncommitter Fixture <fixture@example.invalid> 1 +0000\n\nReplacement\n".encode())
        refs = self.checkout / ".git/refs/replace"
        refs.mkdir()
        (refs / self.revision).write_text(replacement + "\n")
        self.data["merged_specs"]["expected_commit"] = self.revision

        status, result = self.invoke(env={"GIT_NO_REPLACE_OBJECTS": "0"})

        self.assertEqual(status, 0)
        self.assertTrue(result["merged_specs"]["expected_commit_matches"])
        self.assertEqual(result["merged_specs"]["sources"][0]["sha256"],
                         hashlib.sha256(b"# Pinned requirement\n").hexdigest())

    def test_special_and_oversized_capability_files_are_unavailable(self):
        pipe = self.checkout / "pipe"
        os.mkfifo(pipe)
        (self.checkout / "pipe-link").symlink_to(pipe)
        (self.checkout / "device-link").symlink_to("/dev/zero")
        large = self.checkout / "large"
        with large.open("wb") as stream:
            stream.truncate(32 * 1024 * 1024)
        self.data["capabilities"] = [{"id": "invalid-files", "required": True,
                                     "checkout": "selected", "files": ["pipe", "pipe-link", "device-link", "large"]}]

        status, result = self.invoke()

        self.assertEqual(status, 1)
        self.assertIn("capability:invalid-files", result["missing_required"])
        self.assertTrue(all(item["status"] == "missing" for item in result["capabilities"][0]["checks"]))

    def test_ambient_git_selection_cannot_override_explicit_checkout(self):
        status, result = self.invoke(env={"GIT_DIR": str(self.tmp / "missing"), "GIT_WORK_TREE": str(self.tmp), "GIT_INDEX_FILE": str(self.tmp / "not-an-index")})
        self.assertEqual(status, 0)
        self.assertEqual(result["checkouts"][0]["path"], str(self.checkout))
        self.assertEqual(result["checkouts"][0]["head"], self.revision)

    def assert_status_command_is_neutralised(self, marker):
        self.run_git(self.checkout, "status", "--porcelain")
        self.assertTrue(marker.exists(), "fixture must run under plain git status")
        marker.unlink()
        before = (self.checkout / ".git/index").read_bytes()
        os.utime(self.checkout / "requirements.md", (1, 1))
        status, result = self.invoke()
        self.assertEqual(status, 0)
        self.assertEqual(result["checkouts"][0]["status"], "found")
        self.assertFalse(marker.exists())
        self.assertEqual(before, (self.checkout / ".git/index").read_bytes())

    def test_doctor_never_runs_fsmonitor(self):
        marker = self.tmp / "executed"
        monitor = self.tmp / "monitor"
        monitor.write_text(f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\n")
        monitor.chmod(0o755)
        # Git runs the hook through the shell, and the fixture path has spaces.
        self.run_git(self.checkout, "config", "core.fsmonitor", shlex.quote(str(monitor)))
        self.assert_status_command_is_neutralised(marker)

    def test_doctor_never_runs_filter_drivers(self):
        marker = self.tmp / "filtered"
        (self.checkout / ".git/info").mkdir(exist_ok=True)
        (self.checkout / ".git/info/attributes").write_text("*.md filter=odd.name\n")
        self.run_git(self.checkout, "config", "filter.odd.name.clean", f"touch {shlex.quote(str(marker))}; cat")
        self.run_git(self.checkout, "config", "filter.odd.name.required", "true")
        os.utime(self.checkout / "requirements.md", (2, 2))
        self.assert_status_command_is_neutralised(marker)

    def test_capability_commands_are_located_not_run(self):
        marker = self.tmp / "executed"
        probe = self.tmp / "probe"
        probe.write_text(f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\n")
        probe.chmod(0o755)
        self.data["capabilities"] = [{"id": "probe", "required": True, "checkout": "selected", "commands": ["probe"]}]
        status, result = self.invoke(env={"PATH": str(self.tmp) + os.pathsep + os.environ["PATH"]})
        self.assertEqual(status, 0)
        self.assertEqual(result["capabilities"][0]["checks"][0]["path"], str(probe))
        self.assertFalse(marker.exists())

    def test_git_without_lazy_fetch_control_is_unsupported(self):
        fakebin = self.tmp / "old git"
        fakebin.mkdir()
        (fakebin / "git").write_text("#!/bin/sh\necho 'git version 2.44.0'\n")
        (fakebin / "git").chmod(0o755)
        status, result = self.invoke(env={"PATH": str(fakebin) + os.pathsep + os.environ["PATH"]})
        self.assertEqual(status, 1)
        self.assertEqual((result["git"]["status"], result["git"]["version"]), ("unsupported", "2.44"))
        self.assertEqual(result["checkouts"][0]["status"], "missing")
        self.assertIsNone(result["checkouts"][0]["head"])
        self.write_manifest(self.manifest_fixture())
        status, result = self.invoke(env={"PATH": str(fakebin) + os.pathsep + os.environ["PATH"]}, verify=True)
        self.assertEqual(status, 1)
        self.assertEqual(result["task_manifest"]["status"], "unavailable")
        self.assertFalse(result["task_manifest"]["content_verified"])

    def test_missing_partial_clone_object_does_not_trigger_fetch(self):
        blob = self.run_git(self.checkout, "rev-parse", "HEAD:requirements.md").strip()
        (self.checkout / ".git/objects" / blob[:2] / blob[2:]).unlink()
        marker = self.tmp / "fetched"
        upload_pack = self.tmp / "upload-pack"
        upload_pack.write_text(f"#!/bin/sh\n: > {shlex.quote(str(marker))}\nexit 1\n")
        upload_pack.chmod(0o755)
        self.run_git(self.checkout, "config", "remote.origin.url", str(self.checkout))
        self.run_git(self.checkout, "config", "remote.origin.uploadpack", shlex.quote(str(upload_pack)))
        self.run_git(self.checkout, "config", "remote.origin.promisor", "true")
        self.run_git(self.checkout, "config", "remote.origin.partialclonefilter", "blob:none")

        status, result = self.invoke()

        self.assertFalse(marker.exists())
        self.assertEqual(status, 1)
        self.assertEqual(result["merged_specs"]["sources"][0]["status"], "missing")

    def specdoc_fixture(self):
        cli = self.checkout / "cli"
        mcp = self.checkout / "mcp"
        (cli / "lib/context").mkdir(parents=True)
        (cli / "bin").mkdir()
        mcp.mkdir()
        (cli / "lib/context/runtime.js").write_text("throw Error('never load')\n")
        (cli / "bin/specdoc.js").write_text("never execute\n")
        (mcp / "server.js").write_text("never execute\n")
        (cli / "package.json").write_text(json.dumps({"name": "specdoc-cli", "version": "1", "optionalDependencies": {"tree-sitter": "^1"}}))
        (mcp / "node_modules").mkdir()
        (mcp / "node_modules/specdoc-cli").symlink_to(cli, target_is_directory=True)
        for name in ("tree-sitter", "tree-sitter-rust"):
            installed = cli / "node_modules" / name
            installed.mkdir(parents=True)
            (installed / "package.json").write_text(json.dumps({"version": "1", "scripts": {"install": "never run"}}))
        self.data["specdoc"] = {"checkout": "selected", "require_mcp": True}
        return cli, mcp / "node_modules/specdoc-cli"

    def test_static_engine_comparison_without_loading_packages(self):
        _, installed = self.specdoc_fixture()
        status, result = self.invoke()
        self.assertEqual(status, 0)
        self.assertTrue(result["specdoc"]["same_engine_bytes"])
        self.assertEqual(result["specdoc"]["parsers"][0]["runtime_support"], "unknown")
        status, text = self.invoke(text=True)
        self.assertEqual(status, 0)
        self.assertIn(f"ref=refs/heads/main commit={self.revision} sources=1/1", text)
        self.assertIn("mcp_engine=match", text)
        self.assertNotIn("requirements.md", text)
        installed.unlink()
        (installed / "lib/context").mkdir(parents=True)
        (installed / "package.json").write_text('{}')
        (installed / "lib/context/runtime.js").write_text("different engine\n")
        status, result = self.invoke()
        self.assertEqual(status, 1)
        self.assertIn("specdoc:shared-engine", result["missing_required"])
        self.assertIn("mcp_engine=drift", self.invoke(text=True)[1])

    def test_matching_runtime_can_hide_changed_missing_and_extra_engine_files(self):
        cli, installed = self.specdoc_fixture()
        installed.unlink()
        (cli / "lib/context/queries").mkdir()
        (cli / "lib/context/queries/rust.scm").write_text("new query")
        shutil.copytree(cli, installed)
        (installed / "lib/context/queries/rust.scm").write_text("old query")
        (installed / "lib/context/legacy.js").write_text("extra")
        (cli / "lib/context/trace.js").write_text("missing")
        status, result = self.invoke()
        self.assertEqual(status, 1)
        report = result["specdoc"]
        self.assertEqual(report["cli"]["engine"]["sha256"], report["mcp"]["engine"]["sha256"])
        self.assertFalse(report["same_engine_bytes"])
        self.assertEqual(report["engine_differences"], [
            "lib/context/legacy.js", "lib/context/queries/rust.scm", "lib/context/trace.js"])
        self.assertIn("specdoc:shared-engine", result["missing_required"])
        self.data["specdoc"]["require_mcp"] = False
        self.assertEqual(self.invoke()[0], 0)

    def test_unknown_engine_cannot_satisfy_required_mcp(self):
        cli, installed = self.specdoc_fixture()
        installed.unlink()
        shutil.copytree(cli, installed)
        for kind in ("link", "special", "oversized"):
            with self.subTest(kind=kind):
                path = installed / "lib/context/extra"
                if kind == "link":
                    path.symlink_to(self.tmp, target_is_directory=True)
                elif kind == "special":
                    os.mkfifo(path)
                else:
                    with path.open("wb") as stream:
                        stream.truncate(32 * 1024 * 1024)
                status, result = self.invoke()
                path.unlink()
                self.assertEqual(status, 1)
                self.assertIsNone(result["specdoc"]["same_engine_bytes"])
                self.assertIsNone(result["specdoc"]["engine_differences"])
                self.assertIn("specdoc:shared-engine", result["missing_required"])

    def test_path_cli_is_optional_and_never_executed(self):
        cli, _ = self.specdoc_fixture()
        marker = self.tmp / "executed"
        binary = cli / "bin/specdoc.js"
        binary.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
        binary.chmod(0o755)
        package = self.tmp / "installed"
        shutil.copytree(cli, package)
        launcher = self.tmp / "specdoc"
        launcher.symlink_to(package / "bin/specdoc.js")
        env = {"PATH": str(self.tmp) + os.pathsep + os.environ["PATH"]}
        status, result = self.invoke(env=env)
        self.assertEqual(status, 0)
        report = result["specdoc"]["path_cli"]
        self.assertTrue(report["same_cli_bytes"])
        self.assertEqual(report["resolved"], str(launcher.resolve()))
        (package / "lib/registry.js").write_text("different commands")
        (package / "bin/specdoc.js").write_text(binary.read_text() + "# installed\n")
        status, result = self.invoke(env=env)
        self.assertEqual(status, 0)
        self.assertFalse(result["specdoc"]["path_cli"]["same_cli_bytes"])
        self.assertEqual(result["specdoc"]["path_cli"]["differences"], ["bin/specdoc.js", "lib/registry.js"])
        self.assertIn("path_cli=drift", self.invoke(env=env, text=True)[1])
        launcher.unlink()
        shutil.copy(binary, launcher)
        status, result = self.invoke(env=env)
        self.assertEqual(status, 0)
        self.assertEqual(result["specdoc"]["path_cli"]["status"], "unknown")
        self.assertIsNone(result["specdoc"]["path_cli"]["same_cli_bytes"])
        self.assertFalse(marker.exists())

    def test_missing_path_cli_does_not_block_selected_cli(self):
        self.specdoc_fixture()
        for command in ("git", "node"):
            (self.tmp / command).symlink_to(shutil.which(command) or self.git)
        status, result = self.invoke(env={"PATH": str(self.tmp)})
        self.assertEqual(status, 0)
        self.assertEqual(result["specdoc"]["path_cli"]["status"], "missing")
        self.assertIsNone(result["specdoc"]["path_cli"]["same_cli_bytes"])

    def test_optional_parsers_for_non_indexing_tasks(self):
        cli, _ = self.specdoc_fixture()
        self.data["specdoc"]["require_mcp"] = False
        shutil.rmtree(cli / "node_modules")
        status, result = self.invoke()
        self.assertEqual(status, 1)
        self.assertIn("specdoc:tree-sitter", result["missing_required"])
        self.data["specdoc"]["require_parsers"] = False
        status, result = self.invoke()
        self.assertEqual(status, 0)
        self.assertEqual([item["status"] for item in result["specdoc"]["parsers"]], ["missing", "missing"])
        self.data["specdoc"]["require_parsers"] = 0
        self.assertEqual(self.invoke()[0], 2)

    def test_mcp_parser_resolution_uses_the_real_package_location(self):
        cli, installed = self.specdoc_fixture()
        self.data["specdoc"]["require_parsers"] = False
        # A symlink to the CLI resolves dependencies at the CLI, even when
        # the adapter has its own copies next to the link.
        for name in ("tree-sitter", "tree-sitter-rust"):
            adapter_parser = installed.parent / name
            adapter_parser.mkdir()
            (adapter_parser / "package.json").write_text('{"version":"2"}')
        shutil.rmtree(cli / "node_modules/tree-sitter-rust")
        status, result = self.invoke()
        self.assertEqual(status, 1)
        self.assertEqual(result["missing_required"], ["specdoc:mcp:tree-sitter-rust"])
        parsers = result["specdoc"]["mcp"]["parsers"]
        self.assertEqual([item["version"] for item in parsers], ["1", None])
        # An installed copy resolves its nested dependency first, then hoisted ones.
        installed.unlink()
        shutil.copytree(cli, installed)
        status, result = self.invoke()
        self.assertEqual(status, 0)
        parsers = result["specdoc"]["mcp"]["parsers"]
        self.assertEqual([item["version"] for item in parsers], ["1", "2"])
        self.assertTrue(all(item["runtime_support"] == "unknown" for item in parsers))
        shutil.rmtree(installed / "node_modules/tree-sitter")
        shutil.rmtree(installed.parent / "tree-sitter")
        status, result = self.invoke()
        self.assertEqual(status, 1)
        self.assertEqual(result["missing_required"], ["specdoc:mcp:tree-sitter"])
        self.data["specdoc"]["require_mcp"] = False
        self.assertEqual(self.invoke()[0], 0)

    def test_malformed_parser_metadata_only_blocks_required_consumers(self):
        cli, _ = self.specdoc_fixture()
        (cli / "node_modules/tree-sitter/package.json").write_text("{")
        self.data["specdoc"].update(require_parsers=False, require_mcp=False)
        status, result = self.invoke()
        self.assertEqual(status, 0)
        for consumer in (result["specdoc"], result["specdoc"]["mcp"]):
            self.assertEqual(consumer["parsers"][0]["status"], "missing")
            self.assertIn("error", consumer["parsers"][0])
        self.data["specdoc"]["require_parsers"] = True
        status, result = self.invoke()
        self.assertEqual(status, 1)
        self.assertEqual(result["missing_required"], ["specdoc:tree-sitter"])

    def write_manifest(self, value):
        value = {k: v for k, v in value.items() if k != "id"}
        value["id"] = hashlib.sha256(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        manifest = self.tmp / "task.manifest.json"
        manifest.write_text(json.dumps(value, ensure_ascii=False))
        self.data["task_manifest"] = str(manifest)
        return value

    def manifest_fixture(self):
        body = (self.checkout / "requirements.md").read_bytes()
        return {
            "schemaVersion": 1, "kind": "specdoc-task-context", "task": "é",
            "implementation": {"repository": str(self.checkout), "revision": self.revision, "scope": ["."]},
            "selection": {"dependenciesComplete": True, "requirementsComplete": True},
            "declaredGaps": [], "requiredGaps": [],
            "sources": [{"id": "feature", "namespace": "owner/specs", "role": "governing",
                         "authority": "caller-selected-merged", "dependencies": [], "requirements": [],
                         "path": "requirements.md", "repository": str(self.checkout), "revision": self.revision,
                         "blob": self.fixture_object("blob", body), "sha256": hashlib.sha256(body).hexdigest()}],
        }

    def test_manifest_identity_is_separate_from_specdoc_verification(self):
        status, _ = self.invoke(verify=True)
        self.assertEqual(status, 2)
        value = self.write_manifest(self.manifest_fixture())
        env = {"SPECDOC_CLI": str(self.tmp / "missing")}
        status, result = self.invoke(env=env)
        self.assertEqual(status, 0)
        self.assertTrue(result["task_manifest"]["identity_matches"])
        self.assertFalse(result["task_manifest"]["content_verified"])
        self.assertEqual(result["task_manifest"]["verification"], "identity-only")
        status, text = self.invoke(text=True)
        self.assertEqual(status, 0)
        self.assertIn(f"id={value['id']} sources=1 required_gaps=0", text)
        status, result = self.invoke(env=env, verify=True)
        self.assertEqual((status, result["task_manifest"]["status"]), (1, "unavailable"))
        for bad in (json.dumps(dict(value, requiredGaps=["changed"])), '{"id": "a", "id": "b"}'):
            Path(self.data["task_manifest"]).write_text(bad)
            status, result = self.invoke()
            self.assertEqual((status, result["task_manifest"]["status"]), (1, "invalid"))
            self.assertFalse(result["task_manifest"]["identity_matches"])

    @unittest.skipUnless(os.environ.get("SPECDOC_CLI"), "select a trusted SpecDoc installation")
    def test_specdoc_loader_checks_local_objects_scope_and_gap_consistency(self):
        value = self.manifest_fixture()
        source = value["sources"][0]
        gap = {"code": "NO_GOVERNING_SOURCE", "message": "Manifest has no governing requirements source"}
        for sample in (value, dict(value, sources=[], requiredGaps=[gap])):
            self.write_manifest(sample)
            status, result = self.invoke(verify=True)
            self.assertEqual(status, 0, result.get("task_manifest"))
            self.assertTrue(result["task_manifest"]["content_verified"])
            self.assertEqual(result["task_manifest"]["required_gaps"], sample["requiredGaps"])
        for name, override in (
            ("scope", {"implementation": dict(value["implementation"], scope=[])}),
            ("authority", {"sources": [{k: v for k, v in source.items() if k != "authority"}]}),
            ("duplicate", {"sources": [source, source]}),
            ("missing-gap", {"declaredGaps": ["unresolved"]}),
            ("changed-blob", {"sources": [dict(source, sha256="a" * 64)]}),
        ):
            with self.subTest(name=name):
                self.write_manifest({**value, **override})
                status, result = self.invoke(verify=True)
                self.assertEqual((status, result["task_manifest"]["status"]), (1, "invalid"))
                self.assertTrue(result["task_manifest"]["identity_matches"])
                self.assertFalse(result["task_manifest"]["content_verified"])

    def test_relative_paths_and_unknown_config_fields_fail(self):
        for data in ({**self.data, "commands": ["never execute"]},
                     {**self.data, "checkouts": {"selected": {"path": "../guess", "required": True}}}):
            status, result = self.invoke(data)
            self.assertEqual(status, 2)
            self.assertIn("error", result)
        status, _ = self.invoke(config=Path("relative.json"))
        self.assertEqual(status, 2)


if __name__ == "__main__":
    unittest.main()
