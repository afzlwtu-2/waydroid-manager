# Waydroid Manager

Read this file and the project handoff at session start. The goal and current
acceptance criteria live in PROGRESS.md. The user's current request takes
precedence.

## Session ownership

1. Run `./agent-session inspect` before editing or starting any runtime work.
   If it returns `null`, read PROGRESS.md and run `./agent-session claim`. This
   creates the private, Git-ignored `.agent-session-lock`.
2. If there is an owner, use the recorded chat ID or path to recover that
   session. Resume it directly when possible. Otherwise, read its handoff and
   the relevant tail of its chat, check its runtime and Git state, and establish
   that the owner is inactive. Run `./agent-session claim --resume PREVIOUS_ID`
   to replace that exact owner. The new lock records the previous chat pointer.
   Leave live or unresolved ownership in place.
3. Codex claims use the current thread ID and local transcript automatically.
   Other agents provide `--agent-name`, `--session-id`, and `--chat-path`.
   Provide `--agent-id` if agent and chat IDs differ. A chat URL is acceptable
   for clients without local transcripts. Keep lock contents private.
4. Clean up or explicitly hand off owned runtime resources before finishing.
   Write a fresh PROGRESS.md draft with actual verification, runtime ownership,
   open work, and the next executable step. Run
   `./agent-session finish PATH_TO_DRAFT` as the lock owner. The tool saves the
   handoff atomically before removing the lock. Other agents pass their
   `--session-id` when finishing. Leave the lock in place during an
   interrupted handoff. Never remove it manually as part of a normal handoff.

## Runtime ownership

- The existing personal Waydroid session is outside manager control. Preserve
  its Android data, images, network, desktop window and installed tooling.
- Shared system and vendor images are read-only. Each test profile owns its
  writable overlay, data directory, Binder devices, D-Bus names, bridge and
  firewall state, Wayland output, and debugging endpoints. Runtime state and
  test saves stay outside Git. Use unique test saves and explicit device
  targeting.
- For a fresh instance, call `waydroid_add_profile` with your task's name and
  `disposable: true`, then claim that name. Release it and call
  `waydroid_delete_profile` when done. Keep `agent-1`, `agent-2`, and `rok` as
  persistent profiles.
- Start with one disposable profile and verify boot, resolution, networking and
  isolated cleanup alongside the personal window. Add the second profile after
  that check. Verify three-way operation, restart, failure cleanup and app state
  persistence before claiming the goal.
- Use bounded tests and snapshot the relevant host/container identities across
  startup and cleanup. Record what actually ran. Keep source inspection,
  simulated checks, Android boot and rendered app checks distinct.
