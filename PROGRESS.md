# Progress

For agent-run maintenance, use headless Waydroid startup, including any
required ROK restart. Open or attach a desktop window only on explicit
request. Native windows disrupt the user's tiled COSMIC workspaces.

2026-12-17T05:11:10Z (agy). Added default host-guest bridge mode with `--isolate` opt-out
(CLI + MCP) and `wmctl attach --all`. Changed `wmruntime.py`, `wmctl`, `wm-mcp.py`,
`tests/test_manager.py`, `README.md`, `agents/INDEX.md`. Bridge mode allows host-bound
traffic on the active Waydroid bridge past host firewalls (`iptables` INPUT / `firewalld`
trusted zone, cleaned up when the last profile stops) and enables `slirp4netns` host
loopback, so every guest can ping and reach host services at `host_address` (`192.168.232.1`)
and host `127.0.0.1` services at `gateway` (`192.168.232.2`), while the host pings and reaches
all guest services directly. Per-instance `--isolate` (`wmctl add/start/restart --isolate`,
MCP `isolate=true`) blocks the guest's IP and MAC from the host (`inet` input chain + `bridge`
forward `@host_addrs` set) while keeping DHCP, internet/DNS, and host-initiated ADB working.
`wmctl attach --all` raises native Wayland windows and opens `scrcpy` viewers in parallel for
every running profile. Checks: 63/63 unit tests (`uv run --offline --with 'mcp>=2.3,<3'
python -m unittest tests.test_manager -v`), `py_compile`, `git diff --check`. Live check with
concurrent disposable headless VANILLA profiles `agy-bridge` (192.168.233.2) and `agy-iso`
(192.168.233.3, `--isolate`): verified bidirectional ping, guest->laptop TCP on non-UFW port
18765 (`192.168.232.1`) and loopback 18766 (`192.168.232.2`), laptop->guest TCP 18767, and
full blocking of ping/host/loopback/wlan0 from `agy-iso` while keeping internet and ADB shell
working; post-cleanup host snapshot (`ip addr`, `ip route`, `nft`, `iptables INPUT`, units)
matched pre-test state identically. Pending: reload long-lived `wm-mcp.py` servers to pick up
the new `isolate` parameter and `host_address`/`network_mode` output fields.

2026-12-14T16:09:07Z (agy). Pushed `main` (`9247d37..8af3194`) to
`https://github.com/afzlwtu-2/waydroid-manager`, tagged `v0.1.0` on `8af3194`, and published
GitHub release `https://github.com/afzlwtu-2/waydroid-manager/releases/tag/v0.1.0`. Logged
the `v0.1.0` tag selection (chosen after 2m timeout) in `DECISSIONS.md`.

2026-12-14T16:02:43Z (agy). Switched `wmctl` IP allocation from counting up to reusing the
lowest free guest address on the subnet (`.1`–`.254` on an odd `/24`, `.4`–`.254` on an even
`/24`), removing `last_address`/`remember_address` and the stale
`$XDG_STATE_HOME/waydroid-manager/last-address-*` state file. Changed `wmctl`,
`tests/test_manager.py`, `README.md`, `agents/INDEX.md`, `DECISSIONS.md`. Checks: 60/60 unit
tests (`uv run --offline --with 'mcp>=2.3,<3' python -m unittest tests.test_manager -v`),
`py_compile`, `git diff --check`, and an isolated temp-config check copying live `profiles.toml`
(assigned `.2` and `.3` despite `.90`/`.97` in use). Running profiles `claude-signins` (.90)
and `codex-camera-check` (.97) were left untouched. No live Android container was booted.

2026-12-11T01:20Z (claude). `wmctl status` text output is now an aligned table: a dim
header, a state with a dot (green ● running, dim ○ stopped, yellow starting/stopping, red ✕
failed), image, "13 (LineageOS 20.0)" with a yellow ↑ when a newer image exists, short root
("Magisk 26.3"), CPU, RAM, display (dim when not read live), media, and dim notes. One footer
line names the newest Waydroid image per build. Colors only on a TTY without `NO_COLOR`;
`--json` is unchanged. 60 tests pass.

