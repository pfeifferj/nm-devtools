"""Read and validate check definitions for discovery and VM evidence."""

from pathlib import Path
import re

from workspace_doctor import ORACLE_ID, read_json, relative, require


TOKEN = re.compile(r"\{([a-z_]+)\}")
REPOS = {"netfyr", "nm-devtools"}
FIELDS = {
    "id", "title", "repo", "description", "terms", "context", "evidence_kind",
    "limits", "files", "commands", "runtime", "parameters", "invocation",
    "effects", "evidence", "docs", "skills",
}


def strings(value):
    return isinstance(value, list) and all(isinstance(v, str) and v for v in value)


def validate_invocation(value, parameters):
    require(isinstance(value, dict) and set(value) == {"cwd", "argv", "environment"}, "invalid invocation fields")
    require(isinstance(value["cwd"], str) and value["cwd"], "invalid invocation cwd")
    require(strings(value["argv"]) and value["argv"], "invalid invocation argv")
    env = value["environment"]
    require(isinstance(env, dict) and all(re.fullmatch(r"[A-Z_][A-Z_0-9]*", k) and isinstance(v, str) for k, v in env.items()), "invalid invocation environment")
    for item in [value["cwd"], *value["argv"], *env.values()]:
        require(set(TOKEN.findall(item)) <= {"repo", *parameters}, "unknown invocation parameter")
        require("{" not in TOKEN.sub("", item) and "}" not in TOKEN.sub("", item), "invalid invocation placeholder")


def parameter_value(name, spec, value):
    require(isinstance(value, str) and value and "\x00" not in value, f"invalid {name}")
    kind = spec["type"]
    if kind in ("positive_integer", "nonnegative_integer"):
        pattern = r"[1-9][0-9]*" if kind == "positive_integer" else r"(0|[1-9][0-9]*)"
        require(re.fullmatch(pattern, value), f"{name} must be a {kind.replace('_', ' ')}")
    elif kind == "absolute_path":
        require(Path(value).is_absolute(), f"{name} must be an absolute path")
    return value


def load_catalog(path):
    data = read_json(path)
    require(isinstance(data, dict) and set(data) == {"schema_version", "oracles"}, "invalid catalog fields")
    require(type(data["schema_version"]) is int and data["schema_version"] == 1, "unsupported catalog schema")
    require(isinstance(data["oracles"], list) and data["oracles"], "empty oracle catalog")
    ids = set()
    for entry in data["oracles"]:
        require(isinstance(entry, dict) and FIELDS <= entry.keys() <= FIELDS | {"case_discovery"}, "invalid oracle fields")
        for key in ("id", "title", "description", "repo", "context", "evidence_kind"):
            require(isinstance(entry[key], str) and entry[key], f"invalid oracle {key}")
        require(re.fullmatch(ORACLE_ID, entry["id"]), "invalid oracle ID")
        require(entry["id"] not in ids, f"duplicate oracle ID: {entry['id']}")
        ids.add(entry["id"])
        require(entry["repo"] in REPOS, "unknown owning repository")
        require(entry["context"] in {"host", "rootless_netns", "disposable_vm"}, "unknown execution context")
        for key in ("terms", "limits", "files", "runtime", "effects", "docs", "skills"):
            require(strings(entry[key]), f"invalid {key} list")
        for key in ("files", "docs", "skills"):
            require(all(relative(p) for p in entry[key]), f"invalid {key} path")
        require(isinstance(entry["commands"], list), "invalid commands list")
        for command in entry["commands"]:
            require(isinstance(command, dict) and {"name"} <= command.keys() <= {"name", "environment", "version"}, "invalid command fields")
            require(all(isinstance(v, str) and v for v in command.values()), "invalid command requirement")
        params = entry["parameters"]
        require(isinstance(params, dict), "invalid parameters")
        for name, spec in params.items():
            require(re.fullmatch(r"[a-z_]+", name) and name != "repo", "invalid parameter name")
            require(isinstance(spec, dict) and {"type", "description"} <= spec.keys() <= {"type", "description", "default"}, "invalid parameter fields")
            require(isinstance(spec["type"], str) and spec["type"] in {
                "string", "absolute_path", "positive_integer", "nonnegative_integer",
            }, "invalid parameter type")
            require(isinstance(spec["description"], str) and spec["description"], "missing parameter description")
            if "default" in spec:
                parameter_value(name, spec, spec["default"])
        validate_invocation(entry["invocation"], params)
        if "case_discovery" in entry:
            require(entry["repo"] == "nm-devtools", "case discovery requires nm-devtools")
            validate_invocation(entry["case_discovery"], {})
        evidence = entry["evidence"]
        require(isinstance(evidence, dict) and {"artifacts", "location", "success"} <= evidence.keys() <= {"artifacts", "location", "success", "task_context"}, "invalid evidence fields")
        require(strings(evidence["artifacts"]) and all(isinstance(evidence[k], str) and evidence[k] for k in ("location", "success")), "invalid evidence contract")
        if "task_context" in evidence:
            context = evidence["task_context"]
            require(isinstance(context, dict) and set(context) == {"runner_support", "manifest", "oracle_id", "identity", "limits"}, "invalid task context evidence fields")
            require(isinstance(context["runner_support"], str) and context["runner_support"] in {"vm-test", "not-integrated"}, "unknown task context runner support")
            require(all(isinstance(context[k], str) and context[k] for k in ("manifest", "oracle_id", "identity")) and strings(context["limits"]), "invalid task context evidence contract")
            require(context["oracle_id"] == entry["id"], "task context oracle ID does not match the entry")
            if context["runner_support"] == "vm-test":
                require(entry["context"] == "disposable_vm", "vm-test requires a disposable VM context")
    return data["oracles"]


def get_oracle(entries, oracle_id):
    entry = next((item for item in entries if item["id"] == oracle_id), None)
    require(entry is not None, f"unknown oracle ID: {oracle_id}")
    return entry


def render(value, bindings):
    if isinstance(value, str):
        return TOKEN.sub(lambda match: bindings.get(match[1], match[0]), value)
    if isinstance(value, list):
        return [render(v, bindings) for v in value]
    return {k: render(v, bindings) for k, v in value.items()}
