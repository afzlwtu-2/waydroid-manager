# Decisions

- 2026-11-24T06:45:41Z. Should verification wait for a personal Waydroid
  window? Options were to ask the user to launch it or finish the two-profile
  tests with the stock session stopped. In unattended mode, continue the
  two-profile tests. The personal session is outside manager control.

- 2026-12-01T12:25:56Z. Which technology for the Waydroid Manager GUI? Options were a
  GTK4/libadwaita app (PyGObject), or a local web UI served by `wmctl ui` (Python stdlib, no
  extra packages) opened in a browser or a Chromium `--app` window. Mode was unattended, so I chose
  the local web UI. It adds no dependencies on any distro, can show live screenshots and charts,
  and can be checked in headless Chromium without opening windows on the user's tiled COSMIC
  workspaces. The server binds 127.0.0.1 only and requires a per-launch token.

- 2026-12-11T00:45Z. How to give `rok` 192.168.233.1 when .1-.3 held the bridge, the slirp
  gateway and its DNS (slirp4netns fixes the last two at network+2 and +3)? Options: move only
  the bridge to .254 (profiles .1 and .4 up), or give an odd /24 a /23 link with the
  infrastructure in the even /24 below. Mode was unattended (`~/.agent-mode`). I chose the /23
  link: every address .1-.254 is usable, so new profiles really count up by one from rok.
  Even /24s keep the old layout. Profiles already on the old /24 bridge keep it until it
  empties, so no running session was interrupted.
- 2026-12-11T00:45Z. Does "increment by one" mean lowest free address or counting up? Mode
  was unattended. I chose counting up from the last address handed out, wrapping to the
  lowest free after .254. A just-deleted profile's address then isn't handed to the next
  one, so stale ADB connections in other sessions can't reach a different device.
  (Superseded 2026-12-14T16:02:43Z by owner request: reuse freed IPs instead of incrementing
  up toward .99.)
- 2026-12-11T00:50Z. How should a failed boot be retried? Options were retrying inside
  `wmctl start` or in the MCP claim. Mode was unattended. I chose the MCP claim, once, and only
  when the systemd unit failed ("Job for ..."). Agents already recovered this way by hand,
  and CLI users still see the first failure with its journal reason.
- 2026-12-14T16:09:07Z. Which tag should be used for the first GitHub release of
  `afzlwtu-2/waydroid-manager`? Options were `v0.1.0` (recommended), `v1.0.0`, or `v2026.12.14`.
  After 2 minutes without a reply in attended mode, Covey chose the recommended default `v0.1.0`
  as the first semantic version tag for the repository.
