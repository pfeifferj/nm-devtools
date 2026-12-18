"""Inspect an explicit workspace. Run SpecDoc only for requested manifest verification."""

import functools
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile


OBJECT_ID = r"(?:[0-9a-f]{40}|[0-9a-f]{64})"
ORACLE_ID = r"[a-z][a-z0-9_.-]*"
# --no-lazy-fetch first appeared in Git 2.45.
MINIMUM_GIT = (2, 45)
MAX_FILE_BYTES = 16 * 1024 * 1024


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def absolute(value, label):
    require(isinstance(value, str) and Path(value).is_absolute(), f"{label} must be an absolute path")
    return Path(value).resolve()


def relative(value):
    return isinstance(value, str) and value and not Path(value).is_absolute() and ".." not in Path(value).parts and "\x00" not in value


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"duplicate JSON field: {key}")
        result[key] = value
    return result


def read_file(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(descriptor, "rb") as stream:
        metadata = os.fstat(stream.fileno())
        require(stat.S_ISREG(metadata.st_mode), f"not a regular file: {path}")
        require(metadata.st_size <= MAX_FILE_BYTES, f"file exceeds {MAX_FILE_BYTES} bytes: {path}")
        content = stream.read(MAX_FILE_BYTES + 1)
        require(len(content) <= MAX_FILE_BYTES, f"file exceeds {MAX_FILE_BYTES} bytes: {path}")
        return content


def read_json(path):
    return json.loads(read_file(path).decode("utf-8"), object_pairs_hook=unique_fields)


def task_manifest(content):
    """Inspect the identity envelope without loading project code or following source paths."""
    require(len(content) <= 1024 * 1024, "SpecDoc manifests must be at most 1 MiB")
    manifest = json.loads(content.decode("utf-8"), object_pairs_hook=unique_fields)
    require(isinstance(manifest, dict) and type(manifest.get("schemaVersion")) is int and manifest["schemaVersion"] == 1
            and manifest.get("kind") == "specdoc-task-context", "unsupported task manifest")
    require(isinstance(manifest.get("id"), str) and re.fullmatch(r"[0-9a-f]{64}", manifest["id"]), "manifest needs a SHA256 identity")
    encoded = json.dumps({k: v for k, v in manifest.items() if k != "id"}, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    require(digest(encoded.encode("utf-8")) == manifest["id"], "manifest identity does not match its contents")
    return manifest


# Load the public package export from the selected CLI, never from a directory named in a manifest.
VERIFY_MANIFEST = """
try {
  if (Number(process.versions.node.split('.')[0]) < 22) throw new Error('SpecDoc requires Node 22 or later')
  const load = require('node:module').createRequire(process.argv[1])
  const { loadManifest } = load('specdoc-cli/context/manifest')
  process.stdout.write(loadManifest(process.argv[2]).id)
} catch (error) {
  console.error(error.message)
  process.exitCode = error.code === 'INVALID_MANIFEST' ? 1 : 2
}
"""


def verify_manifest(content, identity):
    """Use SpecDoc to verify exactly the bytes that will be retained as evidence."""
    search = os.pathsep.join(p for p in os.get_exec_path() if Path(p).is_absolute())
    node = shutil.which("node", path=search)
    git = shutil.which("git", path=search)
    if not git or (git_version(git) or ()) < MINIMUM_GIT:
        raise OSError("manifest verification needs Git 2.45 or later for local-only reads")
    cli = os.environ.get("SPECDOC_CLI") or shutil.which("specdoc", path=search)
    if not node or not cli or not Path(cli).is_absolute():
        raise OSError("manifest verification needs Node and specdoc on PATH or an absolute SPECDOC_CLI")
    entry = Path(cli).resolve(strict=True)
    if entry.parts[-2:] != ("bin", "specdoc.js") or not entry.is_file() or len(str(entry).splitlines()) != 1:
        raise OSError("set SPECDOC_CLI to the absolute path of the trusted CLI's bin/specdoc.js")
    package = read_json(entry.parent.parent / "package.json")
    if not isinstance(package, dict) or package.get("name") != "specdoc-cli":
        raise OSError("SPECDOC_CLI must identify the specdoc-cli package")
    with tempfile.TemporaryDirectory(prefix="nm-manifest-") as directory:
        snapshot = Path(directory).resolve() / "task.json"
        snapshot.write_bytes(content)
        try:
            result = subprocess.run([node, "-e", VERIFY_MANIFEST, str(entry), str(snapshot)],
                                    env={"PATH": search}, cwd=directory, capture_output=True, timeout=90)
        except subprocess.TimeoutExpired as error:
            raise OSError("SpecDoc manifest verification timed out") from error
    if result.returncode:
        message = result.stderr.decode("utf-8", errors="replace").strip()[:1024]
        error_type = ValueError if result.returncode == 1 else OSError
        raise error_type(f"SpecDoc manifest verification failed: {message}")
    require(result.stdout == identity.encode("ascii"), "SpecDoc did not confirm this manifest ID")
    return str(entry)


def load_config(path):
    data = read_json(path)
    require(isinstance(data, dict) and {"schema_version", "checkouts"} <= data.keys() <= {
        "schema_version", "checkouts", "capabilities", "merged_specs", "specdoc", "task_manifest",
    }, "invalid doctor config fields")
    require(type(data["schema_version"]) is int and data["schema_version"] == 1, "unsupported doctor config schema")
    checkouts = data["checkouts"]
    require(isinstance(checkouts, dict) and checkouts, "configure at least one explicit checkout")
    for name, value in checkouts.items():
        require(isinstance(name, str) and re.fullmatch(r"[a-z][a-z0-9_-]*", name), "invalid checkout name")
        require(isinstance(value, dict) and set(value) == {"path", "required"} and type(value["required"]) is bool, f"invalid checkout: {name}")
        absolute(value["path"], f"checkout {name}")
    capabilities = data.get("capabilities", [])
    require(isinstance(capabilities, list), "capabilities must be a list")
    ids = set()
    for value in capabilities:
        require(isinstance(value, dict) and {"id", "required", "checkout"} <= value.keys() <= {
            "id", "required", "checkout", "files", "any_files", "commands", "guidance",
        }, "invalid capability fields")
        require(isinstance(value["id"], str) and value["id"] and value["id"] not in ids, "invalid or duplicate capability ID")
        ids.add(value["id"])
        require(type(value["required"]) is bool and isinstance(value["checkout"], str) and value["checkout"] in checkouts, "invalid capability checkout/required")
        require(value.get("files") or value.get("any_files") or value.get("commands"), "capability needs files or commands")
        for field in ("files", "any_files", "commands"):
            items = value.get(field, [])
            require(isinstance(items, list) and all(isinstance(v, str) and v for v in items), f"invalid capability {field}")
        require(value.get("any_files") != [], "any_files needs at least one alternative")
        require(all(relative(v) for key in ("files", "any_files") for v in value.get(key, [])), "capability files must be checkout-relative")
        require(all(re.fullmatch(r"[A-Za-z0-9_.+-]+", v) for v in value.get("commands", [])), "commands must be executable names, never shell commands")
        require("guidance" not in value or isinstance(value["guidance"], str), "invalid guidance")
    merged = data.get("merged_specs")
    if merged is not None:
        require(isinstance(merged, dict) and {"checkout", "ref", "paths"} <= merged.keys() <= {"checkout", "ref", "paths", "expected_commit"}, "invalid merged_specs fields")
        require(isinstance(merged["checkout"], str) and merged["checkout"] in checkouts and isinstance(merged["ref"], str) and merged["ref"] and "\x00" not in merged["ref"], "invalid merged spec checkout/ref")
        require(isinstance(merged["paths"], list) and merged["paths"] and all(relative(v) for v in merged["paths"]), "merged spec paths must be checkout-relative")
        require("expected_commit" not in merged or isinstance(merged["expected_commit"], str) and re.fullmatch(OBJECT_ID, merged["expected_commit"]), "expected_commit must be a full Git object ID")
    specdoc = data.get("specdoc")
    if specdoc is not None:
        require(isinstance(specdoc, dict) and {"checkout", "require_mcp"} <= specdoc.keys() <= {"checkout", "require_mcp", "require_parsers"}
                and isinstance(specdoc["checkout"], str) and specdoc["checkout"] in checkouts
                and type(specdoc["require_mcp"]) is bool and type(specdoc.get("require_parsers", True)) is bool, "invalid specdoc fields")
    if "task_manifest" in data:
        absolute(data["task_manifest"], "task_manifest")
    return data


def git_version(git):
    try:
        output = subprocess.run([git, "--version"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, timeout=10, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.match(r"git version (\d+)\.(\d+)", output)
    return (int(match[1]), int(match[2])) if match else None


def git_run(git, root, arguments, config=()):
    # GIT_CONFIG_* keys, unlike -c, accept any filter driver name.
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
           "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_COUNT": str(len(config))}
    for index, (key, value) in enumerate(config):
        env[f"GIT_CONFIG_KEY_{index}"] = key
        env[f"GIT_CONFIG_VALUE_{index}"] = value
    try:
        result = subprocess.run([git, "--no-pager", "--no-optional-locks", "--no-lazy-fetch", "--no-replace-objects", "-C", str(root), *arguments],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, timeout=10, check=False)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


@functools.lru_cache(maxsize=None)
def command_overrides(git, root):
    """Blank the repository settings that make status run project commands."""
    keys = git_run(git, root, ("config", "-z", "--name-only", "--get-regexp", r"^filter\.")) or b""
    drivers = {os.fsdecode(key)[len("filter."):].rpartition(".")[0] for key in keys.split(b"\0") if key}
    config = [("core.fsmonitor", "false"), ("core.untrackedCache", "false")]
    for name in sorted(drivers):
        config.extend((f"filter.{name}.{key}", "") for key in ("clean", "smudge", "process"))
        config.append((f"filter.{name}.required", "false"))
    return tuple(config)


def git_read(git, root, *arguments):
    if not git:
        return None
    return git_run(git, root, arguments, command_overrides(git, root))


def file_identity(path):
    try:
        content = read_file(path)
        return {"path": str(path.resolve()), "sha256": digest(content), "status": "found"}
    except (OSError, ValueError) as error:
        return {"path": str(path), "status": "missing", "error": str(error)}


def checkout_report(name, value, git):
    root = absolute(value["path"], name)
    record = {"id": name, "path": str(root), "required": value["required"], "status": "missing", "head": None, "branch": None,
              "dirty": None, "tracked_changes": [], "untracked": []}
    if not git:
        record["guidance"] = f"Install Git {'.'.join(map(str, MINIMUM_GIT))} or later; nothing was cloned or selected automatically."
        return record
    top = git_read(git, root, "rev-parse", "--show-toplevel")
    if top is None:
        record["guidance"] = "Select an existing Git checkout explicitly; nothing was cloned or selected automatically."
        return record
    if Path(os.fsdecode(top).strip()).resolve() != root:
        record["guidance"] = "Select the Git checkout root, rather than a directory inside another checkout."
        return record
    head = git_read(git, root, "rev-parse", "--verify", "HEAD")
    branch = git_read(git, root, "symbolic-ref", "--quiet", "--short", "HEAD")
    # Submodules are skipped: their own configuration would apply inside them.
    status = git_read(git, root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignore-submodules=all")
    record.update(status="found" if head is not None and status is not None else "unknown",
                  head=head.decode().strip() if head is not None else None,
                  branch=branch.decode().strip() if branch is not None else None)
    if status is not None:
        fields = status.split(b"\0")
        index = 0
        while index < len(fields):
            item = fields[index]
            index += 1
            if not item:
                continue
            code, filename = os.fsdecode(item[:2]), os.fsdecode(item[3:])
            if code == "??":
                record["untracked"].append(filename)
            else:
                change = {"status": code, "path": filename}
                if "R" in code or "C" in code:
                    change["original_path"] = os.fsdecode(fields[index])
                    index += 1
                record["tracked_changes"].append(change)
        record["dirty"] = bool(record["tracked_changes"] or record["untracked"])
    if record["dirty"]:
        record["guidance"] = "Inspect the reported edits before reusing this checkout; no files were changed."
    elif record["branch"] is None:
        record["guidance"] = "HEAD is detached; no checkout was switched."
    return record


def installed_package(start, name):
    for root in (start, *start.parents):
        if root.name == "node_modules":
            continue
        candidate = root / "node_modules" / name / "package.json"
        try:
            candidate.lstat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        return candidate
    return None


def parser_report(engine, required_for, declared=None):
    # index.js imports both parsers at module load. Resolve from the real
    # context directory because MCP can use a link or a separate npm copy.
    if engine["status"] != "found":
        return []
    start = Path(engine["path"]).parent
    parsers = []
    for name in ("tree-sitter", "tree-sitter-rust"):
        item = {"name": name, "version": None, "path": None, "status": "missing",
                "required_for": required_for, "runtime_support": "unknown"}
        if declared is not None:
            item["declared"] = declared.get(name)
        try:
            path = installed_package(start, name)
            if path:
                item["path"] = str(path.resolve())
                value = read_json(path)
                require(isinstance(value, dict), "invalid installed parser package metadata")
                item.update(status="found", version=value.get("version"))
        except (OSError, ValueError, RuntimeError) as error:
            item["error"] = str(error)
        parsers.append(item)
    return parsers


def specdoc_hashes(package, *, engine_only):
    """Compare code and query files without loading modules or following links inside lib."""
    lib = package / "lib"
    require(not lib.is_symlink(), f"linked SpecDoc library: {lib}")
    pending = [lib / "context"] if engine_only else [lib, package / "bin/specdoc.js"]
    files = {}
    remaining = MAX_FILE_BYTES
    entries = 0
    while pending:
        path = pending.pop()
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            with os.scandir(path) as children:
                for child in children:
                    entries += 1
                    require(entries <= 1024, f"too many SpecDoc files in {lib}")
                    pending.append(Path(child.path))
            continue
        require(stat.S_ISREG(mode), f"not a regular SpecDoc file: {path}")
        content = read_file(path)
        remaining -= len(content)
        require(remaining >= 0, f"SpecDoc library exceeds {MAX_FILE_BYTES} bytes: {lib}")
        files[path.relative_to(package).as_posix()] = digest(content)
    return files


def specdoc_differences(cli, other, *, engine_only):
    selected = specdoc_hashes(cli, engine_only=engine_only)
    compared = specdoc_hashes(other, engine_only=engine_only)
    return sorted(name for name in selected.keys() | compared.keys() if selected.get(name) != compared.get(name))


def engine_identity(package):
    if package is None:
        return {"path": None, "status": "missing"}
    engine = package / "lib/context/runtime.js"
    if any(item.is_symlink() for item in (engine.parent.parent, engine.parent, engine)):
        return {"path": str(engine), "status": "missing", "error": "linked file or directory inside SpecDoc package"}
    return file_identity(engine)


def path_cli_report(cli, search):
    path = shutil.which("specdoc", path=search)
    record = {"path": path, "resolved": None, "status": "missing" if not path else "unknown",
              "same_cli_bytes": None, "differences": None}
    if not path:
        return record
    try:
        resolved = Path(path).resolve(strict=True)
        record["resolved"] = str(resolved)
        if resolved.parts[-2:] != ("bin", "specdoc.js"):
            return record
        package = resolved.parent.parent
        metadata = read_json(package / "package.json")
        if isinstance(metadata, dict) and metadata.get("name") == "specdoc-cli":
            differences = specdoc_differences(cli, package, engine_only=False)
            record.update(status="found", same_cli_bytes=not differences, differences=differences)
    except (OSError, ValueError, RuntimeError) as error:
        record["error"] = str(error)
    return record


def specdoc_report(config, roots, search):
    root = roots[config["checkout"]]
    cli = root / "cli"
    mcp = root / "mcp"
    installed_engine = installed_package(mcp, "specdoc-cli")
    mcp_package = installed_engine.parent if installed_engine else None
    package = cli / "package.json"
    metadata = read_json(package) if package.is_file() else {}
    require(isinstance(metadata, dict) and isinstance(metadata.get("optionalDependencies", {}), dict) and isinstance(metadata.get("engines", {}), dict), "invalid SpecDoc package metadata")
    cli_identity = engine_identity(cli)
    mcp_identity = engine_identity(mcp_package)
    parsers = parser_report(cli_identity, "local Rust context indexing", metadata.get("optionalDependencies", {}))
    differences = None
    if cli_identity["status"] == mcp_identity["status"] == "found":
        try:
            differences = specdoc_differences(cli, mcp_package, engine_only=True)
        except (OSError, ValueError) as error:
            mcp_identity["comparison_error"] = str(error)
    return {"checkout": str(root), "package": {"name": metadata.get("name"), "version": metadata.get("version"),
            "node_required": metadata.get("engines", {}).get("node")},
            "cli": {"entrypoint": file_identity(cli / "bin/specdoc.js"), "engine": cli_identity},
            "mcp": {"required": config["require_mcp"], "entrypoint": file_identity(mcp / "server.js"), "engine": mcp_identity,
                    "parsers": parser_report(mcp_identity, "MCP server startup")},
            "same_engine_bytes": None if differences is None else not differences, "engine_differences": differences,
            "path_cli": path_cli_report(cli, search),
            "parsers": parsers, "require_parsers": config.get("require_parsers", True), "runtime_support": "unknown",
            "guidance": "Compare the selected CLI's lib/context with MCP and its bin/specdoc.js and lib with the PATH package. Choose the selected CLI if copies differ. Node version, native ABI, MCP connection and operation support remain unknown."}


def merged_report(config, roots, git):
    root = roots[config["checkout"]]
    commit = git_read(git, root, "rev-parse", "--verify", "--end-of-options", config["ref"] + "^{commit}")
    revision = commit.decode().strip() if commit else None
    matches = revision == config["expected_commit"] if "expected_commit" in config and revision else None
    record = {"checkout": str(root), "ref": config["ref"], "revision": revision, "expected_commit_matches": matches,
              "authority": "caller-selected-merged", "status": "found" if revision and matches is not False else "missing", "sources": [],
              "guidance": "The configured ref is a caller assertion of merged authority. Local Git verifies bytes, not forge merge status or remote freshness; no fetch was performed."}
    for path in config["paths"]:
        blob = git_read(git, root, "rev-parse", "--verify", revision + ":" + path) if revision else None
        content = git_read(git, root, "cat-file", "blob", blob.decode().strip()) if blob else None
        record["sources"].append({"path": path, "blob": blob.decode().strip() if blob else None,
                                  "sha256": digest(content) if content is not None else None,
                                  "status": "found" if content is not None else "missing"})
    if any(s["status"] == "missing" for s in record["sources"]):
        record["status"] = "missing"
    return record


def manifest_report(path, verify=False):
    path = absolute(path, "task_manifest")
    record = {"path": str(path), "verification": "identity-only", "content_verified": False}
    try:
        content = read_file(path)
    except (OSError, ValueError) as error:
        return {**record, "status": "missing", "error": str(error)}
    record["sha256"] = digest(content)
    try:
        manifest = task_manifest(content)
    except (ValueError, RecursionError) as error:
        return {**record, "status": "invalid", "identity_matches": False, "error": str(error)}
    record.update(status="unknown", identity_matches=True, id=manifest["id"],
                  implementation=manifest.get("implementation"), selection=manifest.get("selection"),
                  sources=manifest.get("sources"), required_gaps=manifest.get("requiredGaps"),
                  guidance="Identity only. Use --verify-manifest to check pinned sources and gap declarations with SpecDoc.")
    if verify:
        try:
            record["validator"] = verify_manifest(content, manifest["id"])
        except (OSError, ValueError, RecursionError) as error:
            return {**record, "status": "invalid" if isinstance(error, ValueError) else "unavailable",
                    "error": str(error), "guidance": "Check the selected SpecDoc installation, manifest and local Git objects."}
        record.update(verification="specdoc", content_verified=True,
                      guidance="Pinned sources verified. Inspect required gaps and confirm merge authority and task coverage separately.")
    return record


def inspect(config_path, tool_root, verify=False):
    require(config_path.is_absolute(), "doctor --config must be an absolute path")
    config_path = config_path.resolve()
    data = load_config(config_path)
    require(not verify or "task_manifest" in data, "--verify-manifest needs task_manifest in the workspace config")
    roots = {name: absolute(value["path"], name) for name, value in data["checkouts"].items()}
    # Ignore relative PATH entries so an unrelated current directory cannot select Git.
    search = os.pathsep.join(p for p in os.get_exec_path() if Path(p).is_absolute())
    git = shutil.which("git", path=search)
    version = git_version(git) if git else None
    git_record = {"path": git, "version": ".".join(map(str, version)) if version else None,
                  "status": "missing" if not git else "found" if version and version >= MINIMUM_GIT else "unsupported"}
    if git_record["status"] != "found":
        git = None
    checkouts = [checkout_report(name, value, git) for name, value in data["checkouts"].items()]
    capabilities = []
    for capability in data.get("capabilities", []):
        root = roots[capability["checkout"]]
        checks = [{"kind": "file", "name": name, **file_identity(root / name)} for name in capability.get("files", [])]
        for name in capability.get("commands", []):
            path = shutil.which(name, path=search)
            checks.append({"kind": "command", "name": name, "path": path, "status": "found" if path else "missing", "version": "unknown"})
        missing = any(c["status"] == "missing" for c in checks)
        if "any_files" in capability:
            alternatives = [{"kind": "file", "name": name, "alternative": True, **file_identity(root / name)}
                            for name in capability["any_files"]]
            missing |= not any(c["status"] == "found" for c in alternatives)
            checks.extend(alternatives)
        capabilities.append({**capability, "checks": checks, "status": "missing" if missing else "unknown",
                             "guidance": capability.get("guidance") or "Select a checkout containing the declared files and provision missing executables separately; runtime readiness has not been established."})
    result = {"schema_version": 1, "kind": "workspace-doctor", "config": file_identity(config_path),
              "tool_catalog": file_identity(tool_root / "tools/oracles.json"), "git": git_record,
              "checkouts": checkouts, "capabilities": capabilities,
              "limits": ["Read-only fixed Git queries and filesystem inspection only; no project commands, installs, network, VM access or services.",
                         "Presence does not establish executable versions, native parser support, merged authority, runtime readiness or test success."]}
    if "merged_specs" in data:
        result["merged_specs"] = merged_report(data["merged_specs"], roots, git)
    if "specdoc" in data:
        result["specdoc"] = specdoc_report(data["specdoc"], roots, search)
    if "task_manifest" in data:
        result["task_manifest"] = manifest_report(data["task_manifest"], verify)
        if verify:
            result["limits"][0] = "SpecDoc manifest verification runs Node and local Git. No project checks, VM access or publication."
    missing = ["checkout:" + c["id"] for c in checkouts if c["required"] and c["status"] != "found"]
    missing.extend("capability:" + c["id"] for c in capabilities if c["required"] and c["status"] == "missing")
    if result.get("merged_specs", {}).get("status") == "missing":
        missing.append("merged_specs")
    if "specdoc" in result:
        specdoc = result["specdoc"]
        if specdoc["cli"]["entrypoint"]["status"] == "missing" or specdoc["cli"]["engine"]["status"] == "missing":
            missing.append("specdoc:cli")
        if specdoc["mcp"]["required"]:
            if specdoc["mcp"]["entrypoint"]["status"] == "missing" or specdoc["mcp"]["engine"]["status"] == "missing":
                missing.append("specdoc:mcp")
            elif specdoc["same_engine_bytes"] is not True:
                missing.append("specdoc:shared-engine")
            missing.extend("specdoc:mcp:" + p["name"] for p in specdoc["mcp"]["parsers"] if p["status"] == "missing")
        if specdoc["require_parsers"]:
            missing.extend("specdoc:" + p["name"] for p in specdoc["parsers"] if p["status"] == "missing")
        specdoc["node"] = {"path": shutil.which("node", path=search), "version": "unknown"}
        if not specdoc["node"]["path"]:
            missing.append("specdoc:node")
    if result.get("task_manifest", {}).get("status") in ("missing", "invalid", "unavailable"):
        missing.append("task_manifest")
    result["missing_required"] = missing
    result["status"] = "missing" if missing else "unknown"
    return result


def print_source_summary(result):
    if "merged_specs" in result:
        merged = result["merged_specs"]
        found = sum(s["status"] == "found" for s in merged["sources"])
        mismatch = " expected commit differs" if merged["expected_commit_matches"] is False else ""
        print(f"  merged_specs: {merged['status']} ref={merged['ref']} commit={merged['revision'] or 'unknown'} "
              f"sources={found}/{len(merged['sources'])}{mismatch}")
    if "specdoc" in result:
        spec = result["specdoc"]
        comparison = {True: "match", False: "drift", None: "unknown"}
        path_cli = spec["path_cli"]
        path_state = "missing" if path_cli["status"] == "missing" else comparison[path_cli["same_cli_bytes"]]
        print(f"  specdoc: cli_file={spec['cli']['entrypoint']['status']} path_cli={path_state} "
              f"mcp_file={spec['mcp']['entrypoint']['status']} mcp_engine={comparison[spec['same_engine_bytes']]}")
    if "task_manifest" in result:
        manifest = result["task_manifest"]
        details = manifest["path"]
        if manifest["status"] == "unknown":
            details = f"id={manifest['id']}"
            for field in ("sources", "required_gaps"):
                items = manifest.get(field)
                details += f" {field}={len(items) if isinstance(items, list) else 'unknown'}"
            details += f" verification={manifest['verification']}"
            if manifest.get("validator"):
                details += f" validator={manifest['validator']}"
        elif manifest.get("error"):
            details += " " + manifest["error"]
        print(f"  task_manifest: {manifest['status']} {details}")


def main(config, as_json, tool_root, verify=False):
    result = inspect(config, tool_root, verify)
    if as_json:
        print(json.dumps(result, indent=2))
    else:
        print(f"Workspace prerequisites: {result['status']}; runtime readiness remains unknown")
        for checkout in result["checkouts"]:
            print(f"  {checkout['id']}: {checkout['path']} {checkout['head'] or 'no HEAD'} branch={checkout['branch']} dirty={checkout['dirty']}")
            print(f"    tracked changes: {len(checkout['tracked_changes'])}; untracked: {len(checkout['untracked'])}; {checkout['status']}")
        for capability in result["capabilities"]:
            print(f"  {capability['id']}: {capability['status']} ({'required' if capability['required'] else 'optional'})")
        print_source_summary(result)
        for item in result["missing_required"]:
            print(f"  missing required: {item}")
        print("Use --json for source hashes, individual checks and guidance. No project commands ran.")
    return 1 if result["missing_required"] else 0
