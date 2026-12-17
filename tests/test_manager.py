import argparse
import atexit
from contextlib import nullcontext, redirect_stderr, redirect_stdout
import importlib.util
import io
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
import json
import os
from pathlib import Path
import runpy
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory, mkdtemp
import time
import tomllib
import unittest
from unittest.mock import Mock, PropertyMock, patch

import wmandroid
import wmlease
import wmruntime
import wmworkarea

HAS_MCP = importlib.util.find_spec("mcp") is not None

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).resolve().with_name("profiles.fixture.toml")
# Commands without --config read the fixture, never the live profiles.toml.
os.environ["WMCTL_CONFIG"] = str(FIXTURE)
# Nor do they touch the user's state (allocated addresses, idle timers, ADB keys).
os.environ["XDG_STATE_HOME"] = mkdtemp(prefix="wmctl-test-state-")
atexit.register(shutil.rmtree, os.environ["XDG_STATE_HOME"], ignore_errors=True)
os.environ["WMCTL_NO_UPDATE_CHECK"] = "1"


def run(*args, env=None):
    return subprocess.run(args, text=True, capture_output=True, env=env, timeout=10)


class ProfileTests(unittest.TestCase):
    def test_plan_shares_images_and_keeps_writable_paths_and_targets_separate(self):
        result = run(ROOT / "wmctl", "plan", env=dict(os.environ, WMCTL_WORKAREA_HEIGHT="1048"))
        self.assertEqual(result.returncode, 0, result.stderr)
        profiles = {row["profile"]: row for row in json.loads(result.stdout)}
        first, second = profiles["agent-1"], profiles["agent-2"]
        self.assertEqual(first["base_images"], second["base_images"])
        self.assertEqual(first["bridge"], second["bridge"])
        for key in ("system_work_dir", "android_data_dir", "writable_overlay_dir", "adb_target",
                    "android_display"):
            self.assertNotEqual(first[key], second[key])
        self.assertEqual(first["android_data_dir"],
                         f"/var/lib/waydroid-manager/{os.getuid()}/wma/data")
        self.assertEqual(first["adb_target"], "192.168.233.11:5555")
        # 192.168.233.0/24 is odd: its link is the /23 and the gateway is in 192.168.232.0/24.
        self.assertEqual(first["link"], "192.168.232.0/23")
        self.assertEqual(first["host_address"], "192.168.232.1")
        self.assertEqual(first["gateway"], "192.168.232.2")
        self.assertEqual(first["configured_height"], 0)
        self.assertEqual(first["android_display"]["persist.waydroid.height"], 1048)
        self.assertTrue(first["headless"])

    def test_workarea_excludes_cosmic_outer_gaps_from_maximized_geometry(self):
        with TemporaryDirectory() as temporary:
            config = Path(temporary) / "cosmic"
            mode = config / "com.system76.CosmicTheme.Mode/v1/is_dark"
            gaps = config / "com.system76.CosmicTheme.Dark/v2/gaps"
            mode.parent.mkdir(parents=True)
            gaps.parent.mkdir(parents=True)
            mode.write_text("true")
            gaps.write_text("(6, 8)")
            env = {"WAYLAND_DISPLAY": "wayland-test", "XDG_CURRENT_DESKTOP": "COSMIC",
                   "XDG_CONFIG_HOME": temporary}
            with patch.dict(os.environ, {wmworkarea.HEIGHT_ENV: ""}), \
                    patch("wmworkarea.desktop_environment", return_value=env), \
                    patch("wmworkarea.maximized_height", return_value=1048):
                self.assertEqual(wmworkarea.height(), 1036)

    @unittest.skipIf(os.getuid() == 0, "profile creation is a desktop-user command")
    def test_add_headless_profile_skips_occupied_routes_and_keeps_original_config(self):
        fixture = '[images]\ndirectory = "/var/lib/waydroid/images"\n'
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            config = directory / "profiles.toml"
            config.write_text(fixture)
            ip = directory / "ip"
            ip.write_text("#!/bin/sh\nprintf '%s\\n' '[{\"dst\": \"192.168.231.0/24\"}]'\n")
            ip.chmod(0o755)
            env = dict(os.environ, PATH=f"{directory}:{os.environ['PATH']}")
            addition = run(ROOT / "wmctl", "--config", config, "create", "batch", "--testing", env=env)
            self.assertEqual(addition.returncode, 0, addition.stderr)
            self.assertTrue(config.read_text().startswith(fixture))
            plan = run(ROOT / "wmctl", "--config", config, "plan", "batch")
            added, = json.loads(plan.stdout)
            # 192.168.231.0/24 is routed, so its 192.168.230.0/23 link is taken.
            self.assertEqual(added["adb_target"], "192.168.233.1:5555")
            self.assertEqual(added["link"], "192.168.232.0/23")
            self.assertEqual(added["host_address"], "192.168.232.1")
            self.assertEqual(added["gateway"], "192.168.232.2")
            self.assertTrue(added["headless"])
            self.assertTrue(added["testing"])

    @unittest.skipIf(os.getuid() == 0, "profile rename is a desktop-user command")
    def test_rename_preserves_identity_and_rejects_duplicate_names(self):
        old = '[ "profiles" . "rok" ] # preserve this comment'
        original = (FIXTURE).read_text().replace("[profiles.rok]", old)
        with TemporaryDirectory() as temporary:
            config = Path(temporary) / "profiles.toml"
            config.write_text(original)
            duplicate = run(ROOT / "wmctl", "--config", config, "rename", "rok", "agent-2")
            self.assertEqual(duplicate.returncode, 2)
            self.assertEqual(config.read_text(), original)
            renamed = run(ROOT / "wmctl", "--config", config, "rename", "rok", "kingdom")
            self.assertEqual(renamed.returncode, 0, renamed.stderr)
            self.assertEqual(config.read_text(), original.replace(old, '[ "profiles" . kingdom ] # preserve this comment'))
            plan = run(ROOT / "wmctl", "--config", config, "plan", "kingdom")
            profile, = json.loads(plan.stdout)
            self.assertEqual(profile["instance"], "wmhome")
            self.assertEqual(profile["adb_target"], "192.168.233.10:5555")

    @unittest.skipIf(os.getuid() == 0, "autostart is a desktop-user command")
    def test_enable_and_disable_manage_systemd_user_autostart(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            config = directory / "profiles.toml"
            config.write_text((FIXTURE).read_text())
            calls = directory / "calls"
            stub = directory / "systemctl"
            stub.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> {calls}\n")
            stub.chmod(0o755)
            env = dict(os.environ, PATH=f"{directory}:{os.environ['PATH']}",
                       XDG_CONFIG_HOME=str(directory / "config"),
                       XDG_STATE_HOME=str(directory / "state"))
            units = directory / "config/systemd/user"

            enabled = run(ROOT / "wmctl", "--config", config, "enable", "agent-2", "--now", env=env)
            self.assertEqual(enabled.returncode, 0, enabled.stderr)
            link = units / "default.target.wants/wmctl@agent-2.service"
            self.assertEqual(os.readlink(link), "../wmctl@.service")
            unit = (units / "wmctl@.service").read_text()
            self.assertIn(f'ExecStart="{ROOT / "wmctl"}" "--config" "{config}" start %i', unit)
            self.assertIn("ExecStop=", unit)
            self.assertIn("Type=oneshot", unit)
            window = run(ROOT / "wmctl", "--config", config, "enable", "rok", env=env)
            self.assertEqual(window.returncode, 0, window.stderr)
            self.assertTrue((units / "graphical-session.target.wants/wmctl@rok.service").is_symlink())
            self.assertEqual(calls.read_text().splitlines(),
                             ["--user daemon-reload", "--user start wmctl@agent-2.service",
                              "--user daemon-reload"])

            renamed = run(ROOT / "wmctl", "--config", config, "rename", "agent-2", "worker", env=env)
            self.assertEqual(renamed.returncode, 0, renamed.stderr)
            self.assertFalse(os.path.lexists(link))
            self.assertTrue((units / "default.target.wants/wmctl@worker.service").is_symlink())

            disabled = run(ROOT / "wmctl", "--config", config, "disable", "worker", "--now", env=env)
            self.assertEqual(disabled.returncode, 0, disabled.stderr)
            self.assertFalse(os.path.lexists(units / "default.target.wants/wmctl@worker.service"))
            self.assertEqual(calls.read_text().splitlines()[-1], "--user stop wmctl@worker.service")
            invalid = run(ROOT / "wmctl", "--config", config, "disable", "../x", env=env)
            self.assertNotEqual(invalid.returncode, 0)

    def test_rejects_invalid_shared_network_addresses_and_reserved_name(self):
        config = (FIXTURE).read_text().split("[profiles.rok]", 1)[0]
        invalid = [
            ("192.168.233.12", "192.168.233.11", "duplicate address"),
            ("192.168.233.12", "192.168.240.20", "overlaps"),
            ("192.168.233.12", "192.168.232.20", "must be on 192.168.233.0/24"),
            ("192.168.233.12", "192.168.233.0", "between .1 and .254"),
            ("192.168.233.12", "192.168.233.255", "between .1 and .254"),
            ("192.168.233.12", "192.168.241.20", "overlaps the stock"),
            ('"wmb"', '"wma"', "duplicate"),
            ("profiles.agent-2", "profiles.default", "reserved"),
            ("height = 1080", "height = true", "must be integers"),
        ]
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "profiles.toml"
            for original, replacement, explanation in invalid:
                with self.subTest(replacement=replacement):
                    path.write_text(config.replace(original, replacement))
                    result = run(ROOT / "wmctl", "--config", path, "plan")
                    self.assertEqual(result.returncode, 2)
                    self.assertIn(explanation, result.stderr)


class NetworkTests(unittest.TestCase):
    def join_patches(self, directory, status=lambda network: ("active", "running", None)):
        self.enterContext(patch.object(wmruntime.Network, "runtime", new_callable=PropertyMock,
                                       return_value=Path(directory)))
        self.enterContext(patch("wmruntime.network_lock", side_effect=nullcontext))
        self.enterContext(patch("wmruntime.overlapping_routes", return_value=[]))
        self.enterContext(patch("wmruntime.systemd_status", side_effect=status))
        self.enterContext(patch("wmruntime.network_ifindex", return_value="4"))
        return self.enterContext(patch("wmruntime.run"))

    def test_duplicate_ip_and_partial_stop_leave_the_other_member_in_place(self):
        uid = os.getuid()
        first = wmruntime.Instance("wma", uid)
        second = wmruntime.Instance("wmb", uid)
        network = wmruntime.Network(IPv4Network("192.168.232.0/23"), uid)
        address = IPv4Interface("192.168.233.11/24")
        with TemporaryDirectory() as directory:
            run_command = self.join_patches(directory, status=lambda candidate: (
                ("active", "running", None) if candidate == network else ("inactive", "dead", None)))
            network.members.mkdir()
            self.assertEqual(wmruntime.join_network(first, address), (network, "4"))
            with self.assertRaisesRegex(ValueError, "already in use by instance wma"):
                wmruntime.join_network(second, address)
            wmruntime.leave_network(second, network)
            run_command.assert_not_called()
            self.assertEqual((network.members / first.name).read_text(), str(address.ip))

            wmruntime.join_network(second, IPv4Interface("192.168.233.12/24"))
            wmruntime.leave_network(first, network)
            run_command.assert_not_called()
            wmruntime.leave_network(second, network)
            run_command.assert_called_once_with("systemctl", "stop", network.unit, timeout=20)

    def test_odd_subnet_uses_a_slash_23_link_and_even_subnet_keeps_its_own(self):
        uid = 1000
        odd = wmruntime.Network.for_profiles(IPv4Network("192.168.233.0/24"), uid)
        self.assertEqual(odd.subnet, IPv4Network("192.168.232.0/23"))
        self.assertEqual((str(odd.host), str(odd.gateway), str(odd.dns)),
                         ("192.168.232.1", "192.168.232.2", "192.168.232.3"))
        self.assertEqual(odd.unit_base, "wmctl-network-1000-192.168.232.0-23")
        even = wmruntime.Network.for_profiles(IPv4Network("192.168.232.0/24"), uid)
        self.assertEqual(even.subnet, IPv4Network("192.168.232.0/24"))
        self.assertEqual(even.unit_base, "wmctl-network-1000-192.168.232.0")
        self.assertNotEqual(odd.bridge, even.bridge)
        self.assertIsNone(wmruntime.guest_address_error(IPv4Interface("192.168.233.1/24")))
        self.assertIsNone(wmruntime.guest_address_error(IPv4Interface("192.168.233.254/24")))
        self.assertIn(".4", wmruntime.guest_address_error(IPv4Interface("192.168.232.3/24")))

    def test_profiles_join_the_previous_slash_24_bridge_until_it_stops(self):
        uid = os.getuid()
        previous = wmruntime.Network(IPv4Network("192.168.233.0/24"), uid)
        current = wmruntime.Network(IPv4Network("192.168.232.0/23"), uid)
        with TemporaryDirectory() as directory:
            self.join_patches(directory, status=lambda network: (
                ("active", "running", None) if network == previous else ("inactive", "dead", None)))
            previous.members.mkdir()
            (previous.members / "wmold").write_text("192.168.233.4")
            self.assertEqual(wmruntime.join_network(wmruntime.Instance("wma", uid),
                                                    IPv4Interface("192.168.233.5/24")), (previous, "4"))
            with self.assertRaisesRegex(ValueError, r"192.168.233.1 needs the 192.168.232.0/23 network.*wma, wmold"):
                wmruntime.join_network(wmruntime.Instance("wmb", uid), IPv4Interface("192.168.233.1/24"))
        with TemporaryDirectory() as directory:
            self.join_patches(directory, status=lambda network: ("inactive", "dead", None))
            current.members.mkdir()
            self.assertEqual(wmruntime.join_network(wmruntime.Instance("wmb", uid),
                                                    IPv4Interface("192.168.233.1/24")), (current, "4"))

    def test_new_addresses_reuse_lowest_free_guest_address(self):
        cli = runpy.run_path(str(ROOT / "wmctl"))
        subnet = IPv4Network("192.168.233.0/24")
        profile = lambda name, ip: cli["Profile"](name, name, IPv4Interface(f"192.168.233.{ip}/24"), 1, 1)
        with TemporaryDirectory() as temporary, patch.dict(os.environ, {"XDG_STATE_HOME": temporary}):
            # Any leftover last-address state file from older versions is ignored.
            state_dir = Path(temporary) / "waydroid-manager"
            state_dir.mkdir(parents=True)
            (state_dir / "last-address-192.168.233.0").write_text("192.168.233.97\n")
            rok = {"rok": profile("rok", 1)}
            self.assertEqual(cli["allocate_address"](subnet, rok), "192.168.233.2/24")
            # Freed lower addresses are reused even when higher addresses remain in use.
            self.assertEqual(cli["allocate_address"](subnet, rok | {"a": profile("a", 90), "b": profile("b", 97)}),
                             "192.168.233.2/24")
            self.assertEqual(cli["allocate_address"](subnet, rok | {"x": profile("x", 2), "y": profile("y", 4)}),
                             "192.168.233.3/24")
            self.assertEqual(cli["allocate_address"](IPv4Network("192.168.232.0/24"), {}),
                             "192.168.232.4/24")
            full = {f"p{i}": profile(f"p{i}", i) for i in range(1, 255)}
            with self.assertRaisesRegex(ValueError, "no available guest address"):
                cli["allocate_address"](subnet, full)

    def test_network_firewall_defaults_to_bridge_mode_and_isolates_selected_guests(self):
        uid = os.getuid()
        network = wmruntime.Network.for_profiles(IPv4Network("192.168.233.0/24"), uid)
        with patch("wmruntime.output", return_value=json.dumps([
            {"addr_info": [{"local": "127.0.0.1"}, {"local": "10.97.233.161"}, {"local": "192.168.232.3"}]}
        ])):
            rules = wmruntime.network_firewall_rules(network, "wmt000")
        self.assertIn("set isolated_guests", rules)
        self.assertIn("set isolated_macs", rules)
        self.assertIn("10.97.233.161", rules)
        self.assertIn("192.168.232.1", rules)
        self.assertIn("192.168.232.2", rules)
        self.assertNotIn("192.168.232.3", rules)
        self.assertIn('iifname "' + network.bridge + '" ct state established,related accept', rules)
        self.assertIn('iifname "' + network.bridge + '" udp sport 68 udp dport 67 accept', rules)
        self.assertIn('iifname "' + network.bridge + '" ip saddr @isolated_guests drop', rules)
        # Host-initiated ADB/service replies and DHCP must be accepted before isolated drops.
        self.assertLess(
            rules.index('ct state established,related accept'),
            rules.index('ip saddr @isolated_guests drop'),
        )
        self.assertLess(
            rules.index('udp sport 68 udp dport 67 accept'),
            rules.index('ip saddr @isolated_guests drop'),
        )
        self.assertIn('oifname "wmt000" ip saddr @isolated_guests ip daddr @host_addrs drop', rules)

        first = wmruntime.Instance("wma", uid)
        second = wmruntime.Instance("wmb", uid)
        with TemporaryDirectory() as directory:
            run_command = self.join_patches(directory, status=lambda candidate: (
                ("active", "running", None) if candidate == network else ("inactive", "dead", None)))
            network.members.mkdir()
            with patch("wmruntime.output", return_value="[]"):
                wmruntime.join_network(first, IPv4Interface("192.168.233.1/24"), isolated=False)
                run_command.assert_not_called()
                self.assertFalse((network.isolated / first.name).exists())

                wmruntime.join_network(second, IPv4Interface("192.168.233.2/24"), isolated=True)
                self.assertTrue((network.isolated / second.name).exists())
                nft_calls = [call for call in run_command.call_args_list if call.args[:3] == ("nft", "-f", "-")]
                self.assertEqual(len(nft_calls), 1)
                self.assertIn("add element inet", nft_calls[0].kwargs["input"])
                self.assertIn("192.168.233.2", nft_calls[0].kwargs["input"])
                self.assertIn(wmruntime.guest_mac(IPv4Address("192.168.233.2")), nft_calls[0].kwargs["input"])

            with patch("wmruntime.subprocess.run") as sub_run:
                wmruntime.leave_network(second, network)
                self.assertFalse((network.isolated / second.name).exists())
                self.assertTrue(any(
                    call.args == (["nft", "-f", "-"],) and "destroy element inet" in call.kwargs.get("input", "")
                    for call in sub_run.call_args_list
                ))

    def test_host_firewall_allow_and_cleanup_manage_scoped_iptables_rule(self):
        network = wmruntime.Network.for_profiles(IPv4Network("192.168.233.0/24"), 1000)
        present = {"rule": False}

        def fake_subproc(argv, **_kwargs):
            if argv[:4] == ["nft", "list", "chain", "ip"]:
                return subprocess.CompletedProcess(argv, 0, b"", b"")
            if argv[:3] == ["iptables", "-C", "INPUT"]:
                return subprocess.CompletedProcess(argv, 0 if present["rule"] else 1, b"", b"")
            if argv[:3] == ["iptables", "-D", "INPUT"]:
                present["rule"] = False
                return subprocess.CompletedProcess(argv, 0, b"", b"")
            raise AssertionError(f"unexpected subprocess.run: {argv}")

        def fake_run(*argv, **_kwargs):
            if argv[:4] == ("iptables", "-I", "INPUT", "1"):
                self.assertIn(network.bridge, argv)
                self.assertIn(network.tag, argv)
                present["rule"] = True
                return subprocess.CompletedProcess(argv, 0, "", "")
            raise AssertionError(f"unexpected run: {argv}")

        with patch("shutil.which", side_effect=lambda name: "/usr/bin/iptables" if name == "iptables" else None), \
                patch("wmruntime.subprocess.run", side_effect=fake_subproc), \
                patch("wmruntime.run", side_effect=fake_run):
            wmruntime.host_firewall_allow(network)
            self.assertTrue(present["rule"])
            wmruntime.host_firewall_cleanup(network)
            self.assertFalse(present["rule"])

    def test_cli_bridge_default_isolate_flag_and_attach_all(self):
        cli = runpy.run_path(str(ROOT / "wmctl"))
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = root / "profiles.toml"
            config.write_text(FIXTURE.read_text())
            result = run(ROOT / "wmctl", "--config", config, "add", "sandbox-box", "--disposable", "--isolate")
            self.assertEqual(result.returncode, 0, result.stderr)
            result = run(ROOT / "wmctl", "--config", config, "add", "bridge-box", "--disposable")
            self.assertEqual(result.returncode, 0, result.stderr)

            plan = json.loads(run(ROOT / "wmctl", "--config", config, "plan").stdout)
            by_name = {row["profile"]: row for row in plan}
            self.assertTrue(by_name["sandbox-box"]["isolated"])
            self.assertEqual(by_name["sandbox-box"]["network_mode"], "isolated")
            self.assertFalse(by_name["bridge-box"]["isolated"])
            self.assertEqual(by_name["bridge-box"]["network_mode"], "bridge")
            self.assertEqual(by_name["bridge-box"]["host_address"], "192.168.232.1")

            # Verify start/restart pass isolated properly and preserve live isolation on restart.
            _, profiles = cli["load_profiles"](config)
            started = []

            def fake_start(backend, images, address, width, height, display, adb_key, magisk,
                           imported_stock, media_percent, play_services, isolated):
                started.append((backend.name, isolated))

            with patch("wmruntime.start", side_effect=fake_start), \
                    patch("wmruntime.default_adb_key", return_value=root / "adb.pub"), \
                    patch("wmruntime.systemd_status", return_value=("inactive", "dead", None)), \
                    patch("wmruntime.record_disposable_activity"):
                cli["start_profile"].__globals__["check_host"] = lambda _images, _profiles: [(True, "ok")]
                cli["start_profile"].__globals__["boot_images"] = lambda _cfg, imgs, _p: imgs
                with redirect_stdout(io.StringIO()) as out:
                    cli["start_profile"](
                        argparse.Namespace(command="start", config=config, headless=True, width=None,
                                           height=None, orientation=None, percent=None, isolated=None),
                        Path("/var/lib/waydroid/images"), profiles["bridge-box"],
                    )
                self.assertIn("host 192.168.232.1", out.getvalue())
                with redirect_stdout(io.StringIO()) as out:
                    cli["start_profile"](
                        argparse.Namespace(command="start", config=config, headless=True, width=None,
                                           height=None, orientation=None, percent=None, isolated=True),
                        Path("/var/lib/waydroid/images"), profiles["bridge-box"],
                    )
                self.assertIn("isolated", out.getvalue())
                self.assertEqual(started, [(profiles["bridge-box"].instance, False),
                                           (profiles["bridge-box"].instance, True)])

            # Verify attach --all attaches windowed + headless running profiles and skips stopped ones.
            run_dir = root / "run"
            headless_runtime = run_dir / "wma"
            (headless_runtime / "wayland").mkdir(parents=True)
            windowed_runtime = run_dir / "wmb"
            windowed_runtime.mkdir(parents=True)

            def fake_runtime(self_inst):
                return run_dir / self_inst.name

            statuses = {
                "wma": ("active", "running", "192.168.233.11:5555"),
                "wmb": ("active", "running", "192.168.233.12:5555"),
            }
            native_shown = []
            popens = []

            class FakeProc:
                def __init__(self, argv, env=None):
                    self.argv = argv
                    self.env = env
                    popens.append(argv)

                def poll(self):
                    return 0

                def wait(self):
                    return 0

                def terminate(self):
                    pass

            with patch.object(wmruntime.Instance, "runtime", new=property(fake_runtime)), \
                    patch("wmruntime.wayland_socket", return_value=root / "wayland-0"), \
                    patch("wmruntime.systemd_status",
                          side_effect=lambda inst: statuses.get(inst.name, ("inactive", "dead", None))), \
                    patch("wmruntime.run"), \
                    patch("shutil.which", return_value="/usr/bin/scrcpy"), \
                    patch("subprocess.Popen", side_effect=FakeProc):
                cli["attach_all"].__globals__["show_native_window"] = lambda backend: native_shown.append(backend.name)
                with redirect_stdout(io.StringIO()) as out:
                    rc = cli["attach_all"]({
                        "agent-1": profiles["agent-1"],
                        "agent-2": profiles["agent-2"],
                        "bridge-box": profiles["bridge-box"],
                    })
                self.assertEqual(rc, 0)
                self.assertEqual(native_shown, ["wmb"])
                self.assertEqual(len(popens), 1)
                self.assertEqual(popens[0][:3], ["scrcpy", "--serial", "192.168.233.11:5555"])
                self.assertIn("agent-1: opened scrcpy viewer", out.getvalue())
                self.assertIn("agent-2 uses its native Wayland window", out.getvalue())

            # Reject invalid attach argument combinations.
            both = run(ROOT / "wmctl", "--config", config, "attach", "agent-1", "--all")
            self.assertEqual(both.returncode, 2)
            neither = run(ROOT / "wmctl", "--config", config, "attach")
            self.assertEqual(neither.returncode, 2)


class DisposableTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(TemporaryDirectory())
        self.root = Path(temporary)
        self.config = self.root / "profiles.toml"
        self.original = (FIXTURE).read_text()
        self.cli = runpy.run_path(str(ROOT / "wmctl"))
        self.enterContext(patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root / "state")}))
        self.enterContext(patch("wmlease.lock_path", side_effect=lambda name: self.root / f"{name}.lock"))
        self.config.write_text(self.original)

    def add_disposable(self):
        result = run(ROOT / "wmctl", "--config", self.config, "add", "agent-task", "--disposable", "--testing")
        self.assertEqual(result.returncode, 0, result.stderr)
        _, profiles = self.cli["load_profiles"](self.config)
        return profiles["agent-task"]

    def test_new_profiles_boot_vanilla_unless_gapps_is_requested(self):
        profile = self.add_disposable()
        self.assertFalse(profile.gapps)
        result = run(ROOT / "wmctl", "--config", self.config, "add", "agent-gapps", "--disposable", "--gapps")
        self.assertEqual(result.returncode, 0, result.stderr)
        images, profiles = self.cli["load_profiles"](self.config)
        self.assertTrue(profiles["agent-gapps"].gapps)
        # Entries without the key (the imported rok profile) keep GAPPS.
        self.assertTrue(all(p.gapps for name, p in profiles.items() if name not in ("agent-task",)))

        vanilla = self.root / "vanilla"
        boot = self.cli["boot_images"]
        with redirect_stderr(io.StringIO()) as notice:
            self.assertEqual(boot(self.config, images, profile), images)
        self.assertIn("booting GAPPS with Google services disabled", notice.getvalue())
        self.config.write_text(self.config.read_text().replace(
            "[images]\n", f'[images]\nvanilla_directory = "{vanilla}"\n', 1))
        vanilla.mkdir()
        for name in wmruntime.IMAGE_FILES:
            (vanilla / name).write_text("")
        self.assertEqual(boot(self.config, images, profile), vanilla)
        self.assertEqual(boot(self.config, images, profiles["agent-gapps"]), images)

    def test_delete_drops_only_the_disposable_table_and_passes_its_isolated_state(self):
        profile = self.add_disposable()
        self.assertTrue(profile.disposable)
        self.assertEqual(str(profile.address.network), "192.168.233.0/24")
        original_addresses = {entry["address"] for entry in tomllib.loads(self.original)["profiles"].values()}
        self.assertNotIn(str(profile.address), original_addresses)
        self.assertEqual(profile.backend.state.parent.name, "disposable")
        self.assertNotEqual(profile.backend.state, wmruntime.Instance(profile.instance, os.getuid()).state)
        self.config.write_text(self.config.read_text() + "\n# retained note\n[extra]\nvalue = 7\n")

        with patch("wmruntime.delete_disposable_state") as remove:
            self.cli["delete_profile"](self.config, profile.name, testing_only=True)

        remove.assert_called_once_with(profile.backend)
        result = self.config.read_text()
        self.assertIn("# retained note\n[extra]\nvalue = 7", result)
        self.assertEqual(tomllib.loads(result), tomllib.loads(self.original) | {"extra": {"value": 7}})

    def test_delete_refuses_persistent_profiles_and_active_leases(self):
        profile = self.add_disposable()
        before = self.config.read_text()
        with patch("wmruntime.delete_disposable_state") as remove:
            for name in ("agent-1", "agent-2", "rok"):
                with self.subTest(profile=name), self.assertRaisesRegex(ValueError, "only disposable"):
                    self.cli["delete_profile"](self.config, name, testing_only=False)
            reservation = wmlease.reserve(profile.instance, "other-agent")
            self.addCleanup(os.close, reservation)
            with self.assertRaisesRegex(ValueError, "is reserved"):
                self.cli["delete_profile"](self.config, profile.name, testing_only=True)
            remove.assert_not_called()
        self.assertEqual(self.config.read_text(), before)

    def test_delete_preserves_registration_when_lifecycle_or_runtime_is_active(self):
        profile = self.add_disposable()
        before = self.config.read_text()
        with wmlease.lifecycle_lock(profile.instance):
            with self.assertRaisesRegex(ValueError, "lifecycle operation"):
                self.cli["delete_profile"](self.config, profile.name, testing_only=True)
        with patch("wmruntime.delete_disposable_state", side_effect=wmruntime.remove_disposable_state), \
                patch("wmruntime.systemd_status", return_value=("active", "running", profile.adb_target)):
            with self.assertRaisesRegex(ValueError, "active runtime"):
                self.cli["delete_profile"](self.config, profile.name, testing_only=True)
        self.assertEqual(self.config.read_text(), before)

    def test_force_delete_removes_persistent_profile_data_ip_and_adb_keys_for_new_disposable(self):
        result = run(ROOT / "wmctl", "--config", self.config, "add", "legacy-box")
        self.assertEqual(result.returncode, 0, result.stderr)
        _, profiles = self.cli["load_profiles"](self.config)
        persistent = profiles["legacy-box"]
        freed_address = str(persistent.address)
        self.assertFalse(persistent.disposable)
        self.assertEqual(persistent.backend.state.parent.name, str(os.getuid()))

        state_home = self.root / "state"
        adb_dir = state_home / "waydroid-manager" / "adb"
        adb_dir.mkdir(parents=True)
        for name in (persistent.instance, "wma"):
            (adb_dir / name).write_text("private")
            (adb_dir / f"{name}.pub").write_text("public")
        xdg_config = self.root / "xdg-config"
        wants = xdg_config / "systemd" / "user" / "default.target.wants"
        wants.mkdir(parents=True)
        autostart = wants / "wmctl@legacy-box.service"
        autostart.symlink_to("../wmctl@.service")

        with patch.dict(os.environ, {"XDG_STATE_HOME": str(state_home),
                                     "XDG_CONFIG_HOME": str(xdg_config)}), \
                patch("os.getuid", return_value=1000), \
                patch.object(sys, "argv", ["wmctl", "--config", str(self.config), "delete", "-f", "legacy-box"]), \
                patch("wmruntime.delete_instance_state") as remove, \
                redirect_stdout(io.StringIO()):
            self.assertEqual(self.cli["main"](), 0)

        remove.assert_called_once_with(persistent.backend)
        self.assertFalse((adb_dir / persistent.instance).exists())
        self.assertFalse((adb_dir / f"{persistent.instance}.pub").exists())
        self.assertTrue((adb_dir / "wma").exists())
        self.assertFalse(autostart.exists())
        _, after = self.cli["load_profiles"](self.config)
        self.assertNotIn("legacy-box", after)

        # The freed address is immediately available for reuse by the next profile.
        replacement = self.add_disposable()
        self.assertEqual(str(replacement.address), freed_address)

    def test_force_delete_rejects_testing_only_active_leases_and_active_runtimes(self):
        _, profiles = self.cli["load_profiles"](self.config)
        persistent = profiles["agent-1"]
        before = self.config.read_text()
        with patch("wmruntime.delete_instance_state") as remove:
            with self.assertRaisesRegex(ValueError, "only disposable"):
                self.cli["delete_profile"](self.config, persistent.name, testing_only=True, force=True)
            reservation = wmlease.reserve(persistent.instance, "other-agent")
            self.addCleanup(os.close, reservation)
            with self.assertRaisesRegex(ValueError, "is reserved"):
                self.cli["delete_profile"](self.config, persistent.name, testing_only=False, force=True)
            remove.assert_not_called()
        with patch("wmruntime.delete_instance_state", side_effect=wmruntime.remove_instance_state), \
                patch("wmruntime.systemd_status", return_value=("active", "running", persistent.adb_target)):
            with self.assertRaisesRegex(ValueError, "active runtime"):
                self.cli["delete_profile"](self.config, "rok", testing_only=False, force=True)
        self.assertEqual(self.config.read_text(), before)

    def test_idle_disposable_is_auto_deleted_after_two_hours_on_next_wmctl_command(self):
        self.config.write_text((FIXTURE).read_text().split("[profiles.claude-circuit]", 1)[0])
        profile = self.add_disposable()
        idle_file = wmruntime.disposable_idle_path(profile.backend)
        self.assertTrue(idle_file.is_file())
        created_at = wmruntime.read_disposable_activity(profile.backend)
        self.assertIsNotNone(created_at)

        # Under 2 hours: next wmctl command keeps the disposable profile.
        with patch("os.getuid", return_value=1000), \
                patch("wmruntime.systemd_status", return_value=("inactive", "dead", None)), \
                patch("wmruntime.delete_disposable_state") as remove, \
                patch("time.time", return_value=created_at + wmruntime.DISPOSABLE_IDLE_SECONDS - 1), \
                patch.object(sys, "argv", ["wmctl", "--config", str(self.config), "status", "--json"]), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(self.cli["main"](), 0)
        remove.assert_not_called()
        self.assertIn(profile.name, {row["profile"] for row in json.loads(out.getvalue())})

        # At or beyond 2 hours stopped: next wmctl command auto-deletes it cleanly without corrupting JSON stdout.
        with patch("os.getuid", return_value=1000), \
                patch("wmruntime.systemd_status", return_value=("inactive", "dead", None)), \
                patch("wmruntime.delete_disposable_state") as remove, \
                patch("time.time", return_value=created_at + wmruntime.DISPOSABLE_IDLE_SECONDS + 1), \
                patch.object(sys, "argv", ["wmctl", "--config", str(self.config), "status", "--json"]), \
                redirect_stdout(io.StringIO()) as out, \
                redirect_stderr(io.StringIO()) as err:
            self.assertEqual(self.cli["main"](), 0)
        remove.assert_called_once_with(profile.backend)
        self.assertFalse(idle_file.exists())
        self.assertIn(profile.name, err.getvalue())
        self.assertNotIn(profile.name, {row["profile"] for row in json.loads(out.getvalue())})
        _, remaining = self.cli["load_profiles"](self.config)
        self.assertNotIn(profile.name, remaining)

    def test_active_or_reserved_disposable_refreshes_idle_timer_and_is_not_deleted(self):
        self.config.write_text((FIXTURE).read_text().split("[profiles.claude-circuit]", 1)[0])
        first = self.add_disposable()
        result = run(ROOT / "wmctl", "--config", self.config, "add", "agent-other", "--disposable", "--testing")
        self.assertEqual(result.returncode, 0, result.stderr)
        _, profiles = self.cli["load_profiles"](self.config)
        second = profiles["agent-other"]

        now = float(int(time.time()))
        stale = now - wmruntime.DISPOSABLE_IDLE_SECONDS - 600
        wmruntime.record_disposable_activity(first.backend, stale)
        wmruntime.record_disposable_activity(second.backend, stale)

        reservation = wmlease.reserve(second.instance, "agy")
        self.addCleanup(os.close, reservation)

        def fake_status(instance):
            if instance.name == first.instance:
                return ("active", "running", first.adb_target)
            return ("inactive", "dead", None)

        with patch("wmruntime.systemd_status", side_effect=fake_status), \
                patch("wmruntime.delete_disposable_state") as remove:
            deleted = self.cli["prune_stale_disposables"](self.config, now=now)

        self.assertEqual(deleted, [])
        remove.assert_not_called()
        self.assertEqual(wmruntime.read_disposable_activity(first.backend), now)
        self.assertEqual(wmruntime.read_disposable_activity(second.backend), now)

    def test_explicit_delete_on_stale_disposable_succeeds_without_double_delete(self):
        profile = self.add_disposable()
        wmruntime.record_disposable_activity(profile.backend, 100.0)
        with patch("os.getuid", return_value=1000), \
                patch("wmruntime.systemd_status", return_value=("inactive", "dead", None)), \
                patch("wmruntime.delete_disposable_state") as remove, \
                patch.object(sys, "argv", ["wmctl", "--config", str(self.config), "delete", profile.name]), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(self.cli["main"](), 0)
        remove.assert_called_once_with(profile.backend)
        self.assertIn(f"{profile.name} and its Android data deleted.", out.getvalue())
        self.assertFalse(wmruntime.disposable_idle_path(profile.backend).exists())