2026-12-11T01:03Z (claude). Renamed the imported personal profile `rok` to `main`
(`wmctl rename`; instance `wmhome`, data and 192.168.233.1 kept; AGENTS.md updated). The old
192.168.233.0/24 bridge stopped at 01:03:00Z once the user closed every instance, and its
bridge and nft tables were removed. `wmctl start main --headless` took 14 s. Android had
`192.168.233.1/23` and pinged 192.168.232.2, 1.1.1.1 and a DNS name. Status: GAPPS,
Android 13 (LineageOS 20.0 2026-09-27), Magisk 0fe46c5a-delta (26301), cpu 29.4%,
ram 7.5 GiB. After `wmctl stop main`, host addresses, routes, nft tables and units matched
the snapshot taken before; while stopped, `main` still shows its image's versions.
Pending outside this repo: `reverse-eng/rok/scripts/run_panel_client.py` uses
`OFFICIAL_PROFILE` (`rok`) with `wmctl plan` and allowlists `192.168.233.10:5555`. It fails
closed (refuses `--allow-unrenamed-package`) until it uses `main` and `192.168.233.1:5555`.

2026-12-11T00:57Z (claude). **rok at 192.168.233.1, counting addresses, richer status,
claim fixes** (`93fc9a4`, merged to main, not pushed). An odd /24 now has a /23 link: the
bridge, slirp gateway and DNS sit at 192.168.232.1-.3 (slirp4netns fixes gateway .2 and DNS
.3), so profiles use 192.168.233.1-.254 (`wmruntime.link_network`, `Network.for_profiles`,
network unit `wmctl-network-1000-192.168.232.0-23`). New addresses count up from the last one
handed out (`$XDG_STATE_HOME/waydroid-manager/last-address-<subnet>`). Live `profiles.toml`:
`rok` is now `192.168.233.1/24`. **Transition:** the old 192.168.233.0/24 bridge was still
running four other sessions' disposables (.4-.7). New profiles at .4 and up join that bridge
until its last member stops; `rok` (.1) refuses to start until then, and the error names
the members. `status` (CLI and MCP) adds the GAPPS/VANILLA edition, the Android, LineageOS
and Magisk versions (read once per boot, cached in `state/android-info/`), the newest Waydroid
OTA image (6 h cache) with `update_available`, and CPU and RAM per instance. `--brief`
skips the slow parts and MCP bookkeeping uses it. Claim failures, from transcripts since
2026-12-01: (1) the "full Magisk app did not become available" race on first boot, now
retried and reinstalled for 45 s; (2) Android stalls before networking (e.g. wd6a7d
2026-12-11T00:27Z: no DHCP in 130 s, 11 s CPU; the retry booted). That stall now logs boot
diagnostics, the helper reports the journal reason, and the MCP retries a failed unit once;
(3) agents passing `name` to `waydroid_add_profile` (now an alias), and vague "No requested
test profile" errors (now specific). Checks: 59 tests pass (`uv run --with 'mcp>=2.3,<3'
python -m unittest tests.test_manager`). Live check on a temporary config at
192.168.235.0/24 (worktree code): two VANILLA profiles booted at .1 and .2 in 22 s, Android saw
/23, pinged the gateway, each other, 1.1.1.1 and a DNS name. After both were deleted, the next
add got .3. Host addresses, routes, nft tables and units matched the snapshot taken before.
Read-only `status` on the live config showed versions and CPU/RAM for four running instances.
Not yet verified: `rok` booting at .1 on the /23 (blocked until the old bridge empties).
Pending outside this repo: `~/@Projects/mine/reverse-eng/rok/scripts/run_panel_client.py:129`
allowlists `192.168.233.10:5555` for rok; it needs `192.168.233.1:5555`.

2026-12-10T06:01Z (claude, from the rok session). **VANILLA by default.** Profiles
carry `gapps` (missing = true, so `rok` and older entries keep GAPPS); `wmctl add`
and the MCP add tool write `gapps = false` unless `--gapps` / `gapps=true`, and
such profiles boot `images.vanilla_directory`. Without VANILLA images they boot
GAPPS with GMS, GSF and the Play Store disabled (`wmandroid.set_google_services`,
checked every boot). Heads-up pop-ups are off on every non-imported profile.
Images (latest Waydroid OTA, sha256 checked): `/var/lib/waydroid/images-gapps`
(LineageOS 20.0-20260927 GAPPS) and `/var/lib/waydroid/images-vanilla`
(20260927 VANILLA), vendor 20261022 MAINLINE hard-linked into both; the stock
session's `/var/lib/waydroid/images` is untouched. Waydroid publishes nothing
newer than LineageOS 20 (Android 13). Tests read `tests/profiles.fixture.toml`
(`WMCTL_CONFIG`), so the live `profiles.toml` is untracked and now holds only the
persistent `rok` profile plus disposable ones (`rok-v69-3` deleted with `-f`).
47 tests pass. Commits `a237775`, `f1c3657`. Measured idle, 640×360: VANILLA
about 220 MiB host memory and 1.9% CPU against GAPPS 1.8 GiB and 74% two minutes
after boot (3.5% after five). Note: `rok` boots the 20260927 GAPPS image from its
next start (it was on 20260403).

2026-12-02T12:04:06Z. Added automatic 2-hour idle cleanup for stopped
disposable profiles in `93aae86` (local, not pushed). `wmruntime.py` tracks
per-instance idle timestamps in
`$XDG_STATE_HOME/waydroid-manager/disposable-idle/<instance>`
(`DISPOSABLE_IDLE_SECONDS = 7200`, `record_disposable_activity`,
`read_disposable_activity`, `clear_disposable_activity`, and
`touch_disposable_idle_on_cleanup` on systemd `ExecStopPost` `cleanup`). `wmctl`
updates activity on `add --disposable`, `start`, `stop`, and whenever an
instance has an active runtime dir, lease, or lifecycle lock; on every `wmctl`
command (and MCP request invoking `wmctl`), `prune_stale_disposables` deletes
any unreserved, inactive disposable profile idle for >= 2 hours (skipping the
target of an explicit `wmctl delete`), cleans up its data/config/IP/ADB keys/
autostart, and logs notices to `stderr` so JSON `stdout` stays intact. Changed
`wmctl`, `wmruntime.py`, `README.md`, `tests/test_manager.py`.

2026-12-02T11:57:31Z. Added `wmctl delete -f` / `--force` in `b9211af` (local,
not pushed) so manual CLI deletion can also remove stopped, unreserved
non-disposable profiles (including `imported_stock` profiles), their
`/var/lib/waydroid-manager/<uid>/<instance>` state directory via new
`wmctl-helper` operation `delete-instance` (`wmruntime.delete_instance_state` /
`remove_instance_state`), their `[profiles.<name>]` entry and IP address in
`profiles.toml` (freeing the IP for new disposable instances), their systemd
user autostart link, and any per-instance generated ADB keypair in
`$XDG_STATE_HOME/waydroid-manager/adb/<instance>{,.pub}`
(`wmruntime.delete_adb_keys`). `--testing-only` (MCP) continues to reject
non-disposable and `--force` deletions, and active reservations or runtimes
remain blocked. Changed `wmctl`, `wmruntime.py`, `README.md`,
`tests/test_manager.py`.

2026-12-01T13:52:35Z. Reviewed the dashboard (`wmui.py`, `wmui.html`) and fixed it in
`89ecee8` (local, not pushed). `running_instance` now asks the recorded port for a
token-authenticated `/api/ping` instead of trusting the state file's PID, so a stale
`ui.json` (SIGKILL, crash, closed terminal) with a reused PID no longer blocks `wmctl ui`.
SIGHUP now cleans up like SIGTERM, and `status_loop` survives any exception. HTML output
escaping was checked and needed no change.

2026-12-01T12:48:53Z. Added the `wmctl ui` dashboard in `9247d37` (pushed). New `wmui.py`
(stdlib HTTP server on 127.0.0.1, per-launch token + Host check, CSP; jobs
run `wmctl` subprocesses; stats from unit cgroup cpu/memory/io/pids and the
bridge FDB-matched veth for network; history 90 x 2 s), `wmui.html`
(single-file UI, light/dark, live screencap previews, drawer tabs Overview/
Display & audio/Shell/Logs/Profile, `#/profile/NAME/TAB` and `?theme=`
links), `wmui.svg`. `wmctl ui [--browser|--no-open] [--port] [--idle-exit]`.
`wmctl adb PROFILE <cmd>` now runs `adb connect` first. Installer ships the
UI files plus `/usr/share/applications/io.github.afzlwtu2.WaydroidManager.desktop`
and icon. README has a Dashboard section with `docs/screenshots/*`.
Decision logged in DECISSIONS.md (unattended: web UI over GTK).

