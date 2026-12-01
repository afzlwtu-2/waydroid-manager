"""Local web dashboard for Waydroid Manager, served by `wmctl ui`.

The server binds to 127.0.0.1, accepts only a per-launch token and a local Host
header, and runs every action through the `wmctl` CLI. Resource usage comes from
each profile's systemd cgroup and its bridge port, which the desktop user can read
without privileges.
"""

from collections import deque
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
import uuid

ROOT = Path(__file__).resolve().parent
WMCTL = ROOT / "wmctl"
PAGE = ROOT / "wmui.html"
ICON = ROOT / "wmui.svg"
PROFILE = re.compile(r"[a-z][a-z0-9-]{0,31}")
SAMPLE_SECONDS = 2
HISTORY = 90
STATUS_SECONDS = 5
IDLE_EXIT = 900
APP_BROWSERS = ("chromium", "chromium-browser", "google-chrome-stable", "google-chrome", "brave",
                "brave-browser", "microsoft-edge-stable", "vivaldi-stable")


def state_file():
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local/state")
    return Path(base) / "waydroid-manager" / "ui.json"


def display_path(path):
    home = str(Path.home())
    text = str(path)
    return "~" + text[len(home):] if text == home or text.startswith(home + "/") else text


def guest_mac(address):
    ip = ipaddress.ip_interface(address).ip
    return "02:00:" + ip.packed.hex(":")