class RootTests(unittest.TestCase):
    activity = "io.github.huskydg.magisk/com.topjohnwu.magisk.ui.MainActivity"

    def test_replace_magisk_stub_with_the_full_app(self):
        stub = "io.github.huskydg.magisk/x.COMPONENT_PLACEHOLDER_2"
        guest = Mock(side_effect=("", "0", "0fe46c5a-delta", stub, "Success", self.activity))

        wmandroid.configure_root(guest)

        guest.assert_any_call("pm", "install", "-r", "--user", "0",
                              "/system/etc/init/magisk/magisk.apk", timeout=30)
        self.assertEqual(guest.call_args_list[3], guest.call_args_list[-1])

    def test_recheck_and_reinstall_when_the_stub_comes_back(self):
        stub = "io.github.huskydg.magisk/x.COMPONENT_PLACEHOLDER_2"
        guest = Mock(side_effect=("", "0", "0fe46c5a-delta", stub, "Success", stub, stub,
                                  self.activity))
        with patch("wmandroid.time.sleep"):
            wmandroid.configure_root(guest)
        self.assertEqual(guest.call_count, 8)

    def test_report_what_the_launcher_resolves_to_when_the_app_never_appears(self):
        stub = "io.github.huskydg.magisk/x.COMPONENT_PLACEHOLDER_2"
        responses = iter(("", "0", "0fe46c5a-delta"))
        guest = Mock(side_effect=lambda *args, **_: next(responses, "Success" if args[0] == "pm" else stub))
        clock = iter(range(0, 1000, 5))
        with patch("wmandroid.time.sleep"), patch("wmandroid.time.monotonic", side_effect=lambda: next(clock)):
            with self.assertRaisesRegex(RuntimeError, "pm install: Success; launcher resolves to .*PLACEHOLDER"):
                wmandroid.configure_root(guest)

    def test_keep_the_installed_full_magisk_app(self):
        guest = Mock(side_effect=("", "0", "0fe46c5a-delta", self.activity))

        wmandroid.configure_root(guest)

        self.assertEqual(guest.call_count, 4)


