# /// script
# requires-python = ">=3.11"
# dependencies = ["mcp>=2.3,<3"]
# ///
"""Local MCP tools for managing and using Waydroid Manager profiles."""

import argparse
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import subprocess
from typing import Annotated, Literal

import anyio
from mcp.server import MCPServer
from mcp.server.mcpserver import Image
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field
import wmlease

WMCTL = Path(__file__).resolve().with_name("wmctl")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_TESTING_SESSIONS = 5
Orientation = Literal["portrait", "landscape"]


def launch_options(headless, width, height, orientation, volume, isolate=None):
    options = []
    if headless is not None:
        options.append("--headless" if headless else "--window")
    if isolate is not None:
        options.append("--isolate" if isolate else "--bridge")
    for flag, value in (("--width", width), ("--height", height), ("--orientation", orientation),
                        ("--volume", volume)):
        if value is not None:
            options.extend((flag, str(value)))
    return options


CLAIM_FIELDS = ("profile", "adb_target", "host_address", "gateway", "network_mode", "isolated",
                "width", "height", "headless", "edition")


def command_text(output):
    text = output.decode(errors="replace")
    if len(text) > 32000:
        return text[:32000] + "\n[output truncated]"
    return text.strip()


def server_for(config, allowed_profile, testing_agent):
    if allowed_profile is not None and testing_agent is not None:
        raise ValueError("--profile and --testing cannot be combined")
    if allowed_profile is None and not testing_agent:
        raise ValueError("an agent name (--testing AGENT) or --profile is required")
    if allowed_profile is not None and not allowed_profile:
        raise ValueError("--profile requires a profile name")
    agent_prefix = wmlease.agent_prefix(testing_agent) if testing_agent is not None else None

    state_gate = anyio.Lock()
    reservations: dict[str, int] = {}
    claiming: set[str] = set()
    created_disposables: set[str] = set()
    auto_deleted: set[str] = set()
    profile_locks: dict[str, anyio.Lock] = {}

    def profile_gate(profile):
        return profile_locks.setdefault(profile, anyio.Lock())

    def require_agent_profile_name(profile):
        if (not profile.startswith(agent_prefix)
                or len(profile) <= len(agent_prefix)
                or not any(ch.isalnum() for ch in profile[len(agent_prefix):])):
            raise ToolError(
                f"Profile name {profile!r} must start with your agent name prefix {agent_prefix!r} "
                f"(for example, {agent_prefix}task)."
            )

    async def cleanup_unclaimed_disposables():
        async with state_gate:
            remaining = sorted(created_disposables)
        for name in remaining:
            async with profile_gate(name):
                async with state_gate:
                    if name in reservations or name not in created_disposables:
                        continue
                await wmctl("stop", name, timeout=50, check=False)
                result = await wmctl("delete", "--testing-only", "--", name, timeout=130, check=False)
                if result.returncode == 0:
                    async with state_gate:
                        created_disposables.discard(name)
                        auto_deleted.add(name)

    @asynccontextmanager
    async def lifespan(_server):
        try:
            yield
        finally:
            with anyio.CancelScope(shield=True):
                await release(stop_required=False)
                await cleanup_unclaimed_disposables()

    mcp = MCPServer(
        "Waydroid Manager",
        lifespan=lifespan,
        instructions=(
            f"Up to {MAX_TESTING_SESSIONS} test profiles can be claimed and used in parallel. "
            f"For a fresh Android instance, call waydroid_add_profile with a name starting with "
            f"{agent_prefix!r} (for example, {agent_prefix}task) and disposable=true, then pass that "
            "name to waydroid_claim and use its ADB serial. "
            "Call waydroid_release with the profile name (or omit it to release all claimed "
            "profiles) when done; session-created disposable profiles are stopped and deleted "
            "automatically on release or server exit, or can be removed explicitly with "
            "waydroid_delete_profile. Persistent testing profiles can also be claimed and released. "
            "You can create either bridged or isolated instances: bridge mode is the default "
            "(isolate=false; laptop and Waydroid subnet can ping and access each other's services "
            "— host_address is the fixed laptop IP, e.g. 192.168.232.1, and gateway forwards "
            "laptop 127.0.0.1 loopback services), while isolate=true creates an isolated instance "
            "blocked from accessing the laptop (ADB, DHCP, and internet/DNS still work). Pass "
            "isolate=true or isolate=false on waydroid_add_profile, waydroid_claim, or "
            "waydroid_profile_action (start/restart)."
            if testing_agent else
            f"This server exposes only {allowed_profile!r}. Profiles default to bridge mode "
            "(isolate=false: laptop and Waydroid can ping and access each other's services via "
            "host_address/gateway); pass isolate=true on waydroid_profile_action (start/restart) "
            "to isolate the instance from the laptop while keeping ADB working."
        ),
    )

    def check_profile(profile):
        if allowed_profile is not None and profile != allowed_profile:
            raise ToolError(f"This server exposes only {allowed_profile!r}.")
        if testing_agent and profile not in reservations:
            raise ToolError("Claim a test profile first and use a profile returned by waydroid_claim.")

    async def wmctl(*args, timeout=45, check=True):
        command = [WMCTL, "--config", config, *args]
        try:
            with anyio.fail_after(timeout):
                result = await anyio.run_process(command, stdin=subprocess.DEVNULL, check=False)
        except TimeoutError as error:
            raise ToolError(f"wmctl {args[0]} timed out after {timeout} seconds") from error
        except OSError as error:
            raise ToolError(str(error)) from error
        if check and result.returncode != 0:
            message = command_text(result.stderr or result.stdout)
            raise ToolError(message or f"wmctl {args[0]} exited with code {result.returncode}")
        return result

    async def get_status(profile=None, *, full=False):
        selected = (profile,) if profile else ()
        result = await wmctl("status", "--json", *(() if full else ("--brief",)), *selected, timeout=30)
        return json.loads(result.stdout)

    async def release_one(profile, *, stop_required):
        async with profile_gate(profile):
            async with state_gate:
                fd = reservations.get(profile)
            if fd is None:
                return None, False
            try:
                await wmctl("stop", profile, timeout=50, check=stop_required)
            except ToolError:
                if stop_required:
                    raise
            async with state_gate:
                current_fd = reservations.pop(profile, None)
                if current_fd is not None:
                    os.close(current_fd)
                should_delete = profile in created_disposables
            deleted = False
            if should_delete:
                result = await wmctl("delete", "--testing-only", "--", profile,
                                     timeout=130, check=stop_required)
                if result.returncode == 0:
                    async with state_gate:
                        created_disposables.discard(profile)
                        auto_deleted.add(profile)
                    deleted = True
            return profile, deleted

    async def release(profile=None, *, stop_required):
        if profile is not None:
            async with state_gate:
                if profile not in reservations:
                    raise ToolError(f"{profile} is not reserved by this client.")
            released, deleted = await release_one(profile, stop_required=stop_required)
            return ([released] if released else []), ([released] if deleted else [])
        async with state_gate:
            targets = list(reservations)
        if not targets:
            return [], []
        released = []
        deleted = []
        errors = []

        async def run_release(name):
            try:
                result, was_deleted = await release_one(name, stop_required=stop_required)
            except ToolError as error:
                errors.append(error)
            else:
                if result is not None:
                    released.append(result)
                    if was_deleted:
                        deleted.append(result)

        async with anyio.create_task_group() as group:
            for name in targets:
                group.start_soon(run_release, name)
        if errors:
            if len(errors) == 1:
                raise errors[0]
            raise ToolError("; ".join(str(error) for error in errors))
        return released, deleted

    async def adb(profile, *args, timeout=45):
        state = await wmctl("adb", profile, "get-state", timeout=10, check=False)
        if state.returncode or state.stdout.strip() != b"device":
            connection = await wmctl("adb", profile, timeout=15)
            message = command_text(connection.stdout + connection.stderr)
            if "failed to authenticate" in message.lower():
                raise ToolError("ADB needs approval in this Android window or an adb_public_key "
                                "configured for this profile.")
            await wmctl("adb", profile, "wait-for-device", timeout=12)
        return await wmctl("adb", profile, *args, timeout=timeout)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True), structured_output=True)
    async def waydroid_profiles() -> dict[str, list[dict[str, str | int | float | bool | None]]]:
        """Show profile availability, reservations, runtime state, ADB targets, network_mode ('bridge' or 'isolated'), host_address, gateway, image edition, Android/LineageOS/Magisk versions, the latest Waydroid image, and CPU/RAM use."""
        profiles = await get_status(allowed_profile, full=True)
        return {"profiles": [profile for profile in profiles if not testing_agent or profile["testing"]]}

    if testing_agent:
        async def refresh_claimed(name, options, width, height, orientation, volume, isolate):
            status, = await get_status(name)
            if status["state"] == "inactive":
                await start_with_retry(name, options)
                status, = await get_status(name)
            elif width is not None or height is not None or orientation:
                raise ToolError("Use waydroid_profile_action restart to resize the running test profile.")
            elif volume is not None:
                raise ToolError("Use waydroid_volume to change audio on the running test profile.")
            elif isolate is not None and status.get("isolated") != isolate:
                raise ToolError("Use waydroid_profile_action restart to change network isolation on the running test profile.")
            return {key: status[key] for key in CLAIM_FIELDS if key in status}

        async def reserve_candidate(profile, height):
            async with state_gate:
                if profile is not None and profile in reservations:
                    return None
                if len(reservations) + len(claiming) >= MAX_TESTING_SESSIONS:
                    active = ", ".join(sorted(set(reservations) | claiming))
                    raise ToolError(
                        f"Release one of the {MAX_TESTING_SESSIONS} claimed profiles ({active}) "
                        "before claiming another."
                    )
                for candidate in await get_status():
                    name = candidate["profile"]
                    if name in reservations or name in claiming:
                        continue
                    free = candidate["testing"] and candidate["state"] == "inactive" and not candidate["reserved_by"]
                    if (not free or (profile is not None and profile != name)
                            or (profile is None and candidate["disposable"])
                            or (not candidate["available"] and not height)):
                        continue
                    fd = wmlease.reserve(candidate["instance"], testing_agent)
                    if fd is None:
                        continue
                    try:
                        current = next((row for row in await get_status()
                                        if row["profile"] == name and row["instance"] == candidate["instance"]),
                                       None)
                        if current is None or not current["testing"] or current["state"] != "inactive":
                            os.close(fd)
                            continue
                    except BaseException:
                        os.close(fd)
                        raise
                    claiming.add(name)
                    return name, fd
                if profile is not None:
                    raise ToolError(unavailable_reason(profile, await get_status()))
                raise ToolError("No requested test profile is available. Use waydroid_profiles to check availability.")

        def unavailable_reason(profile, rows):
            row = next((row for row in rows if row["profile"] == profile), None)
            if row is None:
                return (f"{profile} does not exist. Create it with waydroid_add_profile "
                        "(profile name and disposable=true), then claim it.")
            if not row["testing"]:
                return f"{profile} is not a testing profile."
            if row["reserved_by"]:
                return f"{profile} is reserved by {row['reserved_by']}."
            if row["state"] != "inactive":
                return f"{profile} is {row['state']} outside this client; wait for it to stop or claim another."
            if profile in claiming:
                return f"{profile} is already being claimed by this client."
            return f"{profile} is not available: pass a height (work-area height is unavailable)."

        async def start_with_retry(name, options):
            # A fresh profile occasionally stalls in its first boot; the second start
            # normally succeeds. Retry once when the profile service itself failed.
            try:
                await wmctl("start", name, *options, timeout=255)
            except ToolError as first:
                if "Job for " not in str(first):
                    raise
                status, = await get_status(name)
                if status["state"] != "inactive":
                    raise
                try:
                    await wmctl("start", name, *options, timeout=255)
                except ToolError as second:
                    raise ToolError(f"{name} failed to boot twice.\nFirst attempt: {first}\n"
                                    f"Second attempt: {second}") from second

        async def boot_claimed(name, fd, options):
            try:
                await start_with_retry(name, options)
                async with state_gate:
                    reservations[name] = fd
                current, = await get_status(name)
                return {key: current[key] for key in CLAIM_FIELDS if key in current}
            finally:
                with anyio.CancelScope(shield=True):
                    async with state_gate:
                        claiming.discard(name)
                        if name not in reservations:
                            os.close(fd)

        @mcp.tool(structured_output=True)
        async def waydroid_claim(
            profile: str | None = None,
            headless: bool = True,
            width: int | None = None,
            height: int | None = None,
            orientation: Orientation | None = None,
            volume: int | None = None,
            isolate: Annotated[
                bool | None,
                Field(
                    description=(
                        "Network mode override for this boot: false = bridged (default; laptop "
                        "and Waydroid can ping and reach each other's services via host_address "
                        "and gateway), true = isolated (blocks Waydroid from accessing the laptop "
                        "while keeping ADB, DHCP, and internet working), null = use profile setting."
                    )
                ),
            ] = None,
        ) -> dict[str, str | int | bool]:
            """Reserve and boot a free test profile (up to 5 concurrently). Pass the exact name for a disposable profile.
            Supports both bridged (default, isolate=false; returns host_address/gateway for laptop access) and
            isolated (isolate=true; blocks laptop access while keeping ADB working) boots."""
            options = launch_options(headless, width, height, orientation, volume, isolate)
            if profile is not None:
                async with profile_gate(profile):
                    reserved = await reserve_candidate(profile, height)
                    if reserved is None:
                        return await refresh_claimed(profile, options, width, height, orientation, volume, isolate)
                    name, fd = reserved
                    return await boot_claimed(name, fd, options)
            name, fd = await reserve_candidate(None, height)
            async with profile_gate(name):
                return await boot_claimed(name, fd, options)

        @mcp.tool()
        async def waydroid_release(profile: str | None = None) -> str:
            """Stop and release one claimed test profile, or all claimed profiles when profile is omitted. Auto-deletes session-created disposable profiles."""
            released, deleted = await release(profile, stop_required=True)
            if not released:
                return "No profile is reserved."
            if deleted == released:
                return f"{', '.join(released)} released and deleted."
            if deleted:
                return f"{', '.join(released)} released ({', '.join(deleted)} deleted)."
            return f"{', '.join(released)} released."

    @mcp.tool()
    async def waydroid_profile_action(
        profile: str,
        action: Literal["start", "stop", "restart"],
        headless: bool | None = None,
        width: int | None = None,
        height: int | None = None,
        orientation: Orientation | None = None,
        volume: int | None = None,
        isolate: Annotated[
            bool | None,
            Field(
                description=(
                    "Network mode for start/restart: false = bridged (laptop and Waydroid can "
                    "ping and access each other's services), true = isolated (blocks Waydroid "
                    "from accessing the laptop while keeping ADB working), null = keep profile/current mode."
                )
            ),
        ] = None,
    ) -> str:
        """Start, stop or restart a profile. Start and restart accept display options, media volume (0–100), and isolate (false for bridged mode, true for isolated mode with ADB still working)."""
        async with profile_gate(profile):
            async with state_gate:
                check_profile(profile)
            if action == "stop" and volume is not None:
                raise ToolError("Set volume on a start or restart, or use waydroid_volume.")
            if action == "stop" and isolate is not None:
                raise ToolError("Set isolate on a start or restart.")
            options = launch_options(headless, width, height, orientation, volume, isolate) if action != "stop" else ()
            result = await wmctl(action, profile, *options, timeout=305)
        return command_text(result.stdout) or f"{profile} stopped."

    @mcp.tool()
    async def waydroid_volume(profile: str, volume: int | None = None) -> str:
        """Read Android media volume, or set it to 0–100 percent. Set 0 to mute."""
        async with profile_gate(profile):
            async with state_gate:
                check_profile(profile)
            level = (str(volume),) if volume is not None else ()
            result = await wmctl("volume", profile, *level)
        return command_text(result.stdout)

    if allowed_profile is None:
        @mcp.tool()
        async def waydroid_add_profile(
            profile: str | None = None,
            width: int = 1280,
            height: int = 720,
            headless: bool = True,
            address: str | None = None,
            testing: bool = True,
            disposable: bool = True,
            gapps: bool = False,
            isolate: Annotated[
                bool,
                Field(
                    description=(
                        "Create a bridged (false, default) or isolated (true) instance. "
                        "Bridged instances can ping and access laptop services via host_address/gateway "
                        "and the laptop can reach their services; isolated instances cannot access the "
                        "laptop while keeping ADB, DHCP, and internet working."
                    )
                ),
            ] = False,
            name: str | None = None,
        ) -> str:
            """Create a bridged (default, isolate=false) or isolated (isolate=true) disposable profile prefixed with your agent name.
            Auto-deleted on release or server exit. Boots VANILLA by default (gapps=true boots GAPPS).
            Bridged profiles can ping and reach laptop services via host_address/gateway; isolated profiles
            cannot access the laptop while keeping ADB working. `name` is accepted as an alias of `profile`."""
            if profile is None or name is not None and name != profile:
                if profile is not None:
                    raise ToolError("Pass the new profile name once, as profile.")
                profile = name
            if not profile:
                raise ToolError("Pass the new profile name as profile, for example "
                                f"{agent_prefix}task.")
            require_agent_profile_name(profile)
            if not testing:
                raise ToolError("Testing agents must create testing profiles (testing=true).")
            if not disposable:
                raise ToolError("Testing agents must create disposable profiles (disposable=true).")
            options = ["--width", str(width), "--height", str(height)]
            options.append("--headless" if headless else "--window")
            if address:
                options.extend(("--address", address))
            options.extend(("--testing", "--disposable"))
            if gapps:
                options.append("--gapps")
            if isolate:
                options.append("--isolate")
            async with profile_gate(profile):
                result = await wmctl("add", *options, "--", profile)
                async with state_gate:
                    created_disposables.add(profile)
                    auto_deleted.discard(profile)
            return command_text(result.stdout)

        @mcp.tool()
        async def waydroid_rename_profile(profile: str, new_name: str) -> str:
            """Rename an unreserved agent-prefixed profile and preserve its Android data and endpoint."""
            require_agent_profile_name(profile)
            require_agent_profile_name(new_name)
            options = ("--testing-only",) if testing_agent else ()
            result = await wmctl("rename", *options, "--", profile, new_name)
            async with state_gate:
                if profile in created_disposables:
                    created_disposables.discard(profile)
                    created_disposables.add(new_name)
                auto_deleted.discard(new_name)
            return command_text(result.stdout)

        @mcp.tool(annotations=ToolAnnotations(destructiveHint=True))
        async def waydroid_delete_profile(profile: str) -> str:
            """Permanently delete a stopped, released disposable profile and its Android data."""
            async with profile_gate(profile):
                async with state_gate:
                    if profile in auto_deleted:
                        auto_deleted.discard(profile)
                        return f"{profile} was already deleted on release."
                options = ("--testing-only",) if testing_agent else ()
                result = await wmctl("delete", *options, "--", profile, timeout=130)
                async with state_gate:
                    created_disposables.discard(profile)
            return command_text(result.stdout)

    @mcp.tool()
    async def android_shell(profile: str, command: str) -> str:
        """Run an Android shell command in a managed profile, for example input tap 250 400."""
        async with profile_gate(profile):
            async with state_gate:
                check_profile(profile)
            result = await adb(profile, "shell", "-T", command)
        return command_text(result.stdout or result.stderr)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def android_screenshot(profile: str) -> Image:
        """Capture the selected Android display as a PNG image."""
        async with profile_gate(profile):
            async with state_gate:
                check_profile(profile)
            result = await adb(profile, "exec-out", "screencap", "-p")
        if not result.stdout.startswith(PNG_SIGNATURE):
            raise ToolError("Android did not return a PNG screenshot.")
        return Image(data=result.stdout, format="png")

    @mcp.tool()
    async def android_install_apk(profile: str, apk_path: str) -> str:
        """Install or update an APK from an absolute local path in the selected profile."""
        async with profile_gate(profile):
            async with state_gate:
                check_profile(profile)
            apk = Path(apk_path)
            if not apk.is_absolute() or apk.suffix.lower() != ".apk" or not apk.is_file():
                raise ToolError("apk_path must be an absolute path to an existing .apk file")
            result = await adb(profile, "install", "-r", str(apk), timeout=120)
        return command_text(result.stdout or result.stderr)

    return mcp


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, help="manager TOML file")
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--profile", help="expose only this profile to the client")
    scope.add_argument("--testing", metavar="AGENT", help="reserve profiles from the testing pool")
    args = parser.parse_args()
    if args.profile is not None and not args.profile:
        parser.error("--profile requires a profile name")
    if args.testing is not None:
        try:
            wmlease.agent_prefix(args.testing)
        except ValueError as error:
            parser.error(str(error))
    server_for(args.config, args.profile, args.testing).run(transport="stdio")


if __name__ == "__main__":
    main()
