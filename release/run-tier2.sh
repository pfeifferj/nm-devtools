#!/bin/bash
# Run NetworkManager's tier 2 release pipeline jobs.
# Usage: NM_RELEASE_TOKEN=<api-token> ./run-tier2.sh <pipeline-id>

set -euo pipefail
[[ $# == 1 && $1 =~ ^[1-9][0-9]*$ ]] || { echo "usage: run-tier2.sh <pipeline-id>" >&2; exit 2; }
: "${NM_RELEASE_TOKEN:?set NM_RELEASE_TOKEN}"

exec python3 - "$1" <<'PY'
import json
import os
import subprocess
import sys
import time

API = "https://gitlab.freedesktop.org/api/v4/projects/NetworkManager%2FNetworkManager"
ACTIVE = {"created", "pending", "running", "preparing", "waiting_for_resource", "waiting_for_callback", "scheduled"}
pipeline = sys.argv[1]
header = ("PRIVATE-TOKEN: " + os.environ.pop("NM_RELEASE_TOKEN") + "\n").encode()


def seconds(key, default):
    value = os.environ.get(key, str(default))
    if not value.isdecimal() or int(value) < 1:
        sys.exit(f"{key} must be a positive number of seconds")
    return int(value)


deadline = time.monotonic() + seconds("NM_TIER2_TIMEOUT", 7200)
interval = seconds("NM_TIER2_POLL_SECONDS", 30)


def remaining():
    left = deadline - time.monotonic()
    if left <= 0:
        sys.exit(f"Timed out waiting for tier 2 in pipeline {pipeline}")
    return left


def request(path, method="GET"):
    args = ["curl", "-qfsS", "-H", "@-", "-X", method, API + path]
    try:
        return subprocess.run(args, input=header, stdout=subprocess.PIPE, check=True,
                              timeout=min(30, remaining())).stdout
    except (subprocess.SubprocessError, OSError) as error:
        sys.exit(f"{method} {path} failed. Check the pipeline before rerunning. {error}")


def jobs():
    prep, tests = {}, {}
    page = 1
    while True:
        try:
            data = json.loads(request(f"/pipelines/{pipeline}/jobs?per_page=100&page={page}"))
        except ValueError as error:
            sys.exit(f"Invalid pipeline jobs page {page}: {error}")
        if not isinstance(data, list):
            sys.exit("Invalid pipeline jobs response")
        for job in data:
            if (not isinstance(job, dict) or type(job.get("id")) is not int or job["id"] <= 0
                    or not all(isinstance(job.get(k), str) and job[k] for k in ("name", "status", "stage"))):
                sys.exit(f"Invalid job on page {page}")
            name, stage = job["name"], job["stage"]
            if stage == "prep" and name.startswith("tier2:") and name.endswith("@prep"):
                group = prep
            elif stage == "tier2":
                group = tests
            else:
                continue
            if name in group:
                sys.exit(f"Ambiguous job {name} in {stage}")
            group[name] = job
        if len(data) < 100:
            return prep, tests
        page += 1


# GitLab replaces retried job IDs and omits previous attempts from the listing.
selected = None
submitted = {}
while True:
    prep, tests = jobs()
    expected = {f"tier2:{name[2:]}@prep" for name in tests if name.startswith("t_")}
    if not expected or "t_" in tests or expected != prep.keys():
        sys.exit(f"Expected matching tier 2 image builds and tests. Unpaired: {sorted(expected ^ prep.keys())}")
    names = (set(prep), set(tests))
    if selected is not None and names != selected:
        sys.exit("Tier 2 job selection changed while polling")
    selected = names

    pending = [job for job in (*prep.values(), *tests.values()) if job["status"] != "success"]
    if not pending:
        print("All tier 2 jobs succeeded")
        break
    images_ready = all(job["status"] == "success" for job in prep.values())
    actions = []
    for job in pending:
        name, status = job["name"], job["status"]
        if status in ACTIVE or submitted.get(name) == (job["id"], status):
            continue
        if name in submitted:
            sys.exit(f"Job {name} ({job['id']}) is {status} after submission")
        if job["stage"] == "prep" and status == "manual":
            actions.append((job, "play"))
        elif job["stage"] == "tier2" and name.startswith("t_") and status == "skipped":
            if images_ready:
                actions.append((job, "retry"))
        else:
            sys.exit(f"Job {name} ({job['id']}) is {status}")
    for job, action in actions:
        print(f"{action} {job['name']} ({job['id']})", flush=True)
        request(f"/jobs/{job['id']}/{action}", "POST")
        submitted[job["name"]] = (job["id"], job["status"])
    print(f"Waiting for {len(pending)} tier 2 jobs", flush=True)
    time.sleep(min(interval, remaining()))
PY
