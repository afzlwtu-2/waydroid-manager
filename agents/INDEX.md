# Waydroid Manager index

Runs isolated Waydroid (LXC) Android profiles side by side, with a CLI, an MCP server and a
local web dashboard. Python 3, stdlib except `mcp` for the MCP server (run through `uv`).

## Entry points

| Path | Role |
| --- | --- |
| `wmctl` | CLI: `plan`, `doctor`, `status [--json] [--brief]`, `start/stop/restart/logs`, `add/create/import-stock/rename/delete`, `adb/shell/attach`, `volume`, `enable/disable`, `ui`, `mcp`. Config is `profiles.toml` (untracked) or `--config`/`WMCTL_CONFIG` |
| `wm-mcp.py` | MCP server (`wmctl mcp --testing AGENT` or `--profile NAME`): `waydroid_profiles`, `waydroid_add_profile`, `waydroid_claim`, `waydroid_release`, `waydroid_profile_action`, `waydroid_volume`, `waydroid_rename_profile`, `waydroid_delete_profile`, `android_shell`, `android_screenshot`, `android_install_apk` |
| `wmctl-helper` | Root half, run through sudo/pkexec; calls `wmruntime.helper_main` |
| `wmui.py`, `wmui.html`, `wmui.svg` | `wmctl ui` dashboard (127.0.0.1, token) |
| `install.sh` | `curl \| bash` installer |
| `agent-session`, `waydroid-agent` | Agent handoff helpers |

## Modules

- Persistent profiles: `main` (imported personal profile, formerly `rok`, 192.168.233.1).
- `wmctl`: `Profile` (plan, `network`, `networks`), `load_profiles` (validation), `allocate_address` and `remember_address` (counting-up addresses), `new_profile`, `_delete_profile`, `prune_stale_disposables`, `boot_images`, `image_edition`, `latest_waydroid` (OTA check), `android_details`, `sample_usage`, `start_profile`, status in `main`.
- `wmruntime.py`: `Instance`, `Network` (link, host, gateway, DNS), `link_network`, `guest_address_error`, `start`/`launch` (systemd-run), `failure_reason`, `join_network`/`leave_network`/`start_network` (bridge, dnsmasq, slirp4netns, nftables), `serve` and `wait_for_boot` (`boot_diagnostics`), `helper_main`, escalation, disposable idle timers, ADB keys, stock import.
- `wmandroid.py`: guest-side Android settings: Magisk (`configure_root`), Google services, Play Protect, heads-up, keyboards, display and media state, `android_info` and `android_version_for`, headless gamescope.
- `wmlease.py`: per-instance flock reservations and lifecycle locks in `/run/user/UID/waydroid-manager/`.
- `wmworkarea.py`: COSMIC work-area height.

## Data and state

- `profiles.toml` ([images] directory/vanilla_directory, [network] subnet, [profiles.NAME]); see `profiles.example.toml`.
- Root: `/var/lib/waydroid-manager/UID/[disposable/]INSTANCE`, units `wmctl-UID-INSTANCE.service`, network `wmctl-network-UID-<link>[-23].service`, runtime `/run/<unit>`.
- User: `$XDG_STATE_HOME/waydroid-manager/` (`adb/`, `disposable-idle/`, `last-address-*`, `android-info/`, `ota-*.json`).

## Tests

`tests/test_manager.py` with `tests/profiles.fixture.toml`. Run `uv run --with 'mcp>=2.3,<3' python -m unittest tests.test_manager` (MCP tests skip without `mcp`).
