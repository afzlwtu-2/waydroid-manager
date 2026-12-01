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
