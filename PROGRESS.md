# Progress

## Goal

Keep the personal COSMIC/Waydroid session open while two agents run independent
Android test profiles. Boot the same pinned, read-only system and vendor
images, with separate app data, writable overlays, private IPs, full-UI
windows, resolutions, and device endpoints. The end-to-end acceptance test is
a concurrent app run, then a restart of each test profile with persistence and
no interruption to the other two windows.

## Implemented

- `wmctl plan [PROFILE]` validates the TOML profiles and prints their image,
  data, network, ADB, and Android display settings. The first profiles are
  `agent-a` at 1280×720 and `agent-b` at 1920×1080. These are requested settings
  for the future backend.
- `wmctl doctor` checks the host images, Binder control, Wayland socket, named
  backend capability, and route overlap without launching anything.
- `agent-session` claims, inspects, explicitly takes over, and finishes a
  session. It serializes ownership updates and durably writes the new handoff
  before releasing the lock. See AGENTS.md for the recovery protocol.
- Profile lifecycle and live device integration are pending.

## Verification

- 2026-11-23 UTC. `python3 -m unittest discover -s tests -v` passed **5/5**.
  Tests cover independent targets, rejected overlap, competing claims,
  interrupted-owner recovery, and removal only after a complete handoff.
- `./wmctl doctor` found readable stock images, Binder control, a Wayland
  socket, and no overlap for the proposed private networks in the host IPv4
  main routing table. Stock Waydroid 1.6.3 lacks `--instance`, the expected
  blocker. No Android boot or rendering test ran.

## Runtime ownership

No manager-owned Waydroid sessions, listeners, mounts, or background jobs.
The existing stock session was observed running. Only read-only host commands
queried it. The ROK checkout and its saves were left in place.

## Next step

Run the candidate patch applicability check in a scratch clone, without
installing it on the host.

```sh
scratch=$(mktemp -d)
git clone --depth 1 --branch 1.6.3 https://github.com/waydroid/waydroid.git "$scratch/source"
curl --fail --location https://github.com/waydroid/waydroid/pull/1990.patch -o "$scratch/multi-instance.patch"
git -C "$scratch/source" apply --check "$scratch/multi-instance.patch"
```

The candidate branch was observed at `bcd79d5fc522fdac514fae1a06efd5f1d4e0d545`.
Pin the exact source before adapting it. The branch derives its subnet from the
instance name and delegates the guest address to DHCP. Its optional nftables
path contains shared table names. Verify default-path, Binder, D-Bus policy,
network start/cleanup, and image mount behavior on a separate test backend,
and implement explicit profile IP/resolution handling before launching it.
The first runtime checkpoint is one isolated test profile alongside personal.