2026-12-01T12:22:52Z. Removed the passwordless-sudo requirement in `8a47b05` (pushed to
origin/main). All root work now goes through root-owned `wmctl-helper`
(`wmruntime.helper_main`: caller from SUDO_UID/PKEXEC_UID, ops start/stop/
logs/exec/delete-disposable/import-stock/install-agent-guard, validated
start JSON via `validate_start_request`). `wmruntime.escalation_modes`
order: sudo rule -> polkit rule -> interactive sudo -> pkexec. `install.sh`
is now a `curl | bash` installer (distro deps, Waydroid/Magisk checks with
optional waydroid_script, root-owned `/opt/waydroid-manager`,
`/usr/local/bin/wmctl`, `waydroid-manager` group, scoped sudoers + polkit
rule, `--uninstall`). Config defaults: `WMCTL_CONFIG` > checkout
`profiles.toml` > `~/.config/waydroid-manager/profiles.toml` seeded from new
`profiles.example.toml`. README updated (phone/tablet examples, privileges).

2026-12-01T12:10:10Z. Published the repo publicly at
https://github.com/afzlwtu-2/waydroid-manager (remote `origin`, branch `main`,
19 topics, description set) in `51aef66`. Added `wmctl enable|disable PROFILE
[--now]` (user `wmctl@.service` template; headless -> `default.target.wants`,
windowed -> `graphical-session.target.wants`; rename/delete keep links;
`status` shows autostart), `install.sh` (prereq checks, `~/.local/bin/wmctl`
link, `wmctl doctor`), and a rewritten SEO README (install order: official
Waydroid, waydroid_script Magisk, wmctl). Changed `wmctl`, `install.sh`,
`README.md`, `tests/test_manager.py`. No repo LICENSE was added.