class PlayProtectTests(unittest.TestCase):
    def test_retry_when_google_initialization_overwrites_settings(self):
        values = iter(("1", "0", "0", "0", "0", "0"))
        guest = Mock(side_effect=lambda *args: next(values) if args[1] == "get" else "")
        with patch("wmandroid.time.sleep") as sleep:
            wmandroid.disable_play_protect(guest)
        self.assertEqual(sleep.call_count, 1)
        self.assertEqual(guest.call_count, 12)

    def test_rejects_settings_that_did_not_stick(self):
        guest = Mock(side_effect=lambda *args: "1" if args[1] == "get" else "")
        with patch("wmandroid.time.monotonic", side_effect=(0, 13)):
            with self.assertRaisesRegex(RuntimeError, "did not disable app verification"):
                wmandroid.disable_play_protect(guest)


class GoogleServicesTests(unittest.TestCase):
    def guest(self, disabled):
        installed = "package:com.google.android.gms\npackage:com.android.vending\npackage:org.lineageos.x"

        def call(*args):
            if args[:3] == ("pm", "list", "packages"):
                return "\n".join(f"package:{p}" for p in disabled) if args[3:] == ("-d",) else installed
            if args[:2] == ("pm", "disable-user"):
                disabled.add(args[-1])
            if args[:2] == ("pm", "enable"):
                disabled.discard(args[-1])
            return ""
        return Mock(side_effect=call)

    def test_disables_and_reenables_only_installed_google_packages(self):
        disabled = set()
        guest = self.guest(disabled)
        self.assertEqual(wmandroid.set_google_services(guest, False), ["com.google.android.gms", "com.android.vending"])
        self.assertEqual(disabled, {"com.google.android.gms", "com.android.vending"})
        wmandroid.set_google_services(guest, True)
        self.assertEqual(disabled, set())

    def test_vanilla_image_has_nothing_to_disable(self):
        guest = Mock(return_value="package:org.lineageos.x")
        self.assertEqual(wmandroid.set_google_services(guest, False), [])

    def test_rejects_a_package_that_stayed_enabled(self):
        guest = Mock(side_effect=lambda *args: "" if args[3:] == ("-d",) else "package:com.google.android.gms")
        with self.assertRaisesRegex(RuntimeError, "did not disable Google services"):
            wmandroid.set_google_services(guest, False)