def read_int(path):
    try:
        return int(Path(path).read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def read_cgroup(group):
    """Return cumulative counters for a cgroup v2 directory, or None when it's gone."""
    base = Path("/sys/fs/cgroup") / group.lstrip("/")
    try:
        cpu = dict(line.split() for line in (base / "cpu.stat").read_text().splitlines())
    except (OSError, ValueError):
        return None
    read = written = 0
    try:
        for line in (base / "io.stat").read_text().splitlines():
            for field in line.split()[1:]:
                key, _, value = field.partition("=")
                if key == "rbytes":
                    read += int(value)
                elif key == "wbytes":
                    written += int(value)
    except (OSError, ValueError):
        pass
    return {"cpu_usec": int(cpu.get("usage_usec", 0)), "memory": read_int(base / "memory.current"),
            "memory_peak": read_int(base / "memory.peak"), "pids": read_int(base / "pids.current"),
            "io_read": read, "io_write": written}


def unit_properties(units):
    """Map unit name -> {ControlGroup, ActiveEnterTimestampMonotonic} with one systemctl call."""
    if not units:
        return {}
    try:
        text = subprocess.run(["systemctl", "show", *units, "--property=Id",
                               "--property=ControlGroup", "--property=ActiveEnterTimestampMonotonic"],
                              capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    result = {}
    for block in text.strip().split("\n\n"):
        values = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        if values.get("Id"):
            result[values["Id"]] = values
    return result


def bridge_ports(bridges):
    """Map guest MAC -> host bridge port, learned from each bridge's forwarding table."""
    ports = {}
    if not shutil.which("bridge"):
        return ports
    for bridge in bridges:
        if not (Path("/sys/class/net") / bridge).exists():
            continue
        try:
            entries = json.loads(subprocess.run(["bridge", "-j", "fdb", "show", "br", bridge],
                                                capture_output=True, text=True, timeout=3).stdout or "[]")
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
        for entry in entries:
            if entry.get("mac") and entry.get("ifname") and entry["ifname"] != bridge:
                ports[entry["mac"].lower()] = entry["ifname"]
    return ports


def host_summary():
    memory = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, value = line.split(":", 1)
            memory[key] = int(value.split()[0]) * 1024
    except (OSError, ValueError):
        pass
    try:
        load = Path("/proc/loadavg").read_text().split()[:3]
    except OSError:
        load = []
    return {"cpus": os.cpu_count() or 1, "memory_total": memory.get("MemTotal"),
            "memory_available": memory.get("MemAvailable"), "load": [float(value) for value in load]}


class Dashboard:
    def __init__(self, config):
        self.config = config
        self.uid = os.getuid()
        self.token = secrets.token_urlsafe(24)
        self.lock = threading.Lock()
        self.status = []
        self.status_error = None
        self.plan = {}
        self.stats = {}
        self.history = {}
        self.previous = {}
        self.jobs = {}
        self.screens = {}
        self.last_seen = time.monotonic()
        self.refresh_now = threading.Event()
        self.escalation = self.describe_escalation()

    # CLI access ---------------------------------------------------------
    def wmctl(self, *args, timeout=60):
        return subprocess.run([sys.executable, str(WMCTL), "--config", str(self.config), *map(str, args)],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)

    def describe_escalation(self):
        try:
            sys.path.insert(0, str(ROOT))
            import wmruntime
            mode = next(wmruntime.escalation_modes(), None)
        except Exception:  # noqa: BLE001 - informational only
            mode = None
        if mode is None:
            return {"mode": "unavailable", "passwordless": False}
        return {"mode": mode[1], "passwordless": "no password" in mode[1] or mode[1] == "polkit rule"}

    def refresh_status(self):
        result = self.wmctl("status", "--json", timeout=90)
        plan = self.wmctl("plan", timeout=30)
        with self.lock:
            if result.returncode == 0:
                self.status = json.loads(result.stdout or "[]")
                self.status_error = None
            else:
                self.status_error = (result.stderr or result.stdout).strip()
            if plan.returncode == 0:
                self.plan = {entry["profile"]: entry for entry in json.loads(plan.stdout or "[]")}

    def status_loop(self):
        while True:
            if time.monotonic() - self.last_seen < 60 or not self.status:
                try:
                    self.refresh_status()
                except Exception as error:  # noqa: BLE001 - keep refreshing after unexpected output
                    with self.lock:
                        self.status_error = str(error) or type(error).__name__
            self.refresh_now.wait(STATUS_SECONDS)
            self.refresh_now.clear()

    # Resource sampling --------------------------------------------------
    def unit(self, entry):
        return f"wmctl-{self.uid}-{entry['instance']}.service"

    def sample(self):
        with self.lock:
            profiles = [(entry["profile"], entry) for entry in self.status]
            plan = dict(self.plan)
        units = {name: self.unit(entry) for name, entry in profiles if entry.get("state") != "inactive"}
        properties = unit_properties(list(units.values()))
        ports = bridge_ports({plan[name]["bridge"] for name in units if name in plan})
        now = time.monotonic()
        stats = {}
        for name, unit in units.items():
            values = properties.get(unit, {})
            counters = read_cgroup(values.get("ControlGroup", "")) if values.get("ControlGroup") else None
            if counters is None:
                continue
            address = plan.get(name, {}).get("address")
            port = ports.get(guest_mac(address)) if address else None
            if port:
                # The host port receives what the guest sends.
                counters["net_tx"] = read_int(f"/sys/class/net/{port}/statistics/rx_bytes")
                counters["net_rx"] = read_int(f"/sys/class/net/{port}/statistics/tx_bytes")
            started = int(values.get("ActiveEnterTimestampMonotonic") or 0)
            previous = self.previous.get(name)
            rates = {}
            if previous and now > previous[0]:
                elapsed = now - previous[0]
                old = previous[1]
                rates["cpu_cores"] = max(0.0, (counters["cpu_usec"] - old["cpu_usec"]) / 1e6 / elapsed)
                for key in ("io_read", "io_write", "net_rx", "net_tx"):
                    if counters.get(key) is not None and old.get(key) is not None:
                        rates[key + "_rate"] = max(0.0, (counters[key] - old[key]) / elapsed)
            self.previous[name] = (now, counters)
            entry = {**counters, **rates, "port": port,
                     "uptime": max(0, int(now - started / 1e6)) if started else None}
            stats[name] = entry
            history = self.history.setdefault(name, deque(maxlen=HISTORY))
            history.append({"t": round(time.time(), 1), "cpu": round(rates.get("cpu_cores", 0.0), 4),
                            "mem": counters.get("memory") or 0,
                            "rx": round(rates.get("net_rx_rate", 0.0)), "tx": round(rates.get("net_tx_rate", 0.0)),
                            "rd": round(rates.get("io_read_rate", 0.0)), "wr": round(rates.get("io_write_rate", 0.0))})
        for name in list(self.previous):
            if name not in stats:
                self.previous.pop(name, None)
        with self.lock:
            self.stats = stats

    def sample_loop(self):
        while True:
            try:
                self.sample()
            except Exception as error:  # noqa: BLE001 - keep sampling after transient errors
                print(f"wmui: sampling failed: {error}", file=sys.stderr)
            time.sleep(SAMPLE_SECONDS)

    # Snapshot -----------------------------------------------------------
    def snapshot(self):
        with self.lock:
            profiles = []
            for entry in self.status:
                name = entry["profile"]
                plan = self.plan.get(name, {})
                profiles.append({**entry,
                                 "address": plan.get("address"), "bridge": plan.get("bridge"),
                                 "data_dir": plan.get("android_data_dir"),
                                 "overlay_dir": plan.get("writable_overlay_dir"),
                                 "imported_stock": plan.get("imported_stock", False),
                                 "configured_headless": plan.get("headless", entry.get("headless")),
                                 "stats": self.stats.get(name),
                                 "history": list(self.history.get(name, ()))})
            jobs = sorted(self.jobs.values(), key=lambda job: job["started"], reverse=True)[:30]
            return {"profiles": profiles, "error": self.status_error, "host": host_summary(),
                    "escalation": self.escalation, "jobs": jobs, "config": display_path(self.config),
                    "time": time.time()}

    # Jobs ---------------------------------------------------------------
    def submit(self, profile, action, argv, timeout=330, detach=False):
        job = {"id": uuid.uuid4().hex[:12], "profile": profile, "action": action, "state": "running",
               "output": "", "started": time.time(), "finished": None}
        with self.lock:
            self.jobs[job["id"]] = job
            for old in sorted(self.jobs.values(), key=lambda item: item["started"])[:-60]:
                self.jobs.pop(old["id"], None)
        threading.Thread(target=self.run_job, args=(job, argv, timeout, detach), daemon=True).start()
        return job

    def run_job(self, job, argv, timeout, detach):
        try:
            if detach:
                # Viewers such as scrcpy keep running after the request returns.
                process = subprocess.Popen([sys.executable, str(WMCTL), "--config", str(self.config), *argv],
                                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                           stderr=subprocess.STDOUT, text=True, start_new_session=True)
                try:
                    output, _ = process.communicate(timeout=4)
                    ok = process.returncode == 0
                except subprocess.TimeoutExpired:
                    output, ok = "Viewer opened.", True
                    threading.Thread(target=process.communicate, daemon=True).start()
            else:
                result = self.wmctl(*argv, timeout=timeout)
                output = (result.stdout + result.stderr).strip()
                ok = result.returncode == 0
        except (OSError, subprocess.SubprocessError) as error:
            output, ok = str(error), False
        with self.lock:
            job.update(state="done" if ok else "failed", output=output[-4000:], finished=time.time())
        self.refresh_now.set()

    # Actions ------------------------------------------------------------
    def action(self, profile, action, body):
        if action in ("start", "restart"):
            argv = [action, profile]
            mode = body.get("mode")
            if mode in ("headless", "window"):
                argv.append("--" + mode)
            for key in ("width", "height"):
                if body.get(key) not in (None, ""):
                    argv += [f"--{key}", str(bounded(body[key], 0 if key == "height" else 1, 9999))]
            if body.get("orientation") in ("portrait", "landscape"):
                argv += ["--orientation", body["orientation"]]
            if body.get("mute"):
                argv.append("--mute")
            elif body.get("volume") not in (None, ""):
                argv += ["--volume", str(bounded(body["volume"], 0, 100))]
            return self.submit(profile, action, argv)
        if action == "stop":
            return self.submit(profile, action, ["stop", profile], timeout=60)
        if action == "attach":
            return self.submit(profile, action, ["attach", profile], detach=True)
        if action in ("enable", "disable"):
            return self.submit(profile, action, [action, profile, *(["--now"] if body.get("now") else [])])
        if action == "volume":
            argv = ["volume", profile, "--mute"] if body.get("mute") else \
                ["volume", profile, str(bounded(body.get("percent"), 0, 100))]
            return self.submit(profile, action, argv, timeout=30)
        if action == "rename":
            new = str(body.get("new_name", ""))
            if not PROFILE.fullmatch(new):
                raise ValueError("new name must be lowercase letters, digits and dashes")
            return self.submit(profile, action, ["rename", profile, new], timeout=30)
        if action == "delete":
            return self.submit(profile, action, ["delete", profile], timeout=150)
        raise ValueError(f"unknown action {action!r}")

    def add(self, body):
        name = str(body.get("name", ""))
        if not PROFILE.fullmatch(name):
            raise ValueError("name must start with a letter and use lowercase letters, digits and dashes")
        command = "import-stock" if body.get("import_stock") else "add"
        argv = [command, name, "--width", str(bounded(body.get("width", 1280), 1, 9999)),
                "--height", str(bounded(body.get("height", 720), 0, 9999)),
                "--headless" if body.get("headless", True) else "--window"]
        if body.get("address"):
            argv += ["--address", str(body["address"])]
        if body.get("adb_public_key"):
            argv += ["--adb-public-key", str(body["adb_public_key"])]
        if command == "add":
            argv += [flag for flag, key in (("--testing", "testing"), ("--disposable", "disposable"))
                     if body.get(key)]
        return self.submit(name, command, argv, timeout=900 if command == "import-stock" else 30)

    def screenshot(self, profile):
        cached = self.screens.get(profile)
        if cached and time.monotonic() - cached[0] < 2.5:
            return cached[1]
        result = subprocess.run([sys.executable, str(WMCTL), "--config", str(self.config), "adb", profile,
                                 "exec-out", "screencap", "-p"],
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
        data = result.stdout if result.returncode == 0 and result.stdout.startswith(b"\x89PNG") else None
        self.screens[profile] = (time.monotonic(), data)
        return data


def bounded(value, low, high):
    number = int(value)
    if not low <= number <= high:
        raise ValueError(f"expected a number from {low} to {high}")
    return number


class Handler(BaseHTTPRequestHandler):
    server_version = "WaydroidManager"
    dashboard: Dashboard

    def log_message(self, *_args):
        pass

    def allowed_host(self):
        host = self.headers.get("Host", "")
        port = self.server.server_address[1]
        return host in (f"127.0.0.1:{port}", f"localhost:{port}")

    def authorized(self, query=None):
        token = self.headers.get("X-Token") or (query or {}).get("token", [""])[0]
        return secrets.compare_digest(token.encode(), self.dashboard.token.encode())

    def send(self, status, body, content_type="application/json", extra=()):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for key, value in extra:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def guard(self, query=None):
        if not self.allowed_host():
            self.send(421, {"error": "unexpected Host header"})
            return False
        if not self.authorized(query):
            self.send(403, {"error": "open the dashboard with `wmctl ui`"})
            return False
        self.dashboard.last_seen = time.monotonic()
        return True

    def body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > 65536:
            raise ValueError("request too large")
        if length and self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            raise ValueError("expected application/json")
        return json.loads(self.rfile.read(length) or b"{}")

    def do_GET(self):  # noqa: N802 - http.server API
        url = urlparse(self.path)
        query = parse_qs(url.query)
        if url.path == "/":
            if not self.guard(query):
                return
            csp = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                   "img-src 'self' blob: data:; connect-src 'self'; base-uri 'none'; form-action 'none'; "
                   "frame-ancestors 'none'")
            self.send(200, PAGE.read_bytes(), "text/html; charset=utf-8",
                      extra=(("Content-Security-Policy", csp),))
            return
        if url.path == "/icon.svg":
            self.send(200, ICON.read_bytes(), "image/svg+xml")
            return
        if not url.path.startswith("/api/") or not self.guard():
            if not url.path.startswith("/api/"):
                self.send(404, {"error": "not found"})
            return
        parts = url.path.split("/")[2:]
        try:
            if parts == ["ping"]:
                self.send(200, {"ok": True})
            elif parts == ["state"]:
                self.send(200, self.dashboard.snapshot())
            elif parts == ["doctor"]:
                result = self.dashboard.wmctl("doctor", timeout=60)
                checks = [{"ok": line.startswith("[ok]"), "detail": line.split("] ", 1)[-1]}
                          for line in result.stdout.splitlines() if line.startswith("[")]
                self.send(200, {"checks": checks, "error": result.stderr.strip()})
            elif len(parts) == 3 and parts[0] == "profiles" and PROFILE.fullmatch(parts[1]):
                if parts[2] == "logs":
                    result = self.dashboard.wmctl("logs", parts[1], timeout=30)
                    self.send(200, {"text": (result.stdout + result.stderr).strip()})
                elif parts[2] == "screenshot":
                    data = self.dashboard.screenshot(parts[1])
                    if data:
                        self.send(200, data, "image/png")
                    else:
                        self.send(204, b"", "image/png")
                else:
                    self.send(404, {"error": "not found"})
            else:
                self.send(404, {"error": "not found"})
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            self.send(500, {"error": str(error)})

    def do_POST(self):  # noqa: N802 - http.server API
        if not self.guard():
            return
        parts = urlparse(self.path).path.split("/")[2:]
        try:
            body = self.body()
            if parts == ["profiles"]:
                self.send(202, self.dashboard.add(body))
            elif len(parts) == 3 and parts[0] == "profiles" and PROFILE.fullmatch(parts[1]):
                if parts[2] == "shell":
                    command = str(body.get("command", "")).strip()
                    if not command or len(command) > 4000:
                        raise ValueError("enter a shell command")
                    result = self.dashboard.wmctl("adb", parts[1], "shell", command, timeout=30)
                    self.send(200, {"output": (result.stdout + result.stderr).rstrip(),
                                    "status": result.returncode})
                else:
                    self.send(202, self.dashboard.action(parts[1], parts[2], body))
            elif parts == ["refresh"]:
                self.dashboard.refresh_now.set()
                self.send(200, {"ok": True})
            else:
                self.send(404, {"error": "not found"})
        except (OSError, ValueError, TypeError, subprocess.SubprocessError) as error:
            self.send(400, {"error": str(error)})


def open_window(url, mode):
    if mode == "none":
        return
    if mode == "app":
        for name in APP_BROWSERS:
            browser = shutil.which(name)
            if browser:
                subprocess.Popen([browser, f"--app={url}", "--class=waydroid-manager",
                                  "--window-size=1320,900"], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                return
    opener = shutil.which("xdg-open")
    if opener:
        subprocess.Popen([opener, url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    else:
        print(f"Open {url} in your browser.", file=sys.stderr)


def running_instance(config):
    """Return the URL of a live dashboard for this config, checked by asking the server itself.

    The state file can outlive its server (SIGKILL, a crash) and its PID can be reused, so only a
    token-authenticated answer from the recorded port counts as running.
    """
    try:
        info = json.loads(state_file().read_text())
        if info.get("config") != str(config):
            return None
        url = urlparse(info["url"])
        token = parse_qs(url.query)["token"][0]
        connection = http.client.HTTPConnection(url.hostname, url.port, timeout=2)
        try:
            connection.request("GET", "/api/ping", headers={"X-Token": token})
            alive = connection.getresponse().status == 200
        finally:
            connection.close()
        return info["url"] if alive else None
    except (OSError, ValueError, KeyError, TypeError, IndexError, http.client.HTTPException):
        return None


def serve(config, port=0, window="app", idle_exit=IDLE_EXIT):
    config = Path(config).resolve()
    existing = running_instance(config) if port == 0 else None
    if existing:
        print(f"Waydroid Manager UI is already running: {existing}")
        open_window(existing, window)
        return 0
    # Subprocesses must never wait on a terminal password prompt.
    sys.stdin = open(os.devnull)
    dashboard = Dashboard(config)
    Handler.dashboard = dashboard
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    url = f"http://127.0.0.1:{server.server_address[1]}/?token={dashboard.token}"
    path = state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        json.dump({"pid": os.getpid(), "url": url, "config": str(config)}, handle)
    for target in (dashboard.status_loop, dashboard.sample_loop):
        threading.Thread(target=target, daemon=True).start()

    def idle_watch():
        while True:
            time.sleep(30)
            if idle_exit and time.monotonic() - dashboard.last_seen > idle_exit:
                os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=idle_watch, daemon=True).start()
    # Closing the launching terminal sends SIGHUP; both signals should clean up the state file.
    for number in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    print(f"Waydroid Manager UI: {url}", flush=True)
    open_window(url, window)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        try:
            if json.loads(path.read_text()).get("pid") == os.getpid():
                path.unlink()
        except (OSError, ValueError):
            pass
    return 0