2026-11-26T07:58:00Z. Enforced agent identification and automatic cleanup for
MCP-spawned Waydroid profiles. Changed `wmlease.py`, `wmctl`, `wm-mcp.py`,
`README.md`, `AGENTS.md`, and `tests/test_manager.py`. `wmctl mcp` and
`wm-mcp.py` now require `--testing AGENT` (or `--profile PROFILE`) and reject
unnamed servers; `wmlease.agent_prefix` validates and normalizes the agent
name to `<agent>-`; `waydroid_add_profile` and `waydroid_rename_profile`
enforce the `<agent>-` profile prefix (and require `testing=true`,
`disposable=true` on add); and session-created disposable profiles are
automatically stopped and deleted on `waydroid_release` and MCP server exit
(while keeping `waydroid_delete_profile` idempotent if already auto-deleted).
28/28 tests passed via `uv run --with "mcp>=2.3,<3" python3 -m unittest discover -s tests -v`;
`py_compile`, `git diff --check`, and unnamed `wm-mcp.py` CLI rejection passed.
Pre-existing running `db-update-a` and `db-update-b` (`in use (codex)`) and
stopped `rok-v69` were left untouched per user choice.

2026-11-25T06:45:00Z. Blocked Windows/Meta keys on Waydroid's `wayland_keyboard`
input device in `98502b7` so WM `Meta+<key>` workspace switches (COSMIC/Hyprland)
do not leak Meta into focused Waydroid instances and trigger Google Assistant.
Added `stage_wayland_keylayout` in `wmandroid.py`, bind-mounted
`system/usr/keylayout/wayland_keyboard.kl` (`0644`, `bind,ro,create=file`) in
`wmruntime.py` `write_container_config`, updated `README.md`, and added
`test_write_container_config_strips_meta_keys_for_wayland_keyboard` in
`tests/test_manager.py`. 27/27 tests passed via `uv run --with "mcp>=2.3,<3" python3 -m unittest discover -s tests -v`;
`py_compile` and `git diff --check` passed. Verified live on disposable
headless profile `meta-fix-test` (subsequently released and deleted): confirmed
reproduction of `AssistLayer` launch on `KEY_LEFTMETA` (125) before the fix,
then confirmed `dumpsys input` loaded `/system/usr/keylayout/wayland_keyboard.kl`,
no Assistant launch occurred for `KEY_LEFTMETA` (125) / `KEY_RIGHTMETA` (126),
and `MetaState` remained `0x0`. Pre-existing running `agent-1` (`wma`) and
`agent-2` (`wmb`) (`in use (codex)`) were not restarted.