class StatusTests(unittest.TestCase):
    def test_display_prefers_rotated_override_on_default_display(self):
        guest = Mock(return_value='''
 mBaseDisplayInfo=DisplayInfo{displayId 0, real 480 x 1048, rotation 0}
 mOverrideDisplayInfo=DisplayInfo{displayId 2, real 800 x 600, rotation 0}
 mOverrideDisplayInfo=DisplayInfo{displayId 0, real 1048 x 480, rotation 1}
''')
        self.assertEqual(wmandroid.display_state(guest), (1048, 480, 90))

    def test_media_mute_ignores_other_streams(self):
        guest = Mock(return_value='''- STREAM_RING:
   Muted: false
- STREAM_MUSIC:
   Muted: true
   Current: 40000000 (default): 5
- STREAM_ALARM:
   Muted: false
''')
        self.assertTrue(wmandroid.media_muted(guest))
        guest.return_value = "- STREAM_RING:\n   Muted: true\n"
        with self.assertRaises(RuntimeError):
            wmandroid.media_muted(guest)

    def test_status_reports_live_state_and_survives_unavailable_android(self):
        cli = runpy.run_path(str(ROOT / "wmctl"))
        with TemporaryDirectory() as temporary, \
                patch.dict(os.environ, {"XDG_STATE_HOME": temporary}):
            for state in ("live", "unavailable", "stopped"):
                for as_json in (False, True):
                    with self.subTest(state=state, json=as_json), \
                            patch.object(sys, "argv", ["wmctl", "status", "agent-1"] +
                                         (["--json"] if as_json else [])), \
                            patch("os.getuid", return_value=1000), \
                            patch("wmruntime.systemd_status", return_value=(
                                "inactive" if state == "stopped" else "active", "running", "")), \
                            patch("wmruntime.display_size", return_value=(480, 1048)), \
                            patch("wmworkarea.height", return_value=1048), \
                            patch("wmandroid.display_state", return_value=(1048, 480, 90),
                                  side_effect=RuntimeError("booting") if state == "unavailable" else None) as display, \
                            patch("wmandroid.media_volume", return_value=(33, 5, 15),
                                  side_effect=subprocess.TimeoutExpired("query", 6)
                                  if state == "unavailable" else None) as volume, \
                            patch("wmandroid.media_muted", return_value=True,
                                  side_effect=RuntimeError("booting") if state == "unavailable" else None), \
                            redirect_stdout(io.StringIO()) as output:
                        self.assertEqual(cli["main"](), 0)
                        if as_json:
                            row, = json.loads(output.getvalue())
                            self.assertEqual(row["display_source"],
                                             {"live": "android", "unavailable": "runtime",
                                              "stopped": "configured"}[state])
                            self.assertEqual(row["orientation"], "landscape" if state == "live" else "portrait")
                            self.assertEqual(row["rotation"], 90 if state == "live" else None)
                            self.assertEqual(row["volume_percent"], 33 if state == "live" else None)
                            self.assertEqual(row["muted"], True if state == "live" else None)
                            # Fixture entries without a gapps key keep GAPPS.
                            self.assertEqual((row["gapps"], row["edition"]), (True, "gapps"))
                        else:
                            self.assertRegex(output.getvalue().splitlines()[1], r"^agent-1 +. \w+ +\S+ +GAPPS ")
                            row = output.getvalue().splitlines()[1]
                            self.assertRegex(row, r"1048×480 +muted" if state == "live" else r"480×1048 +–")
                            self.assertIn({"live": "● running", "unavailable": "● running",
                                           "stopped": "○ stopped"}[state], row)
                        if state == "stopped":
                            display.assert_not_called()
                            volume.assert_not_called()


    def test_edition_reports_booted_images_then_configured_ones(self):
        cli = runpy.run_path(str(ROOT / "wmctl"))
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            vanilla, runtime_dir = root / "vanilla", root / "run"
            vanilla.mkdir()
            runtime_dir.mkdir()
            config = root / "profiles.toml"
            config.write_text(f'[images]\ndirectory = "/var/lib/waydroid/images"\n'
                              f'vanilla_directory = "{vanilla}"\n')
            make = lambda gapps: cli["Profile"]("p", "wmp", IPv4Interface("192.168.233.5/24"), 1, 1,
                                                gapps=gapps)
            edition = cli["image_edition"]
            with patch.object(wmruntime.Instance, "runtime", new_callable=PropertyMock,
                              return_value=runtime_dir):
                self.assertEqual(edition(config, make(True), "inactive"), "gapps")
                self.assertEqual(edition(config, make(False), "inactive"), "gapps-no-services")
                for name in wmruntime.IMAGE_FILES:
                    (vanilla / name).write_text("")
                self.assertEqual(edition(config, make(False), "inactive"), "vanilla")
                # A running profile reports what it booted, even if the config changed since.
                (runtime_dir / "images").write_text("/var/lib/waydroid/images\n")
                self.assertEqual(edition(config, make(False), "active"), "gapps-no-services")
                (runtime_dir / "images").write_text(f"{vanilla}\n")
                self.assertEqual(edition(config, make(True), "active"), "vanilla")
                self.assertEqual(cli["EDITION_LABELS"]["gapps-no-services"], "GAPPS (Google services off)")


    def test_android_info_reads_versions_and_magisk(self):
        props = ("[ro.build.version.release]: [13]\n[ro.lineage.build.version]: [20.0]\n"
                 "[ro.build.date.utc]: [1790539062]\n[ro.product.model]: [WayDroid x86_64 Device]")
        guest = Mock(side_effect=(props, "0fe46c5a-delta:MAGISK:R\n28102"))
        self.assertEqual(wmandroid.android_info(guest),
                         {"android_version": "13", "lineage_version": "20.0", "build_utc": 1790539062,
                          "root": "Magisk 0fe46c5a-delta (28102)"})
        guest = Mock(side_effect=(props, subprocess.CalledProcessError(127, "magisk")))
        self.assertIsNone(wmandroid.android_info(guest)["root"])
        self.assertEqual(wmandroid.android_version_for("20.0"), "13")
        self.assertEqual(wmandroid.android_version_for("21.0"), "14")
        self.assertIsNone(wmandroid.android_version_for(None))

    def test_latest_waydroid_is_cached_and_a_failed_check_waits(self):
        cli = runpy.run_path(str(ROOT / "wmctl"))
        feed = {"response": [{"datetime": 1775215493, "version": "20.0", "filename": "old.zip"},
                             {"datetime": 1790539062, "version": "20.0", "filename": "new.zip"}]}
        response = Mock()
        response.__enter__ = Mock(return_value=io.BytesIO(json.dumps(feed).encode()))
        response.__exit__ = Mock(return_value=False)
        with TemporaryDirectory() as temporary, \
                patch.dict(os.environ, {"XDG_STATE_HOME": temporary, "WMCTL_NO_UPDATE_CHECK": "0"}), \
                patch("platform.machine", return_value="x86_64"), \
                patch("urllib.request.urlopen", return_value=response) as urlopen:
            latest = cli["latest_waydroid"]("VANILLA")
            self.assertEqual((latest["datetime"], latest["filename"]), (1790539062, "new.zip"))
            self.assertIn("/waydroid_x86_64/VANILLA.json", urlopen.call_args.args[0].full_url)
            cli["latest_waydroid"]("VANILLA")
            self.assertEqual(urlopen.call_count, 1)
            urlopen.side_effect = OSError("offline")
            self.assertIsNone(cli["latest_waydroid"]("GAPPS"))
            self.assertIsNone(cli["latest_waydroid"]("GAPPS"))
            self.assertEqual(urlopen.call_count, 2)

    def test_status_shows_versions_update_and_usage(self):
        cli = runpy.run_path(str(ROOT / "wmctl"))
        info = {"android_version": "13", "lineage_version": "20.0", "build_utc": 1775215493,
                "root": "Magisk 0fe46c5a-delta (28102)"}
        latest = {"datetime": 1790539062, "lineage_version": "20.0", "filename": "x.zip"}
        cli["main"].__globals__.update(
            unit_details=lambda units: {unit: {"ControlGroup": "/system.slice/x", "InvocationID": "abc"}
                                        for unit in units},
            sample_usage=lambda groups: {name: (12.5, 3 * 2**30) for name in groups},
            android_details=lambda *args, **kwargs: info,
            latest_waydroid=lambda channel, refresh=True: latest)
        for as_json in (False, True):
            with self.subTest(json=as_json), \
                    patch.object(sys, "argv", ["wmctl", "status", "agent-2"] + (["--json"] if as_json else [])), \
                    patch("os.getuid", return_value=1000), \
                    patch("wmruntime.systemd_status", return_value=("active", "running", "")), \
                    patch("wmruntime.display_size", return_value=(1920, 1080)), \
                    patch("wmandroid.display_state", side_effect=RuntimeError("booting")), \
                    patch("wmandroid.media_volume", side_effect=RuntimeError("booting")), \
                    patch("wmandroid.media_muted", side_effect=RuntimeError("booting")), \
                    redirect_stdout(io.StringIO()) as output:
                self.assertEqual(cli["main"](), 0)
                if as_json:
                    row, = json.loads(output.getvalue())
                    self.assertEqual(
                        {key: row[key] for key in ("android_version", "lineage_version", "build_date", "root",
                                                   "latest_android_version", "latest_build_date",
                                                   "update_available", "cpu_percent", "memory_bytes")},
                        {"android_version": "13", "lineage_version": "20.0", "build_date": "2026-04-03",
                         "root": "Magisk 0fe46c5a-delta (28102)", "latest_android_version": "13",
                         "latest_build_date": "2026-09-27", "update_available": True,
                         "cpu_percent": 12.5, "memory_bytes": 3 * 2**30})
                else:
                    header, row, footer = output.getvalue().splitlines()
                    self.assertTrue(header.startswith("PROFILE  STATE "))
                    self.assertEqual(header.index("ANDROID"), row.index("13 (LineageOS 20.0) ↑"))
                    self.assertRegex(row, r"13 \(LineageOS 20\.0\) ↑ +Magisk 28\.1 +12\.5% +3\.0 GiB +1920×1080 ")
                    self.assertEqual(footer, "Latest Waydroid image: LineageOS 20.0 (Android 13), 2026-09-27 "
                                             "[GAPPS]  ↑ newer image available")

    def test_usage_sample_reports_cpu_of_one_core_and_memory(self):
        cli = runpy.run_path(str(ROOT / "wmctl"))
        counters = iter(((1_000_000, 100), (1_250_000, 200)))
        clock = iter((10.0, 10.5))
        cli["sample_usage"].__globals__["cgroup_counters"] = lambda group: next(counters)
        with patch("time.sleep"), patch("time.monotonic", side_effect=lambda: next(clock)):
            self.assertEqual(cli["sample_usage"]({"p": "/g"}), {"p": (50.0, 200)})


    def test_table_aligns_columns_and_colors_only_on_request(self):
        cli = runpy.run_path(str(ROOT / "wmctl"))
        rows = [[("a", "1"), ("● running", "32"), ("", "2")], [("long-name", ""), ("○ stopped", "2"), ("x", "")]]
        plain = cli["render_table"](("PROFILE", "STATE", ""), rows, False)
        self.assertEqual(plain.splitlines(), ["PROFILE    STATE", "a          ● running",
                                              "long-name  ○ stopped  x"])
        colored = cli["render_table"](("PROFILE", "STATE", ""), rows, True)
        self.assertIn("\033[1ma\033[0m          \033[32m● running\033[0m", colored)
        self.assertNotIn("\033[2m\033[0m", colored)
        self.assertEqual(cli["short_root"]("Magisk 0fe46c5a-delta (26301)"), "Magisk 26.3")
        self.assertEqual(cli["short_root"](None), "?")


