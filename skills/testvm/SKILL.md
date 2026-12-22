---
name: testvm
description: "Use the shared nmtest libvirt guests for NetworkManager, nmstate and netfyr backend or engine acceptance. Covers testvm leases, snapshots, rollback, vm-test evidence, nm-vm, nmstate-vm, Fedora Rawhide and GNOME, CentOS Stream guests, mock NM and hwsim Wi-Fi scenarios."
allowed-tools: [Bash, Read]
---

# testvm

Operational reference for the libvirt test VMs and their helper scripts. All run
against `qemu:///system`; the user is in the `libvirt` group, so no `sudo` is
needed for virsh/qemu-img. There is no passwordless sudo and no guestfs-tools.

For netfyr, inspect `nm-tools --netfyr /path/to/netfyr describe
backend.acceptance --json` for the full guest suite or `engine.acceptance`
for engine-only cases when present. Read the selected checkout's
`tests/integration/coverage.md`. Discovery checks local metadata only.
It cannot start or claim a VM. The returned pytest command runs **only in
the disposable guest** with absolute guest checkout, probe and result paths.
Follow the lease workflow below, build and deploy the matching probe and
complete suite, and retain JUnit, probe identity and kernel evidence outside
the guest before rollback. When linking a pinned task, pair `vm-test -m FILE`
with `-r` and the selected oracle ID. Use a fresh evidence path. Before VM
contact the host [verifies the pin](../../docs/tools.md#verify-a-task-manifest)
using Python 3.9+, Git 2.45+, Node 22+ and SpecDoc. Set `SPECDOC_CLI` to the trusted
absolute `bin/specdoc.js` path when copies differ. Review required gaps and
merged authority separately.

## The VMs

Domains on the `nmtest` NAT network (`198.51.100.0/24`). Each has its own
MAC, a pinned DHCP IP, and an ssh alias, so they run concurrently.

| domain | IP / ssh alias | what it is | use for |
|--------|----------------|-----------|---------|
| `nm-rawhide` | `198.51.100.16` / `nm-vm` | headless Fedora rawhide, patched NetworkManager dev build (meson-installed) + host-deployed `nmstatectl` | NM/nmstate integration testing (default) |
| `nm-rawhide-gnome` | `198.51.100.17` / `gnome-vm` | fresh Fedora Cloud rawhide + GNOME Workstation, stock NM | GUI testing (nm-applet, connection editor), desktop repro |
| `nm-c9s` | `198.51.100.20` / `c9-vm` | headless CentOS Stream 9, in-VM NM meson build (same workflow as nm-rawhide) | NM/nmstate testing on the RHEL 9 target |
| `nm-c10s` | `198.51.100.18` / `c10-vm` | headless CentOS Stream 10, in-VM NM meson build (same workflow as nm-rawhide) | NM/nmstate testing on the RHEL 10 target |
| `nm-c11s` | `198.51.100.19` / `c11-vm` | stub: XML + DHCP + ssh alias wired, no image yet (Stream 11 unreleased) | future RHEL 11 target |

- Root, key auth via `~/.ssh/id_ed25519`. IPs are pinned via `ip-dhcp-host`
  entries in the `nmtest` network.
- Each active VM has a `baseline-known-good` snapshot for fast rollback.
- Use the same domain for the wrapper and rollback, for example
  `TESTVM_DOMAIN=nm-c9s nmstate-vm deploy` and `testvm -d nm-c9s rollback`.

## testvm (VM lifecycle, tool-agnostic)

`~/.local/bin/testvm` controls start/stop/snapshot. It knows nothing about NM or
nmstate. Pick a domain with `-d <name>` or `$TESTVM_DOMAIN` (default `nm-rawhide`);
it routes ssh to the right alias per domain. For domains backed by tracked
NoCloud seeds, `up`, `wait`, and `rollback` wait for cloud-init after ssh.

```
testvm up                      # start default VM, wait for ssh (+cloud-init if seeded)
testvm -d nm-rawhide-gnome up  # start the GNOME VM (runs alongside nm-rawhide)
testvm down                    # graceful shutdown
testvm status                  # domain state + ssh reachability
testvm domains                 # list all domains, state, and ssh alias
testvm rollback [snap]         # revert to snapshot (default baseline-known-good)
testvm snapshot <name>         # snapshot (disk+RAM) before destructive tests
testvm snapshots               # list snapshots
testvm console                 # serial console (exit Ctrl+])
testvm -d nm-rawhide-gnome ssh # ssh into the chosen domain
testvm claim [why]             # mark the domain in use by this session
testvm release                 # give it up
```

Typical loop: `testvm snapshot before-test` -> run a test -> `testvm rollback before-test`.

For a test run whose result someone else will judge, prefer `vm-test`: it
rolls back, installs prerequisites, deploys host files with sha256 checked on
both ends, runs the command, collects stdout/stderr/journal and `-e` paths
into an evidence directory, and rolls back again (also on failure). Read
`journal_status`, `files_status` and `rollback_status` in `meta` separately
from the command exit. See [VM evidence](../../docs/vms.md#vm-test).

```
vm-test -p tcpdump -f ./repro.sh -e /var/log/repro -- repro.sh --iterations 20
```

For network incidents, follow the
[network diagnostics workflow](../network-diagnostics/SKILL.md). Analyze an
existing sos report on the host without starting or claiming a VM. For an
incident still present in a guest, claim the selected domain and copy existing
evidence outside it before any rollback or reproduction run. Collect fresh
evidence inside that guest under its lease when needed. Preserve the checkout
layout: `bin/net-diagnose` resolves `../tools/net_diagnose_sos.py` relative to its
real path, so copying both into a flat directory does not enable sos modes.

Ordinary `vm-test -e PATH` rolls back before running the command, which can erase
the incident and its reports. Use direct copying for existing evidence. For an
authorized run that must preserve current guest state, `vm-test -s none -e PATH`
disables both rollbacks; `-k` alone skips only the final rollback. After retaining
the private report tree, analyze the host copy. A host capture does not describe
the guest's network namespace.

If `testvm domains` shows `error` for a domain, libvirt refused the connection
(its message is on stderr); report that rather than treating the domain as
missing.

### One session per domain

Run related commands in one long-lived shell or agent. The three wrappers
use the same caller as `testvm`. For shells the default owner is
`user@host:pid`. An explicit `TESTVM_OWNER` takes precedence over the Claude
session ID and Codex thread ID. Only share an owner intentionally. Coordinate
separately across accounts or different `XDG_RUNTIME_DIR` directories.

Guest-changing commands claim the domain. Before driving a guest manually,
run `testvm claim "reason"`. Check `testvm status` or `testvm domains` for
the holder. Another live session blocks use. Pick another domain or tell
the user. Do not set `TESTVM_FORCE=1` on your own. Run `testvm release`
when done. A running wrapper retains the lease through cleanup even if its
caller exits. A lease is stale once neither process matches its recorded PID
and start time. Older leases rely on PID liveness alone. Inspect lock or
metadata errors before retrying.

### Fix the clock after a rollback, before any dnf

Snapshots capture RAM, so a reverted guest resumes with the clock frozen at
capture time and NTP not resynced. Run this before installing anything:

```
ssh nm-vm 'timedatectl set-ntp true; chronyc makestep'   # or: date -u -s "$(date -u +%FT%T)"
ssh nm-vm 'date -u +%FT%TZ'                              # confirm before proceeding
```

On a rawhide guest weeks behind, `dnf install` resolves against metadata newer
than the guest expects and **removes packages to satisfy dependencies**. A
plain `dnf -y install <build deps>` has silently uninstalled libreswan and
nmstate while exiting 0. Skew also makes autotools rebuild generated files and
emit "timestamp in the future" during `tar`/`make`.

Guard against the silent case: `dnf` exiting 0 does not mean it installed what
you asked. Verify what you actually need, for example
`pkg-config --modversion libnl-3.0 libnm`, and re-check `rpm -q` for anything
the test itself depends on.

## nmstate-vm (build + deploy + apply nmstate)

Set `NMSTATE_REPO` to the host checkout for Rawhide builds and for looking
up examples on any domain. On Stream 9/10, `nmstate-vm` builds inside the
guest to match its glibc. It mounts the writable `NMSTATE_SRC` configured
in the domain XML at `/mnt/nmstate`. Check that both paths select the intended
checkout. See [provisioning](../../docs/provisioning.md).

```
nmstate-vm build           # cargo build --release nmstatectl on the host
nmstate-vm deploy          # build + scp to the VM's /usr/local/bin, print version
nmstate-vm test [args]     # deploy + run tests/integration in the VM; args go to pytest
nmstate-vm status          # deployed nmstatectl version
nmstate-vm <cmd> [args]    # any other nmstatectl subcommand, run in the VM:
                           # show, apply, commit, rollback, edit, policy, gc, gr,
                           # validate, statistic, format, autoconf, service,
                           # persist-nic-names, version, ...
```

Any other nmstatectl subcommand is passed through to the guest's nmstatectl
(`nmstate-vm statistic`, `nmstate-vm gc <state>`, `nmstate-vm commit`, ...).
For the subcommands that take a state file (`apply`, `gc`, `gr`, `policy`,
`validate`), each argument naming a state resolves as a literal path, else
`examples/<state>`, else `examples/<state>.yml` (repo at `~/workspace/nmstate`)
and is uploaded to the guest; `edit` and `service` run on a tty (editor,
foreground service). The repo ships ~50 example states (bonds, bridges,
VLANs, routes, DNS, SR-IOV, ipsec).

`test` builds the workspace, installs `nmstatectl` and `libnmstate.so.2`,
and runs `pytest tests/integration` in the guest. Rawhide copies the suite
and bindings to `~/nmstate-tests/`. Stream runs from the mounted checkout
with build outputs under `rust/vm-target/<domain>/`. Filter with
`-k <expr>`, `-m kernel` or `-m tier1`. Take a snapshot before changing
guest networking. Rollback does not undo writes to the shared host checkout,
including build outputs.

## nm-vm (build + deploy NetworkManager)

`~/.local/bin/nm-vm`. Unlike nmstate, NetworkManager must be built **inside** the
VM (the host can't produce runnable Fedora binaries). Seed-managed VMs mount the
host source read-only at `/mnt/nmsrc` through cloud-init; the prepared
`nm-rawhide` image already provides it. The build dir is `/root/nm-build`.
Every command that touches the source (`build`, `reconf`, `install`, `deploy`,
`run`, `test`) fails early if `/mnt/nmsrc` isn't the virtiofs mount.

```
nm-vm deps             # install guest build dependencies; safe to rerun
nm-vm build            # meson setup (if needed) + ninja in the VM
nm-vm install          # meson install + restart NetworkManager (full)
nm-vm deploy           # install Meson runtime targets + restart (Meson 0.60+)
nm-vm run [args]       # run the built daemon in foreground (--debug)
nm-vm test [args]      # run the NM test suite in the VM
nm-vm status           # running daemon version
nm-vm console|view     # serial / graphical console
nm-vm ssh [cmd]        # ssh into the VM
```

Use `nm-vm deploy` for enabled runtime targets, including helpers and PPP
plugins. It uses `meson install --tags runtime`. Use `nm-vm install` for
configuration, service units, other install tags or older Meson versions.
Both commands check the Meson install log and run the installed system
daemon's `--version` before restarting. If restart fails, the wrapper tries
to start a previously active service and reports failure. Roll back the
snapshot to undo partial changes on disk.

On a fresh guest, pass the domain to every command:

```
testvm -d nm-c9s up
TESTVM_DOMAIN=nm-c9s nm-vm deps
TESTVM_DOMAIN=nm-c9s nm-vm build
testvm -d nm-c9s snapshot baseline-known-good
```

On Stream 9/10, `deps` installs a pinned `libndp` pair from CentOS Koji,
checked against SHA-256 hashes committed in the script. Run `nm-vm reconf` if
Meson was configured before the dependencies were installed.

Cloud-init processes the seed once per instance. Editing user-data does not
change an initialized disk with the same instance ID; use a fresh overlay or a
new instance ID before recreating the baseline snapshot, and `virsh
snapshot-delete` the old snapshot first (duplicate names fail).

## Wi-Fi via hwsim

`nm-vm scenario vm/scenarios/hwsim-ap.sh` (repo-relative) stands up two
mac80211_hwsim APs in the guest: `hwsim-open` (wlan1, open) and `hwsim-wpa2`
(wlan2, WPA2-PSK `hwsim-secret`), both with DHCP. `wlan0` stays NM-managed as
the client, so `nmcli device wifi list` / `connect` and the nmtui wifi screens
work against them. DHCP supplies addresses without a default route or DNS
server; these APs have no upstream network. The script may install packages
and loads a kernel module. Snapshot the guest's current state before running
it and restore that snapshot when done:

```
testvm snapshot before-hwsim
nm-vm scenario vm/scenarios/hwsim-ap.sh
nm-vm ssh nmcli device wifi connect hwsim-open ifname wlan0
nm-vm ssh nmcli device wifi connect hwsim-wpa2 password hwsim-secret ifname wlan0
testvm rollback before-hwsim
```

The scenario refuses existing hwsim radios and `wlan0`/`wlan1`/`wlan2`, and
does not stop unrelated hostapd or dnsmasq processes. Restore the snapshot
before rerunning it. If the hwsim module is missing, Fedora guests can install
the package for the running kernel, with a Koji fallback for older kernels.
Other guests need that module installed beforehand. Fix the clock after a
rollback before installing packages (see above).

The APs and client share the guest's network namespace. Use this fixture for
scanning, authentication, DHCP and UI tests; a ping to an AP's local address
does not measure traffic over the simulated Wi-Fi link.

`nm-vm scenario` copies exactly one file into the VM, so any scenario must be
self-contained; hwsim-ap.sh inlines its hostapd configs for that reason. For
multi-file topologies (roaming, 802.1X over wifi) run
[bengal/scripts](https://github.com/bengal/scripts) from a full checkout inside
the guest instead.

## Mock NM service (no VM needed)

For client-only testing, upstream's mock daemon
(`tools/test-networkmanager-service.py`) on the session bus replaces a VM.
Gotcha: run clients with `LIBNM_USE_SESSION_BUS=1`, otherwise nmcli registers
its secret agent on the system bus and deadlocks waiting for a reply.

## Recovering a locked VM (no shell, no password)

If a domain has no ssh key and no known password, the qemu guest agent still
works: `virsh -c qemu:///system set-user-password <dom> root <pw>`, or
`qemu-agent-command` with `guest-exec`. Note the agent runs SELinux-confined
(`virt_qemu_ga_t`): it cannot write `/root`, edit config, run setenforce, or
start services. To seed ssh access into a fresh image cleanly, prefer a
cloud-init NoCloud seed ISO (build with `xorriso -as mkisofs -V CIDATA ...`,
attach as a cdrom) rather than fighting the agent.