2026-11-24T18:26:00Z. Auto-trusted host ADB public keys for windowed profiles as
well as headless profiles. Changed `wmctl`, `wmruntime.py`, `README.md`, and
`tests/test_manager.py`. Removed the `if profile.headless` restriction so
`wmctl` passes `runtime.default_adb_key(backend, required=profile.headless)` on
every boot, `write_container_config` sets `adb_keys` to `0644` for Android's
`system` / `shell` readers, and `start_adb_server` includes `HOME` in its
environment. 26/26 tests passed via `uv run --with "mcp>=2.3,<3" python3 -m unittest discover -s tests -v`;
24/24 passed with 2 MCP tests skipped under system `python3`. `py_compile` and
`git diff --check` passed. Existing running `wma` and `wmb` windowed instances
had been launched prior to this fix without `/adb_keys` and must be restarted
to receive the bind-mounted key.

2026-11-24T18:15:00Z. Allowed up to 5 concurrent testing sessions per MCP
client. Changed `wm-mcp.py`, `README.md`, and `tests/test_manager.py`. Replaced
the single `reservation` slot and global `gate` lock with per-profile locks,
a `reservations` map capped at `MAX_TESTING_SESSIONS = 5`, parallel claiming
and releasing, and optional `profile` targeting on `waydroid_release`.
23/23 host and MCP tests passed via `uv run --with "mcp>=2.3,<3" python3 -m unittest discover -s tests -v`
(using mocked `wmctl` subprocesses and real `wmlease` locks); 21/21 passed
with 2 MCP tests skipped under system `python3` without `mcp`. `py_compile` and
`git diff --check` passed. No live Android containers were booted; already-running
MCP server processes must reload to pick up the updated `wm-mcp.py`.

2026-11-24T16:54:09Z. Verified two-way ICMP from Android shells and apps on
headless disposable MCP guests at 192.168.233.4 and 192.168.233.5. Each direction
returned 3/3 replies from ADB shell UID 2000 and 3/3 from a probe APK using
an ICMP datagram socket under app UID 10146 with INTERNET permission.
Released and deleted both profiles, their runtime memberships and data.
Removed the temporary APK, signing key and config. ROK, shared-network and
stock service identities stayed the same. No code changes or pending work.

2026-11-24T16:47:25Z. Removed the local `rok-v69-retired` profile from
`profiles.toml` and permanently deleted `/var/lib/waydroid-manager/1000/wmbab3`.
Verified the runtime and network membership were absent and the active
`rok` and stopped `rok-v69` retained their own data. The removed table was
local-only. No code changes, remaining jobs, or pending gates.

2026-11-24T16:45:59Z. Completed shared subnet in `79aee67`.
Changed `wmruntime.py`, `wmctl`, `profiles.toml`, `tests/test_manager.py`
and `README.md`. All five local managed profiles now use 192.168.233.0/24.
The shared systemd network owns the bridge, DHCP, gateway and firewall until
its last member stops. The two pre-existing local ROK variant entries remain
outside Git with their new .13 and .14 addresses.

