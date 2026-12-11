# Waydroid Manager

The user's current request takes precedence.

## Runtime ownership

- The existing personal Waydroid session is outside manager control. Preserve
  its Android data, images, network, desktop window and installed tooling.
- Shared system and vendor images are read-only. Each test profile owns its
  writable overlay, data directory, Binder devices, D-Bus names, bridge and
  firewall state, Wayland output, and debugging endpoints. Runtime state and
  test saves stay outside Git. Use unique test saves and explicit device
  targeting.
- For a fresh instance, call `waydroid_add_profile` with your `<agent>-<task>`
  name and `disposable: true`, then claim that name. Release it (which
  auto-stops and deletes session-created disposable profiles) or call
  `waydroid_delete_profile` when done. Keep `agent-1`, `agent-2`, and `main`
  (the imported personal profile, formerly `rok`) as persistent profiles.
- Start with one disposable profile and verify boot, resolution, networking and
  isolated cleanup alongside the personal window. Add the second profile after
  that check. Verify three-way operation, restart, failure cleanup and app state
  persistence before claiming the goal.
- Use bounded tests and snapshot the relevant host/container identities across
  startup and cleanup. Record what actually ran. Keep source inspection,
  simulated checks, Android boot and rendered app checks distinct.
