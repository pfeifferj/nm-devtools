# NetworkManager releases

## Choose the pipeline

Use the latest push pipeline for the intended branch and exact commit. Check
both before supplying its numeric ID to `release/run-tier2.sh PIPELINE_ID`.
This command starts real jobs on gitlab.freedesktop.org. It needs Python 3,
curl and `NM_RELEASE_TOKEN` in the environment with API access to the upstream
NetworkManager project and permission to run jobs.

The helper reads every jobs page. Each `tier2:NAME@prep` image job in `prep`
must match a `t_NAME` test in `tier2`. It plays manual image jobs, waits for
all images to succeed, then retries skipped matching tests. It follows
replacement job IDs and requires every tier 2 job to succeed. Check other
release prerequisites independently.

`NM_TIER2_POLL_SECONDS` defaults to 30 and `NM_TIER2_TIMEOUT` to 7200.
Each request has at most 30 seconds. On failure or timeout, inspect the
pipeline before rerunning. The helper never repeats a submission on an
uncertain response. Jobs may still be running.

## Build and sign

Run `release/release-container.sh rc1` in an interactive terminal for a dry
run. Set `NM_RELEASE_TOKEN` in the environment. A dry run still contacts
GitLab, builds packages and signs local tags. The wrapper releases the host
smartcard, mounts the USB bus and imports the public key. The container runs
its own GnuPG agent and prompts for the card PIN. Avoid signing on the host
until it exits.

`NM_SRC` selects the local checkout for image configuration and signing
defaults. The container clones remote `main` separately. For a stable release,
set `NM_RELEASE_BRANCH` to the intended `nm-*` branch. The wrapper fetches
local stable branch heads for upstream comparisons. The selected branch must
still pass upstream checks, including release script compatibility with `main`.

## Publish and recover

`--no-test` publishes. The [upstream release script](https://gitlab.freedesktop.org/NetworkManager/NetworkManager/-/blob/main/contrib/fedora/rpm/release.sh)
uses project 411 on gitlab.freedesktop.org. The wrapper requires that host
and allows an alternate `NM_RELEASE_PROJECT` only for a dry run. Use trusted
sources even for dry runs. They execute in the signing container.

When the release script returns, the wrapper exports completed tarballs and
their `.sha256sum` files to `NM_RELEASE_OUT` (default `$NM_SRC/release-out`),
including after an upstream failure. It preserves the upstream failure status.
A successful `rc1` requires both the candidate and next development pairs.
Other modes require one pair. An export or logging failure also fails the run.
A container killed before export can still lose files.

After a successful publishing command and export, the wrapper reads each
[GitLab release by tag](https://docs.gitlab.com/api/releases/#get-a-release-by-a-tag-name)
and checks the archive and checksum links. This catches a rejected release
creation even when upstream exits zero. It does not download the assets.
If confirmation fails or the run stops, inspect the remote refs, package
files, release entries and local exports for each version before retrying.
A failed command can already have published part or all of the release.