21 host tests, Python compilation, doctor and whitespace checks passed.
A headless pilot verified Android boot, resolution, gateway ping, HTTPS, and
last-member bridge and firewall cleanup alongside the original managed window.
The first pilot exposed an argv type error that was fixed and retested.
After migrating ROK, tested it and two MCP-owned disposable guests at .4/.5
on the final subnet. All six directions passed ICMP and TCP payload delivery.
Restarted the second guest and verified Android SettingsProvider persistence and
peer connectivity. A duplicate-IP boot was rejected and cleaned up. Released
and deleted every test guest and verified the shared network and ROK stayed up.

2026-11-24T13:35:39.134010+00:00. Completed Play Protect request in `ee2a92b`.
Changed `wmandroid.py`, `wmruntime.py`, `README.md`, and `tests/test_manager.py`.
Every managed startup disables and reads back package_verifier_enable,
verifier_verify_adb_installs and upload_apk_enable (all 0), retrying initial
Google defaults for up to 12 seconds. Applied and verified all four persistent
profiles: agent-1, agent-2, rok and rok-v69. Running agent-1/rok PIDs stayed
58073/50736. Agent-2 and rok-v69 returned to their originally stopped state.
20 host tests and diff whitespace checks passed. Disposable profile UI showed
Scan apps with Play Protect and Improve harmful app detection both unchecked.
First prototype boot hit a Google-default overwrite (fixed by retry); a later
fresh boot passed verification but hit the existing Magisk manager startup
race. Retry boot succeeded with all three settings 0. Disposable profiles,
data and leases removed. No jobs or pending gates for this request. Existing
AGENTS.md, profiles.toml and PROGRESS.md changes remain uncommitted.

2026-11-24T13:00:00Z. Completed status display/audio request in `85bc614`.
Changed `wmctl`, `wmandroid.py`, `tests/test_manager.py`, and `README.md`.
Text and JSON status now read live default-display size/rotation and Media
volume/mute, with labeled fallback sizes and unavailable audio. All 18 host
tests passed; `git diff --check` passed. Read-only live status verified agent-1
480x1048 portrait and rok 1280x720 landscape, both at 33%. No Android state
changes or test jobs. Existing AGENTS.md, profiles.toml and PROGRESS.md edits
were preserved outside the commit. No pending gates.

2026-11-24 UTC. Commit `1ad67e9` adds named creation and rename through
the CLI and MCP. The imported ROK profile is now named `rok`.

## Goal

Keep the ROK instance and its native window intact while giving agents
named, independently reserved headless test profiles.

## Verification

- 2026-12-02T12:03:42Z. `uv run --with "mcp>=2.3,<3" python3 -m unittest discover -s tests -v`: 43/43 passed (new `test_idle_disposable_is_auto_deleted_after_two_hours_on_next_wmctl_command`, `test_active_or_reserved_disposable_refreshes_idle_timer_and_is_not_deleted`, `test_explicit_delete_on_stale_disposable_succeeds_without_double_delete`, and `test_mcp_request_auto_deletes_idle_disposable_after_two_hours`). `py_compile` and `git diff --check` passed. No live Android container was booted.

- 2026-12-02T11:57:31Z. `uv run --with "mcp>=2.3,<3" python3 -m unittest discover -s tests -v`: 39/39 passed (new `test_force_delete_removes_persistent_profile_data_ip_and_adb_keys_for_new_disposable`, `test_force_delete_rejects_testing_only_active_leases_and_active_runtimes`, and `test_helper_delete_instance_removes_persistent_state_and_rejects_unsafe_targets` using mocked `wmruntime.delete_instance_state`, real temp TOML/ADB/autostart files, and mocked root `helper_main` on a temp directory). `py_compile`, `wmctl delete --help`, and `git diff --check` passed. No live persistent profile was deleted on disk and no live Android container was booted.

- 2026-12-01T13:52:35Z. 36/36 unit tests (the server test now covers live, wrong-token, closed-port and other-config state files). Real `wmctl ui --no-open` with an isolated `XDG_STATE_HOME`: a state file naming a live unrelated PID and a dead URL was ignored and a new server started; a second launch reused it; SIGHUP exited and removed `ui.json`. No Android profile was booted.