class AudioTests(unittest.TestCase):
    def test_live_mute_sets_zero_instead_of_reading_current_level(self):
        cli = runpy.run_path(str(ROOT / "wmctl"))
        command = ("cmd", "media_session", "volume", "--stream", "3")
        with patch.object(sys, "argv", ["wmctl", "volume", "agent-2", "--mute"]), \
                patch("os.getuid", return_value=1000), \
                patch("wmruntime.systemd_status", return_value=("active", "running", "")), \
                patch("wmruntime.guest", side_effect=("volume is 5 in range [0..15]", "",
                                                     "volume is 0 in range [0..15]")) as guest, \
                redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli["main"](), 0)
        self.assertEqual([call.args[1:] for call in guest.call_args_list],
                         [(*command, "--get"), (*command, "--set", "0"), (*command, "--get")])
        self.assertIn("Android media volume 0%", output.getvalue())


class LeaseTests(unittest.TestCase):
    def test_reservation_blocks_another_client_until_release(self):
        with TemporaryDirectory() as temporary:
            lock = Path(temporary) / "test-instance.lock"
            with patch("wmlease.lock_path", return_value=lock):
                first = wmlease.reserve("test", "codex")
                self.assertIsNotNone(first)
                try:
                    self.assertEqual(wmlease.owner("test"), "codex")
                    self.assertIsNone(wmlease.reserve("test", "agy"))
                finally:
                    os.close(first)
                self.assertIsNone(wmlease.owner("test"))
                second = wmlease.reserve("test", "agy")
                self.assertIsNotNone(second)
                try:
                    self.assertEqual(wmlease.owner("test"), "agy")
                finally:
                    os.close(second)


class HandoffTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.tool = self.root / "agent-session"
        shutil.copy2(ROOT / "agent-session", self.tool)
        self.lock = self.root / ".agent-session-lock"
        self.draft = self.root / "draft.md"
        self.draft.write_text("# Progress\n\n## Goal\nGoal\n\n## Verification\nChecks\n"
                              "\n## Runtime ownership\nNone\n\n## Next step\nResume\n")

    def claim(self, identity, *args):
        return run(self.tool, "claim", "--session-id", identity, "--chat-path",
                   f"https://example.invalid/chats/{identity}", *args)

    def test_claim_and_explicit_takeover_preserve_previous_chat(self):
        self.assertEqual(self.claim("first").returncode, 0)
        self.assertEqual(self.lock.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.claim("first").returncode, 0)
        original = self.lock.read_bytes()
        self.assertEqual(self.claim("second").returncode, 1)
        self.assertEqual(self.claim("second", "--resume", "stale").returncode, 1)
        self.assertEqual(self.lock.read_bytes(), original)
        self.assertEqual(self.claim("second", "--resume", "first").returncode, 0)
        owner = json.loads(self.lock.read_text())
        self.assertEqual(owner["chat_session_id"], "second")
        self.assertEqual(owner["resumed_from"]["chat_path"],
                         "https://example.invalid/chats/first")

    def test_finish_requires_owner_and_complete_progress(self):
        self.assertEqual(self.claim("first").returncode, 0)
        result = run(self.tool, "finish", self.draft, "--session-id", "second")
        self.assertEqual(result.returncode, 1)
        self.assertTrue(self.lock.exists())
        invalid = self.root / "invalid.md"
        invalid.write_text(self.draft.read_text().replace("Resume", " "))
        result = run(self.tool, "finish", invalid, "--session-id", "first")
        self.assertEqual(result.returncode, 1)
        self.assertTrue(self.lock.exists())
        self.assertFalse((self.root / "PROGRESS.md").exists())
        result = run(self.tool, "finish", self.draft, "--session-id", "first")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "PROGRESS.md").read_text(), self.draft.read_text())
        self.assertFalse(self.lock.exists())

    def test_competing_claims_have_one_winner(self):
        processes = [
            subprocess.Popen(
                [self.tool, "claim", "--session-id", identity, "--chat-path",
                 f"https://example.invalid/chats/{identity}"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            for identity in ("first", "second")
        ]
        for process in processes:
            process.communicate(timeout=10)
        self.assertEqual(sorted(process.returncode for process in processes), [0, 1])


@unittest.skipUnless(HAS_MCP, "mcp package requires uv")
class McpTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(TemporaryDirectory())
        self.root = Path(temporary)
        self.config = self.root / "profiles.toml"
        self.config.write_text('[images]\ndirectory = "/var/lib/waydroid/images"\n')
        self.enterContext(patch("wmlease.lock_path", side_effect=lambda name: self.root / f"{name}.lock"))
        spec = importlib.util.spec_from_file_location("wm_mcp", ROOT / "wm-mcp.py")
        self.wm_mcp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.wm_mcp)

    def make_fake_wmctl(self, profiles, *, start_gate=None, fail_start=(), stall_start=None):
        calls = []

        async def fake_run_process(command, **_kwargs):
            subcommand = command[3]
            calls.append(tuple(command[3:]))
            if subcommand == "status":
                names = [arg for arg in command[4:] if not arg.startswith("--")]
                selected = names or list(profiles)
                payload = []
                for name in selected:
                    row = dict(profiles[name])
                    reserved_by = wmlease.owner(row["instance"])
                    row["reserved_by"] = reserved_by
                    row["available"] = row["testing"] and row["state"] == "inactive" and not reserved_by
                    payload.append(row)
                return subprocess.CompletedProcess(command, 0, json.dumps(payload).encode(), b"")
            if subcommand == "start":
                name = command[4]
                if start_gate is not None:
                    start_gate["entered"].append(name)
                    if len(start_gate["entered"]) >= start_gate["target"]:
                        start_gate["event"].set()
                    await start_gate["event"].wait()
                if name in fail_start:
                    return subprocess.CompletedProcess(command, 1, b"", f"{name} boot failed".encode())
                if stall_start and stall_start.get(name):
                    stall_start[name] -= 1
                    message = f"Job for wmctl-1000-{name}.service failed. Android did not boot"
                    return subprocess.CompletedProcess(command, 2, b"", message.encode())
                if "--isolate" in command:
                    profiles[name]["isolated"] = True
                    profiles[name]["network_mode"] = "isolated"
                elif "--bridge" in command:
                    profiles[name]["isolated"] = False
                    profiles[name]["network_mode"] = "bridge"
                profiles[name]["state"] = "active"
                return subprocess.CompletedProcess(command, 0, f"{name} is ready".encode(), b"")
            if subcommand == "restart":
                name = command[4]
                if "--isolate" in command:
                    profiles[name]["isolated"] = True
                    profiles[name]["network_mode"] = "isolated"
                elif "--bridge" in command:
                    profiles[name]["isolated"] = False
                    profiles[name]["network_mode"] = "bridge"
                profiles[name]["state"] = "active"
                return subprocess.CompletedProcess(command, 0, f"{name} restarted".encode(), b"")
            if subcommand == "stop":
                name = command[4]
                profiles[name]["state"] = "inactive"
                return subprocess.CompletedProcess(command, 0, b"", b"")
            if subcommand == "add":
                name = command[-1]
                index = len(profiles) + 1
                isolated = "--isolate" in command
                profiles[name] = {
                    "profile": name,
                    "instance": f"inst{index}",
                    "testing": "--testing" in command,
                    "disposable": "--disposable" in command,
                    "state": "inactive",
                    "adb_target": f"192.168.233.{10 + index}:5555",
                    "host_address": "192.168.232.1",
                    "gateway": "192.168.232.2",
                    "network_mode": "isolated" if isolated else "bridge",
                    "isolated": isolated,
                    "width": 1280,
                    "height": 720,
                    "headless": True,
                    "edition": "vanilla",
                }
                return subprocess.CompletedProcess(command, 0, f"{name} added".encode(), b"")
            if subcommand == "rename":
                old_name, new_name = command[-2], command[-1]
                entry = profiles.pop(old_name)
                entry["profile"] = new_name
                profiles[new_name] = entry
                return subprocess.CompletedProcess(command, 0, f"{old_name} renamed to {new_name}.".encode(), b"")
            if subcommand == "delete":
                name = command[-1]
                if name not in profiles:
                    return subprocess.CompletedProcess(command, 2, b"", f"unknown profile {name!r}".encode())
                profiles.pop(name)
                return subprocess.CompletedProcess(command, 0, f"{name} deleted.".encode(), b"")
            if subcommand == "adb":
                name = command[4]
                if command[5:] == ["get-state"]:
                    return subprocess.CompletedProcess(command, 0, b"device\n", b"")
                return subprocess.CompletedProcess(command, 0, f"{name}:{' '.join(command[5:])}".encode(), b"")
            raise AssertionError(f"unexpected wmctl invocation: {command}")

        return fake_run_process, calls

    @staticmethod
    def sample_profiles(names, *, disposable=()):
        return {
            name: {
                "profile": name,
                "instance": f"inst{index}",
                "testing": True,
                "disposable": name in disposable,
                "state": "inactive",
                "adb_target": f"192.168.233.{10 + index}:5555",
                "host_address": "192.168.232.1",
                "gateway": "192.168.232.2",
                "network_mode": "bridge",
                "isolated": False,
                "width": 1280,
                "height": 720,
                "headless": True,
                "edition": "vanilla",
            }
            for index, name in enumerate(names, start=1)
        }

    def test_testing_server_allows_five_concurrent_sessions_and_selective_release(self):
        import anyio
        from mcp.server.mcpserver.exceptions import ToolError

        profiles = self.sample_profiles(["p1", "p2", "p3", "p4", "p5", "p6"])
        start_gate = {"entered": [], "target": 2, "event": anyio.Event()}
        fake_run, calls = self.make_fake_wmctl(profiles, start_gate=start_gate)
        server = self.wm_mcp.server_for(self.config, None, "agy")

        async def scenario():
            # Two claims on distinct profiles run in parallel without serializing on one lock.
            claimed = {}

            async def claim_one(name):
                claimed[name] = await server.call_tool("waydroid_claim", {"profile": name})

            async with anyio.create_task_group() as group:
                group.start_soon(claim_one, "p1")
                group.start_soon(claim_one, "p2")

            self.assertEqual(sorted(start_gate["entered"]), ["p1", "p2"])
            self.assertEqual(claimed["p1"].structured_content["adb_target"], "192.168.233.11:5555")
            self.assertEqual(claimed["p1"].structured_content["host_address"], "192.168.232.1")
            self.assertEqual(claimed["p1"].structured_content["network_mode"], "bridge")
            self.assertFalse(claimed["p1"].structured_content["isolated"])
            self.assertEqual(claimed["p2"].structured_content["adb_target"], "192.168.233.12:5555")

            # Claim up to the 5-session cap and verify actions across multiple claimed profiles.
            for name in ("p3", "p4", "p5"):
                result = await server.call_tool("waydroid_claim", {"profile": name})
                self.assertEqual(result.structured_content["profile"], name)

            for name in ("p1", "p5"):
                shell_result = await server.call_tool("android_shell", {"profile": name, "command": "id"})
                self.assertIn(f"{name}:shell -T id", shell_result.content[0].text)

            with self.assertRaisesRegex(ToolError, "Claim a test profile first"):
                await server.call_tool("android_shell", {"profile": "p6", "command": "id"})

            # A 6th distinct claim (named or unnamed) is blocked, while re-claiming p1 still works.
            with self.assertRaisesRegex(ToolError, "5 claimed profiles"):
                await server.call_tool("waydroid_claim", {"profile": "p6"})
            with self.assertRaisesRegex(ToolError, "5 claimed profiles"):
                await server.call_tool("waydroid_claim", {})
            reclaimed = await server.call_tool("waydroid_claim", {"profile": "p1"})
            self.assertEqual(reclaimed.structured_content["profile"], "p1")

            # Selective release frees one slot without stopping the remaining four.
            released = await server.call_tool("waydroid_release", {"profile": "p3"})
            self.assertEqual(released.content[0].text, "p3 released.")
            self.assertIsNone(wmlease.owner("inst3"))
            self.assertEqual(wmlease.owner("inst1"), "agy")
            self.assertEqual(profiles["p1"]["state"], "active")
            self.assertEqual(profiles["p3"]["state"], "inactive")

            sixth = await server.call_tool("waydroid_claim", {"profile": "p6"})
            self.assertEqual(sixth.structured_content["profile"], "p6")

            # Omitting profile releases all five active reservations.
            bulk = await server.call_tool("waydroid_release", {})
            for name in ("p1", "p2", "p4", "p5", "p6"):
                self.assertIn(name, bulk.content[0].text)
                self.assertEqual(profiles[name]["state"], "inactive")
            for idx in range(1, 7):
                self.assertIsNone(wmlease.owner(f"inst{idx}"))

            empty = await server.call_tool("waydroid_release", {})
            self.assertEqual(empty.content[0].text, "No profile is reserved.")

            # Verify MCP instructions and tool schemas advertise bridged and isolated instances.
            self.assertIn("bridged", server.instructions.lower())
            self.assertIn("isolated", server.instructions.lower())
            tools = {tool.name: tool for tool in await server.list_tools()}
            for tool_name in ("waydroid_add_profile", "waydroid_claim", "waydroid_profile_action"):
                self.assertIn("bridged", tools[tool_name].description.lower())
                self.assertIn("isolated", tools[tool_name].description.lower())
                isolate_schema = tools[tool_name].input_schema["properties"]["isolate"]
                self.assertIn("bridged", isolate_schema["description"].lower())
                self.assertIn("isolated", isolate_schema["description"].lower())
                self.assertIn("adb", isolate_schema["description"].lower())

            # Verify isolate flag propagation in add, claim, and profile_action.
            await server.call_tool("waydroid_add_profile", {"profile": "agy-iso", "isolate": True})
            iso_claimed = await server.call_tool("waydroid_claim", {"profile": "agy-iso"})
            self.assertTrue(iso_claimed.structured_content["isolated"])
            self.assertEqual(iso_claimed.structured_content["network_mode"], "isolated")
            iso_shell = await server.call_tool("android_shell", {"profile": "agy-iso", "command": "id"})
            self.assertIn("agy-iso:shell -T id", iso_shell.content[0].text)
            with self.assertRaisesRegex(ToolError, "network isolation"):
                await server.call_tool("waydroid_claim", {"profile": "agy-iso", "isolate": False})
            await server.call_tool("waydroid_profile_action",
                                   {"profile": "agy-iso", "action": "restart", "isolate": False})
            self.assertFalse(profiles["agy-iso"]["isolated"])
            with self.assertRaisesRegex(ToolError, "Set isolate on a start or restart"):
                await server.call_tool("waydroid_profile_action",
                                       {"profile": "agy-iso", "action": "stop", "isolate": True})
            await server.call_tool("waydroid_release", {"profile": "agy-iso"})
            with self.assertRaisesRegex(ToolError, "not reserved"):
                await server.call_tool("waydroid_release", {"profile": "p6"})

        with patch.object(self.wm_mcp.anyio, "run_process", side_effect=fake_run):
            anyio.run(scenario)
        self.assertIn(("stop", "p3"), calls)

    def test_unnamed_claims_failed_boot_and_lifespan_cleanup(self):
        import anyio
        from mcp.server.mcpserver.exceptions import ToolError

        profiles = self.sample_profiles(["p1", "p2", "broken", "disp"], disposable=("broken", "disp"))
        fake_run, _ = self.make_fake_wmctl(profiles, fail_start=("broken",))
        server = self.wm_mcp.server_for(self.config, None, "agy")

        async def scenario():
            async with server._lowlevel_server.lifespan(server._lowlevel_server):
                with self.assertRaisesRegex(ToolError, "broken boot failed"):
                    await server.call_tool("waydroid_claim", {"profile": "broken"})
                self.assertIsNone(wmlease.owner("inst3"))

                first = await server.call_tool("waydroid_claim", {})
                second = await server.call_tool("waydroid_claim", {})
                self.assertEqual(first.structured_content["profile"], "p1")
                self.assertEqual(second.structured_content["profile"], "p2")
                # Failed boot and disposable profile do not block or satisfy unnamed claim.
                with self.assertRaisesRegex(ToolError, "No requested test profile"):
                    await server.call_tool("waydroid_claim", {})

            # Exiting server lifespan stops and unlocks every remaining reservation.
            self.assertEqual(profiles["p1"]["state"], "inactive")
            self.assertEqual(profiles["p2"]["state"], "inactive")
            self.assertIsNone(wmlease.owner("inst1"))
            self.assertIsNone(wmlease.owner("inst2"))

        with patch.object(self.wm_mcp.anyio, "run_process", side_effect=fake_run):
            anyio.run(scenario)

    def test_claim_retries_a_stalled_boot_once_and_explains_unavailable_profiles(self):
        import anyio
        from mcp.server.mcpserver.exceptions import ToolError

        profiles = self.sample_profiles(["agy-a", "agy-b", "agy-c"], disposable=("agy-a", "agy-b"))
        stalls = {"agy-a": 1, "agy-b": 2}
        fake_run, calls = self.make_fake_wmctl(profiles, stall_start=stalls)
        server = self.wm_mcp.server_for(self.config, None, "agy")

        async def scenario():
            claimed = await server.call_tool("waydroid_claim", {"profile": "agy-a"})
            self.assertEqual(claimed.structured_content["edition"], "vanilla")
            self.assertEqual([call[:2] for call in calls].count(("start", "agy-a")), 2)
            with self.assertRaisesRegex(ToolError, "failed to boot twice"):
                await server.call_tool("waydroid_claim", {"profile": "agy-b"})
            self.assertEqual(profiles["agy-b"]["state"], "inactive")
            self.assertIsNone(wmlease.owner("inst2"))
            with self.assertRaisesRegex(ToolError, "agy-x does not exist"):
                await server.call_tool("waydroid_claim", {"profile": "agy-x"})
            profiles["agy-c"]["state"] = "active"
            with self.assertRaisesRegex(ToolError, "agy-c is active outside this client"):
                await server.call_tool("waydroid_claim", {"profile": "agy-c"})
            added = await server.call_tool("waydroid_add_profile", {"name": "agy-new"})
            self.assertIn("agy-new added", str(added))
            with self.assertRaisesRegex(ToolError, "once"):
                await server.call_tool("waydroid_add_profile", {"profile": "agy-1", "name": "agy-2"})

        with patch.object(self.wm_mcp.anyio, "run_process", side_effect=fake_run):
            anyio.run(scenario)

    def test_mcp_requires_agent_name_and_prefix_and_auto_cleans_disposables(self):
        import anyio
        from mcp.server.mcpserver.exceptions import ToolError

        unnamed = run(ROOT / "wmctl", "--config", self.config, "mcp")
        self.assertEqual(unnamed.returncode, 2)
        invalid_agent = run(ROOT / "wmctl", "--config", self.config, "mcp", "--testing", "123")
        self.assertEqual(invalid_agent.returncode, 2)
        with self.assertRaisesRegex(ValueError, "agent name"):
            self.wm_mcp.server_for(self.config, None, None)
        with self.assertRaisesRegex(ValueError, "agent name"):
            self.wm_mcp.server_for(self.config, None, "")
        with self.assertRaisesRegex(ValueError, "cannot be combined"):
            self.wm_mcp.server_for(self.config, "p1", "agy")

        profiles = self.sample_profiles(["p1", "pre-disp"], disposable=("pre-disp",))
        fake_run, calls = self.make_fake_wmctl(profiles)
        server = self.wm_mcp.server_for(self.config, None, "Agy")

        async def scenario():
            async with server._lowlevel_server.lifespan(server._lowlevel_server):
                for bad_name in ("db-update-a", "agy", "agy-", "codex-task"):
                    with self.assertRaisesRegex(ToolError, "agy-"):
                        await server.call_tool("waydroid_add_profile", {"profile": bad_name})
                with self.assertRaisesRegex(ToolError, "disposable=true"):
                    await server.call_tool("waydroid_add_profile", {"profile": "agy-perm", "disposable": False})
                with self.assertRaisesRegex(ToolError, "testing=true"):
                    await server.call_tool("waydroid_add_profile", {"profile": "agy-nontest", "testing": False})

                await server.call_tool("waydroid_add_profile", {"profile": "agy-one"})
                with self.assertRaisesRegex(ToolError, "agy-"):
                    await server.call_tool("waydroid_rename_profile", {"profile": "p1", "new_name": "agy-p1"})
                with self.assertRaisesRegex(ToolError, "agy-"):
                    await server.call_tool("waydroid_rename_profile", {"profile": "agy-one", "new_name": "no-prefix"})
                await server.call_tool("waydroid_rename_profile", {"profile": "agy-one", "new_name": "agy-renamed"})

                claimed = await server.call_tool("waydroid_claim", {"profile": "agy-renamed"})
                self.assertEqual(claimed.structured_content["profile"], "agy-renamed")
                released = await server.call_tool("waydroid_release", {"profile": "agy-renamed"})
                self.assertEqual(released.content[0].text, "agy-renamed released and deleted.")
                self.assertNotIn("agy-renamed", profiles)

                # Explicit delete remains idempotent after release auto-cleanup.
                explicit = await server.call_tool("waydroid_delete_profile", {"profile": "agy-renamed"})
                self.assertIn("already deleted on release", explicit.content[0].text)

                # Pre-existing disposable and persistent profiles are not auto-deleted on release.
                await server.call_tool("waydroid_claim", {"profile": "p1"})
                await server.call_tool("waydroid_claim", {"profile": "pre-disp"})
                mixed = await server.call_tool("waydroid_release", {})
                self.assertIn("released.", mixed.content[0].text)
                self.assertIn("p1", profiles)
                self.assertIn("pre-disp", profiles)

                # Session-created disposables left claimed or unclaimed are deleted on server exit.
                await server.call_tool("waydroid_add_profile", {"profile": "agy-claimed"})
                await server.call_tool("waydroid_claim", {"profile": "agy-claimed"})
                await server.call_tool("waydroid_add_profile", {"profile": "agy-unclaimed"})

            self.assertNotIn("agy-claimed", profiles)
            self.assertNotIn("agy-unclaimed", profiles)
            self.assertIn("p1", profiles)
            self.assertIn("pre-disp", profiles)

        with patch.object(self.wm_mcp.anyio, "run_process", side_effect=fake_run):
            anyio.run(scenario)
        self.assertIn(("delete", "--testing-only", "--", "agy-renamed"), calls)
        self.assertIn(("delete", "--testing-only", "--", "agy-claimed"), calls)
        self.assertIn(("delete", "--testing-only", "--", "agy-unclaimed"), calls)

    def test_mcp_request_auto_deletes_idle_disposable_after_two_hours(self):
        import anyio

        config = self.root / "mcp-idle.toml"
        config.write_text("""\
[images]
directory = "/var/lib/waydroid/images"

[network]
subnet = "192.168.233.0/24"

[profiles.agy-stale]
instance = "wdcafe"
address = "192.168.233.8/24"
width = 640
height = 360
headless = true
imported_stock = false
testing = true
disposable = true

[profiles.agy-keep]
instance = "wma"
address = "192.168.233.11/24"
width = 640
height = 360
headless = true
imported_stock = false
testing = true
""")
        state_home = self.root / "state"
        fake_data = self.root / "disposable-data" / "wdcafe"
        fake_data.mkdir(parents=True)
        wrapper = self.root / "wmctl-wrapper"
        wrapper.write_text(f"""#!{sys.executable}
import shutil, sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, {str(ROOT)!r})
import wmlease, wmruntime, runpy
with patch("wmlease.lock_path", side_effect=lambda name: Path({str(self.root)!r}) / f"{{name}}.lock"), \\
     patch("wmruntime.systemd_status", return_value=("inactive", "dead", None)), \\
     patch("wmruntime.delete_disposable_state", side_effect=lambda inst: shutil.rmtree(Path({str(fake_data.parent)!r}) / inst.name, ignore_errors=True)):
    raise SystemExit(runpy.run_path({str(ROOT / 'wmctl')!r})["main"]())
""")
        wrapper.chmod(0o755)
        with patch.dict(os.environ, {"XDG_STATE_HOME": str(state_home)}):
            wmruntime.record_disposable_activity(
                wmruntime.Instance("wdcafe", os.getuid(), disposable=True),
                time.time() - wmruntime.DISPOSABLE_IDLE_SECONDS - 10,
            )
            server = self.wm_mcp.server_for(config, None, "agy")
            with patch.object(self.wm_mcp, "WMCTL", wrapper):
                response = anyio.run(server.call_tool, "waydroid_profiles", {})
        returned = [row["profile"] for row in response.structured_content["profiles"]]
        self.assertEqual(returned, ["agy-keep"])
        self.assertFalse(fake_data.exists())
        self.assertNotIn("agy-stale", tomllib.loads(config.read_text())["profiles"])


class AdbKeyTests(unittest.TestCase):
    def test_windowed_start_auto_trusts_host_adb_key_when_unconfigured(self):
        cli = runpy.run_path(str(ROOT / "wmctl"))
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = root / "profiles.toml"
            config.write_text(
                '[images]\ndirectory = "/var/lib/waydroid/images"\n'
                '[profiles.win]\ninstance = "wmwin"\naddress = "192.168.233.20/24"\n'
                'width = 800\nheight = 600\nheadless = false\n'
            )
            pub = root / "adbkey.pub"
            pub.write_text("dummy-pub\n")
            _, profiles = cli["load_profiles"](config)
            args = Mock(command="start", headless=None, width=None, height=None,
                        orientation=None, percent=None)
            with patch.object(cli["runtime"], "wayland_socket", return_value=Path("/run/user/1000/wayland-0")), \
                    patch.object(cli["runtime"], "default_adb_key", return_value=pub) as default_key, \
                    patch.object(cli["runtime"], "start") as start, \
                    patch.dict(cli, {"check_host": Mock(return_value=[(True, "ok")])}), \
                    redirect_stdout(io.StringIO()):
                cli["start_profile"](args, Path("/var/lib/waydroid/images"), profiles["win"])
            default_key.assert_called_once()
            self.assertEqual(default_key.call_args.kwargs, {"required": False})
            self.assertEqual(start.call_args.args[6], pub)

    def test_default_adb_key_is_optional_for_windowed_and_required_for_headless(self):
        instance = wmruntime.Instance("wma", os.getuid())
        with TemporaryDirectory() as home, \
                patch("pathlib.Path.home", return_value=Path(home)), \
                patch("shutil.which", return_value=None):
            self.assertIsNone(wmruntime.default_adb_key(instance, required=False))
            with self.assertRaisesRegex(ValueError, "install adb"):
                wmruntime.default_adb_key(instance, required=True)

    def test_write_container_config_sets_readable_adb_keys_and_adb_server_passes_home(self):
        import base64
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            pub = root / "adbkey.pub"
            encoded = base64.b64encode(b"x" * 524).decode("ascii")
            pub.write_text(f"{encoded} user@host\n")
            lxc_dir = root / "lxc"
            state_dir = root / "state"
            state_dir.mkdir()
            templates = root / "templates"
            templates.mkdir()
            for name in ("config_base", "config_3", "config_4"):
                (templates / name).write_text("")
            instance = wmruntime.Instance("wma", os.getuid())
            network = wmruntime.Network(IPv4Network("192.168.233.0/24"), os.getuid())
            with patch.object(wmruntime.Instance, "lxc", new_callable=PropertyMock, return_value=lxc_dir), \
                    patch.object(wmruntime.Instance, "state", new_callable=PropertyMock, return_value=state_dir), \
                    patch("wmruntime.WAYDROID_CONFIGS", templates), \
                    patch("wmandroid.render_device", return_value=(None, None)):
                wmruntime.write_container_config(
                    instance, root / "rootfs", root / "binder", "cgroup",
                    800, 600, root / "wayland-0", pub, None, network, IPv4Address("192.168.233.11"),
                )
            key_file = lxc_dir / "wma" / "adb_keys"
            self.assertEqual(key_file.read_text(), f"{encoded}\n")
            self.assertEqual(key_file.stat().st_mode & 0o777, 0o644)
            self.assertIn("adb_keys none bind,ro,create=file 0 0", (lxc_dir / "wma" / "config").read_text())

            sock = root / "adb" / "server.sock"
            with patch.object(wmruntime.Instance, "adb_socket", new_callable=PropertyMock, return_value=sock), \
                    patch("os.chown"), \
                    patch("subprocess.Popen") as popen:
                wmruntime.start_adb_server(instance, "/usr/bin/adb", "/tmp/vendor_key")
            env = popen.call_args.kwargs["env"]
            self.assertIn("HOME", env)
            self.assertEqual(env["ADB_VENDOR_KEYS"], "/tmp/vendor_key")

    def test_write_container_config_strips_meta_keys_for_wayland_keyboard(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            rootfs = root / "rootfs"
            generic = rootfs / "system/usr/keylayout/Generic.kl"
            generic.parent.mkdir(parents=True)
            generic.write_text(
                "key 2     1\n"
                "key 125   META_LEFT\n"
                "key 126   META_RIGHT\n"
                "key 583   ASSIST\n"
                "# key 125 keep comment\n"
            )
            lxc_dir = root / "lxc"
            state_dir = root / "state"
            state_dir.mkdir()
            templates = root / "templates"
            templates.mkdir()
            for name in ("config_base", "config_3", "config_4"):
                (templates / name).write_text("")
            instance = wmruntime.Instance("wma", os.getuid())
            network = wmruntime.Network(IPv4Network("192.168.233.0/24"), os.getuid())
            with patch.object(wmruntime.Instance, "lxc", new_callable=PropertyMock, return_value=lxc_dir), \
                    patch.object(wmruntime.Instance, "state", new_callable=PropertyMock, return_value=state_dir), \
                    patch("wmruntime.WAYDROID_CONFIGS", templates), \
                    patch("wmandroid.render_device", return_value=(None, None)):
                wmruntime.write_container_config(
                    instance, rootfs, root / "binder", "cgroup",
                    800, 600, root / "wayland-0", None, None, network, IPv4Address("192.168.233.11"),
                )
            layout = lxc_dir / "wma" / "wayland_keyboard.kl"
            self.assertEqual(layout.stat().st_mode & 0o777, 0o644)
            content = layout.read_text()
            self.assertIn("key 2     1\n", content)
            self.assertIn("key 583   ASSIST\n", content)
            self.assertIn("# key 125 keep comment\n", content)
            self.assertNotIn("META_LEFT", content)
            self.assertNotIn("META_RIGHT", content)
            self.assertIn(
                "system/usr/keylayout/wayland_keyboard.kl none bind,ro,create=file 0 0",
                (lxc_dir / "wma" / "config").read_text(),
            )


class HelperTests(unittest.TestCase):
    def request(self, **changes):
        base = {"instance": "wma", "disposable": False, "images": "/var/lib/waydroid/images",
                "address": "192.168.233.11/24", "width": 480, "height": 800, "display": "",
                "adb_key": "", "adb_binary": "", "adb_vendor_keys": "", "magisk": True,
                "compositor": "/usr/bin/true", "imported_stock": False, "media_percent": None,
                "play_services": True, "isolated": False}
        return base | changes

    def test_start_request_validation_rejects_unsafe_values(self):
        with patch("wmruntime.require_images"):
            result = wmruntime.validate_start_request(1000, self.request())
            self.assertEqual(str(result["address"]), "192.168.233.11/24")
            for changes in ({"instance": "../x"}, {"address": "8.8.8.0/24"},
                            {"address": "192.168.233.0/24"}, {"address": "192.168.232.3/24"},
                            {"address": "10.0.0.5/16"},
                            {"width": 0}, {"height": "720"}, {"media_percent": 101},
                            {"disposable": True}, {"compositor": "relative/gamescope"},
                            {"compositor": "", "display": ""}, {"adb_vendor_keys": "a\nb"},
                            {"magisk": "yes"}, {"play_services": "no"}, {"isolated": "yes"}):
                with self.subTest(changes=changes), self.assertRaises(ValueError):
                    wmruntime.validate_start_request(1000, self.request(**changes))
            with self.assertRaises(ValueError):
                wmruntime.validate_start_request(1000, self.request() | {"extra": 1})

    def test_start_request_rejects_files_the_caller_cannot_read_and_user_images(self):
        with TemporaryDirectory() as temporary:
            private = Path(temporary) / "key.pub"
            private.write_text("x")
            private.chmod(0o600)
            with patch("wmruntime.require_images"), self.assertRaises(ValueError):
                wmruntime.validate_start_request(os.getuid() + 1, self.request(adb_key=str(private)))
            images = Path(temporary) / "images"
            images.mkdir()
            with self.assertRaises(ValueError):
                wmruntime.require_images(images)

    def test_failed_start_reports_the_service_error_from_the_journal(self):
        instance = wmruntime.Instance("wd6a7d", 1000, disposable=True)
        journal = ("lxc-start wd6a7d INFO\nwmctl: Android did not boot with 192.168.233.4/23 within 130 seconds\n"
                   "wmctl-1000-wd6a7d.service: Failed with result 'exit-code'.")
        with patch("wmruntime.output", return_value=journal) as output:
            self.assertEqual(wmruntime.failure_reason(instance, 1765412878.5),
                             "Android did not boot with 192.168.233.4/23 within 130 seconds")
        self.assertIn("--since=@1765412878", output.call_args.args)
        with patch("wmruntime.output", return_value="no errors"):
            self.assertIsNone(wmruntime.failure_reason(instance, 0))

    def test_helper_requires_root_and_takes_the_caller_from_sudo_or_pkexec(self):
        with patch("os.geteuid", return_value=1000), self.assertRaises(ValueError):
            wmruntime.helper_main(["stop", "wma"])
        with patch.dict(os.environ, {"SUDO_UID": "1000"}, clear=True):
            self.assertEqual(wmruntime.caller_uid(), 1000)
        with patch.dict(os.environ, {"PKEXEC_UID": "1001"}, clear=True):
            self.assertEqual(wmruntime.caller_uid(), 1001)
        with patch.dict(os.environ, {"SUDO_UID": "0"}, clear=True), self.assertRaises(ValueError):
            wmruntime.caller_uid()
        with patch("os.geteuid", return_value=0), \
                patch.dict(os.environ, {"SUDO_UID": str(os.getuid())}, clear=True):
            for argv in (["stop", "../x"], ["exec", "wma", "../../bin/sh"], ["mount", "wma"]):
                with self.subTest(argv=argv), self.assertRaises(ValueError):
                    wmruntime.helper_main(argv)

    def test_escalation_prefers_passwordless_rules_then_interactive_prompts(self):
        which = {"sudo": "/usr/bin/sudo", "pkexec": "/usr/bin/pkexec"}.get
        with patch("shutil.which", side_effect=which), patch("sys.stdin") as stdin:
            stdin.isatty.return_value = False
            with patch("wmruntime.sudo_allows_helper", return_value=True):
                self.assertEqual(next(wmruntime.escalation_modes())[0], ["/usr/bin/sudo", "-n", "--"])
            with patch("wmruntime.sudo_allows_helper", return_value=False), \
                    patch("wmruntime.root_owned", return_value=True), \
                    patch.object(Path, "is_file", return_value=True):
                self.assertEqual(next(wmruntime.escalation_modes())[0], ["/usr/bin/pkexec"])
            stdin.isatty.return_value = True
            with patch("wmruntime.sudo_allows_helper", return_value=False), \
                    patch("wmruntime.root_owned", return_value=False):
                self.assertEqual(next(wmruntime.escalation_modes())[0], ["/usr/bin/sudo", "--"])
        with patch("shutil.which", return_value=None):
            self.assertIsNone(next(wmruntime.escalation_modes(), None))

    def test_helper_delete_instance_removes_persistent_state_and_rejects_unsafe_targets(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            state = root / "wma"
            (state / "data").mkdir(parents=True)
            (state / "data" / "app.bin").write_text("payload")
            runtime_dir = root / "run-wma"
            bridge_dir = root / "no-bridge"
            with patch("os.geteuid", return_value=0), \
                    patch.dict(os.environ, {"SUDO_UID": str(os.getuid())}, clear=True), \
                    patch("wmruntime.systemd_status", return_value=("inactive", "dead", None)), \
                    patch.object(wmruntime.Instance, "state", new_callable=PropertyMock, return_value=state), \
                    patch.object(wmruntime.Instance, "runtime", new_callable=PropertyMock, return_value=runtime_dir), \
                    patch.object(wmruntime.Instance, "bridge", new_callable=PropertyMock, return_value=str(bridge_dir)):
                self.assertEqual(wmruntime.helper_main(["delete-instance", "wma"]), 0)
                self.assertFalse(state.exists())

                target = root / "real"
                target.mkdir()
                link = root / "link"
                link.symlink_to(target)
                with patch.object(wmruntime.Instance, "state", new_callable=PropertyMock, return_value=link), \
                        self.assertRaisesRegex(ValueError, "redirected path"):
                    wmruntime.helper_main(["delete-instance", "wma"])

                with self.assertRaisesRegex(ValueError, "valid instance name"):
                    wmruntime.helper_main(["delete-instance", "disposable"])
                with self.assertRaisesRegex(ValueError, "invalid persistent instance"):
                    wmruntime.remove_instance_state(wmruntime.Instance("wd1234", os.getuid(), disposable=True))


class DashboardTests(unittest.TestCase):
    def setUp(self):
        import wmui
        self.wmui = wmui
        with patch("wmui.Dashboard.describe_escalation", return_value={"mode": "test", "passwordless": True}):
            self.dashboard = wmui.Dashboard(FIXTURE)
        self.submitted = []
        self.dashboard.submit = lambda profile, action, argv, **kw: self.submitted.append((action, argv, kw)) or {}

    def test_actions_map_to_validated_wmctl_arguments(self):
        board = self.dashboard
        board.action("phone", "start", {"mode": "window", "width": 1080, "height": 0,
                                        "orientation": "portrait", "volume": 40})
        board.action("phone", "restart", {"mode": "headless", "mute": True})
        board.action("phone", "attach", {})
        board.action("phone", "enable", {"now": True})
        board.action("phone", "volume", {"mute": True})
        board.add({"name": "tab", "width": 1280, "height": 800, "headless": False, "testing": True,
                   "disposable": True})
        board.add({"name": "home", "import_stock": True, "testing": True})
        self.assertEqual([argv for _, argv, _ in self.submitted], [
            ["start", "phone", "--window", "--width", "1080", "--height", "0", "--orientation", "portrait",
             "--volume", "40"],
            ["restart", "phone", "--headless", "--mute"],
            ["attach", "phone"], ["enable", "phone", "--now"], ["volume", "phone", "--mute"],
            ["add", "tab", "--width", "1280", "--height", "800", "--window", "--testing", "--disposable"],
            ["import-stock", "home", "--width", "1280", "--height", "720", "--headless"],
        ])
        self.assertTrue(self.submitted[2][2].get("detach"))
        for call in (lambda: board.action("phone", "start", {"width": 0}),
                     lambda: board.action("phone", "volume", {"percent": 101}),
                     lambda: board.action("phone", "rename", {"new_name": "Bad Name"}),
                     lambda: board.action("phone", "format", {}),
                     lambda: board.add({"name": "--config"})):
            with self.assertRaises(ValueError):
                call()

    def test_cgroup_counters_and_bridge_ports(self):
        with TemporaryDirectory() as temporary:
            group = Path(temporary) / "system.slice/wmctl-1000-wma.service"
            group.mkdir(parents=True)
            (group / "cpu.stat").write_text("usage_usec 2500000\nuser_usec 2000000\n")
            (group / "memory.current").write_text("1073741824\n")
            (group / "pids.current").write_text("812\n")
            (group / "io.stat").write_text("259:0 rbytes=4096 wbytes=8192 rios=1\n8:0 rbytes=10 wbytes=0\n")
            real = Path

            def fake_path(*parts):
                if parts and str(parts[0]) == "/sys/fs/cgroup":
                    return real(temporary)
                return real(*parts)

            with patch("wmui.Path", side_effect=fake_path):
                counters = self.wmui.read_cgroup("/system.slice/wmctl-1000-wma.service")
        self.assertEqual(counters["cpu_usec"], 2500000)
        self.assertEqual(counters["memory"], 1073741824)
        self.assertIsNone(counters["memory_peak"])
        self.assertEqual((counters["io_read"], counters["io_write"], counters["pids"]), (4106, 8192, 812))
        self.assertEqual(self.wmui.guest_mac("192.168.233.11/24"), "02:00:c0:a8:e9:0b")
        fdb = json.dumps([{"mac": "02:00:C0:A8:E9:0B", "ifname": "vethAbc"},
                          {"mac": "aa:bb:cc:dd:ee:ff", "ifname": "wmbr1"}])
        with patch("shutil.which", return_value="/usr/bin/bridge"), \
                patch("wmui.Path.exists", return_value=True), \
                patch("subprocess.run", return_value=Mock(stdout=fdb)):
            self.assertEqual(self.wmui.bridge_ports({"wmbr1"}), {"02:00:c0:a8:e9:0b": "vethAbc"})

    def test_server_requires_token_and_local_host_header(self):
        import http.client
        import threading
        self.wmui.Handler.dashboard = self.dashboard
        self.dashboard.snapshot = lambda: {"profiles": []}
        server = self.wmui.ThreadingHTTPServer(("127.0.0.1", 0), self.wmui.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_address[1]
        try:
            def request(path, headers, method="GET", body=None):
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                connection.request(method, path, body=body, headers=headers)
                response = connection.getresponse()
                response.read()
                return response.status
            host = {"Host": f"127.0.0.1:{port}"}
            token = {"X-Token": self.dashboard.token}
            self.assertEqual(request("/api/state", host), 403)
            self.assertEqual(request("/api/state", {**host, "X-Token": "wrong"}), 403)
            self.assertEqual(request("/api/state", {"Host": f"attacker.test:{port}", **token}), 421)
            self.assertEqual(request("/api/state", {**host, **token}), 200)
            self.assertEqual(request("/", host), 403)
            self.assertEqual(request(f"/?token={self.dashboard.token}", host), 200)
            self.assertEqual(request("/api/profiles/phone/stop", {**host, **token, "Content-Type": "text/plain"},
                                     "POST", "{}"), 400)
            self.assertEqual(request("/api/profiles/phone/stop", {**host, **token, "Content-Type": "application/json"},
                                     "POST", "{}"), 202)
            with TemporaryDirectory() as temporary:
                state = Path(temporary) / "ui.json"
                config = str(self.dashboard.config)
                live = f"http://127.0.0.1:{port}/?token={self.dashboard.token}"
                with patch("wmui.state_file", return_value=state):
                    # A live server answering with the recorded token is reused.
                    state.write_text(json.dumps({"pid": 1, "url": live, "config": config}))
                    self.assertEqual(self.wmui.running_instance(self.dashboard.config), live)
                    # A stale file whose PID exists but whose server is gone, or answers with another
                    # token, must not block a new launch.
                    state.write_text(json.dumps({"pid": os.getpid(), "config": config,
                                                 "url": f"http://127.0.0.1:{port}/?token=stale"}))
                    self.assertIsNone(self.wmui.running_instance(self.dashboard.config))
                    with socket.socket() as probe:
                        probe.bind(("127.0.0.1", 0))
                        closed = probe.getsockname()[1]
                    state.write_text(json.dumps({"pid": os.getpid(), "config": config,
                                                 "url": f"http://127.0.0.1:{closed}/?token=x"}))
                    self.assertIsNone(self.wmui.running_instance(self.dashboard.config))
                    state.write_text(json.dumps({"pid": 1, "url": live, "config": "/other.toml"}))
                    self.assertIsNone(self.wmui.running_instance(self.dashboard.config))
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