- 2026-12-01T12:48:53Z. 36/36 unit tests (new `DashboardTests`: argv mapping and validation, cgroup/FDB parsing, token/Host guard over real HTTP). Live via MCP disposables (`claude-ui`, `claude-demo-a/b`, all released and deleted): `/api/state` returned cgroup stats (memory, CPU, PIDs, veth-matched network), screenshot PNG, `adb shell` with `su` and ping, journal logs, a volume job, and a UI-driven restart to 1280x720 landscape at volume 20 that Android reported back. Autostart enable/disable through the UI created and removed the link; the test-created `~/.config/systemd/user/wmctl@.service` was removed and the user manager reloaded. Rendered in headless Chromium (light, dark, 390 px). Isolated installer run: UI files, valid desktop entry, icon, clean uninstall. Not run: `attach`/scrcpy from the UI (would open a window on the user's workspace) and the Chromium `--app` window.

- 2026-12-01T12:22:52Z. 33/33 unit tests passed (4 new `HelperTests`). Live via MCP disposable `claude-helper` (wd5548) through the dev-checkout helper with `sudo -n`: boot, `su -c id -u`=0, ping 1.1.1.1 2/2, `wmctl status/shell/logs/doctor`, then release stopped and deleted it; no `wmctl-*` units or `wmbr*` bridges remained. Installer run for real inside `sudo unshare -m` with overlays on /etc and /usr and tmpfs /opt, from the checkout and via `curl | bash` from GitHub at `8a47b05`: root-owned files, sudoers validated, `sudo -n -l` allowed the helper, config seeded, `--uninstall` clean; host /opt and groups unchanged. Not exercised: a boot from the /opt install, the live polkit path, and package installation on non-Arch distros.

- 2026-12-01T12:10:10Z. `uv run --with "mcp>=2.3,<3" python3 -m unittest discover -s tests`: 29/29 passed (new `test_enable_and_disable_manage_systemd_user_autostart` with a stub `systemctl`). `systemd-analyze --user verify` passed on a generated unit in a temp dir. `install.sh` ran end to end with a throwaway `$HOME` (only the missing temp ADB key blocked). No real autostart was enabled and no Android profile was booted.

- 2026-11-26T07:58:00Z. `uv run --with "mcp>=2.3,<3" python3 -m unittest discover -s tests -v`: 28/28 passed (including `test_mcp_requires_agent_name_and_prefix_and_auto_cleans_disposables` using mocked `wmctl` subprocesses and real `wmlease` locks, plus `wmctl mcp` CLI rejection checks). `py_compile`, `git diff --check`, and `! uv run --script wm-mcp.py profiles.toml` passed.

- 2026-11-25T06:45:00Z. `uv run --with "mcp>=2.3,<3" python3 -m unittest discover -s tests -v`: 27/27 passed (including `test_write_container_config_strips_meta_keys_for_wayland_keyboard`). `py_compile` and `git diff --check` passed. Live test on disposable profile `meta-fix-test` confirmed `wayland_keyboard` loads `/system/usr/keylayout/wayland_keyboard.kl`, `KEY_LEFTMETA` (125) and `KEY_RIGHTMETA` (126) keep `MetaState: 0x0` without triggering Google Assistant, and the disposable profile was released and deleted.

- 2026-11-24T18:26:00Z. `uv run --with "mcp>=2.3,<3" python3 -m unittest discover -s tests -v`: 26/26 passed (including 3 new `AdbKeyTests` verifying windowed `start_profile` auto-resolves `default_adb_key`, `required=False` fallback when `adb` is missing, `adb_keys` `0o644` mode + `/adb_keys` bind mount, and `HOME` in `start_adb_server`). `python3 -m unittest discover -s tests -v`: 24 passed, 2 skipped. `py_compile` and `git diff --check` passed.

- 2026-11-24T18:15:00Z. `uv run --with "mcp>=2.3,<3" python3 -m unittest discover -s tests -v`: 23/23 passed (including 2 new `McpTests` verifying up to 5 concurrent reservations, parallel claiming/execution, 6th-claim blocking, selective vs bulk `waydroid_release`, failed-boot lock cleanup, and `lifespan` cleanup using mocked `wmctl` subprocesses and real `wmlease` locks). `python3 -m unittest discover -s tests -v`: 21 passed, 2 skipped (`mcp` requires `uv`). `py_compile` and `git diff --check` passed.

- 2026-11-24T12:54:33Z. Disposable named profiles shipped in `6ec64f7`. CLI supports `add --disposable` and `delete`; MCP instructions describe add, claim by name, release, and explicit deletion. A separate host state path and lease/lifecycle checks protect persistent and active profiles. Host checks passed 15/15. A fresh MCP client discovered the workflow and booted, wrote guest data, released, and deleted one disposable profile. Verified its runtime, bridge, data and config entry were gone. The three persistent profiles rejected deletion and kept their original systemd identities. The unrelated `rok-v69` config and Agy runtimes were preserved.

- 2026-11-24T12:43:22Z. On-demand cost review. Exclusive Btrfs data: agent-1 1.78 GiB and agent-2 3.13 GiB. A fresh 480×1048 headless profile in a temporary config took 0.16 s to register, 17.91 s to become service-ready, 8.45 s to stop, and 0.21 s to delete 56.8 MiB of exclusive data. Peak cgroup RAM was 3.5 GiB. Timed boot and stop from journal after the local MCP client misread the claim reply. Its first attempt failed before boot on timeout type. Both temporary profiles were cleaned. No app provisioning timed. Existing profile configs and ROK PID were preserved. Deletion workflow remains a proposal.

- 2026-11-24T12:36:35Z. Magisk startup checks the manager activity and replaces the same-package stub with the bundled full app (`b96fe88`). `agent-1` was upgraded live and `rok` already had the full app. A fresh `agent-2` boot resolved the full manager (26301). A disposable Android app (UID 10146) showed the Superuser Request and got `su -c id -u` = 0 after Grant. Play Protect rejected the first probe APK at target 32. Target 36 passed normal installation. UI automation missed the timed dialog, so the successful run used the observed Grant button. Removed the test APK, its Magisk rule and scratch files. Host tests passed 12/12.

- 2026-11-24T12:24:24Z. Intel profiles select Skia OpenGL for Android UI (`03e077f`). The Vulkan driver and ANV options remain configured for apps. The previous `agent-1` launcher repeatedly aborted in `VulkanManager::initialize()`. On `agent-2` under MCP and on `agent-1` after the requested restart, the launcher reported `HAS_DRAWN` and the crash buffer was empty. The bounded `wmctl attach agent-1` received a 480×1048 scrcpy stream. Manager host tests passed 10/10 with zero skipped or failed.

- Audio controls now set and read the profile's Android Media level. Ten host tests passed. A disposable headless profile verified muted startup, live mute and volume, Android readback in both directions, MCP claim and restart with a level, and reservation enforcement. The test profile, bridge and state were removed; ROK kept the same runtime and Media level.

- Nine unit tests passed. Renaming preserves backend identity, data path,
  ADB target, profile order, and unrelated TOML content. A duplicate name
  leaves the original config intact.
- Aliased `wmctl create` to `add` and added `wmctl rename OLD NEW`.
  ROK remained active during its rename on the same systemd and Android
  init PIDs at `192.168.233.10:5555`.
- The testing MCP registered and renamed a disposable profile, then
  claimed and booted it by its new name at 640×960. An active reservation
  blocked a second rename. A testing MCP client could not rename ROK.
- The native attach fix, headless layouts, work-area sizing, and shared
  agent MCP registrations remain in place. Hardware MediaCodec is pending.

## Runtime ownership

No Waydroid sessions, leases, UI servers, autostart units or background jobs
are owned by this handoff. Pre-existing uncommitted edits in `AGENTS.md`,
`PROGRESS.md` and local-only `profiles.toml` entries (`rok-v69-2`, `rok-v69-3`)
remain outside the commits.

## Next step

Optionally choose a LICENSE for the public repo. Reload long-lived MCP server
processes (`wm-mcp.py`) if any older ones are still running.
