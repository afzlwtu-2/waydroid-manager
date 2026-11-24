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
import re
import subprocess
from typing import Literal

import anyio
from mcp.server import MCPServer
from mcp.server.mcpserver import Image
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
import wmlease

WMCTL = Path(__file__).resolve().with_name("wmctl")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
Orientation = Literal["portrait", "landscape"]


def launch_options(headless, width, height, orientation, volume):
    options = []
    if headless is not None:
        options.append("--headless" if headless else "--window")
    for flag, value in (("--width", width), ("--height", height), ("--orientation", orientation),
                        ("--volume", volume)):
        if value is not None:
            options.extend((flag, str(value)))
    return options


def command_text(output):
    text = output.decode(errors="replace")
    if len(text) > 32000:
        return text[:32000] + "\n[output truncated]"
    return text.strip()


def server_for(config, allowed_profile, testing_agent):
    gate = anyio.Lock()
    reservation = None

    @asynccontextmanager
    async def lifespan(_server):
        try:
            yield
        finally:
            with anyio.CancelScope(shield=True):
                async with gate:
                    await release(stop_required=False)

    mcp = MCPServer(
        "Waydroid Manager",
        lifespan=lifespan,
        instructions=(
            "For a fresh Android instance, call waydroid_add_profile with your own profile name "
            "and disposable=true. Pass that name to waydroid_claim and use its ADB serial. "
            "Call waydroid_release when done, then waydroid_delete_profile with the same name "
            "to remove the disposable instance and its data. Persistent testing profiles can also "
            "be claimed and released."
            if testing_agent else
            "List managed profiles, then choose a profile for every Android action."
        ),
    )

    def check_profile(profile):
        if allowed_profile is not None and profile != allowed_profile:
            raise ToolError(f"This server exposes only {allowed_profile!r}.")
        if testing_agent and (reservation is None or profile != reservation[0]):
            raise ToolError("Claim a test profile first and use the profile returned by waydroid_claim.")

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

    async def get_status(profile=None):
        selected = (profile,) if profile else ()
        result = await wmctl("status", "--json", *selected, timeout=15)
        return json.loads(result.stdout)

    async def release(*, stop_required):
        nonlocal reservation
        if reservation is None:
            return None
        profile, fd = reservation
        try:
            await wmctl("stop", profile, timeout=50, check=stop_required)
        except ToolError:
            if stop_required:
                raise
        os.close(fd)
        reservation = None
        return profile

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
    async def waydroid_profiles() -> dict[str, list[dict[str, str | int | bool | None]]]:
        """Show profile availability, reservations, disposable status, runtime state and ADB targets."""
        profiles = await get_status(allowed_profile)
        return {"profiles": [profile for profile in profiles if not testing_agent or profile["testing"]]}

    if testing_agent:
        @mcp.tool(structured_output=True)
        async def waydroid_claim(profile: str | None = None, headless: bool = True,
                                 width: int | None = None, height: int | None = None,
                                 orientation: Orientation | None = None,
                                 volume: int | None = None) -> dict[str, str | int | bool]:
            """Reserve and boot a free test profile. Pass the exact name for a disposable profile."""
            nonlocal reservation
            options = launch_options(headless, width, height, orientation, volume)
            async with gate:
                if reservation is not None:
                    if profile not in (None, reservation[0]):
                        raise ToolError(f"Release {reservation[0]} before claiming another profile.")
                    status, = await get_status(reservation[0])
                    if status["state"] == "inactive":
                        await wmctl("start", reservation[0], *options, timeout=255)
                        status, = await get_status(reservation[0])
                    elif width is not None or height is not None or orientation:
                        raise ToolError("Use waydroid_profile_action restart to resize the running test profile.")
                    elif volume is not None:
                        raise ToolError("Use waydroid_volume to change audio on the running test profile.")
                    return {key: status[key] for key in ("profile", "adb_target", "width", "height", "headless")}
                for candidate in await get_status():
                    name = candidate["profile"]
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
                            continue
                        await wmctl("start", name, *options, timeout=255)
                        reservation = name, fd
                        current, = await get_status(name)
                        return {key: current[key] for key in ("profile", "adb_target", "width", "height", "headless")}
                    finally:
                        if reservation is None:
                            os.close(fd)
                raise ToolError("No requested test profile is available. Use waydroid_profiles to check availability.")

        @mcp.tool()
        async def waydroid_release() -> str:
            """Stop this client's test profile and release its reservation. Delete disposable profiles explicitly."""
            async with gate:
                profile = await release(stop_required=True)
                return f"{profile} released." if profile else "No profile is reserved."

    @mcp.tool()
    async def waydroid_profile_action(profile: str, action: Literal["start", "stop", "restart"],
                                      headless: bool | None = None, width: int | None = None,
                                      height: int | None = None, orientation: Orientation | None = None,
                                      volume: int | None = None) -> str:
        """Start, stop or restart a profile. Start and restart accept display options and media volume (0–100)."""
        async with gate:
            check_profile(profile)
            if action == "stop" and volume is not None:
                raise ToolError("Set volume on a start or restart, or use waydroid_volume.")
            options = launch_options(headless, width, height, orientation, volume) if action != "stop" else ()
            result = await wmctl(action, profile, *options, timeout=305)
        return command_text(result.stdout) or f"{profile} stopped."

    @mcp.tool()
    async def waydroid_volume(profile: str, volume: int | None = None) -> str:
        """Read Android media volume, or set it to 0–100 percent. Set 0 to mute."""
        async with gate:
            check_profile(profile)
            level = (str(volume),) if volume is not None else ()
            result = await wmctl("volume", profile, *level)
        return command_text(result.stdout)

    if allowed_profile is None:
        @mcp.tool()
        async def waydroid_add_profile(profile: str, width: int = 1280, height: int = 720,
                                       headless: bool = True, address: str | None = None,
                                       testing: bool = False, disposable: bool = False) -> str:
            """Create a named profile. Set disposable=true to allow deleting its data after release."""
            options = ["--width", str(width), "--height", str(height)]
            options.append("--headless" if headless else "--window")
            if address:
                options.extend(("--address", address))
            if testing_agent or testing:
                options.append("--testing")
            if disposable:
                options.append("--disposable")
            async with gate:
                result = await wmctl("add", *options, "--", profile)
            return command_text(result.stdout)

        @mcp.tool()
        async def waydroid_rename_profile(profile: str, new_name: str) -> str:
            """Rename an unreserved profile and preserve its Android data and endpoint."""
            options = ("--testing-only",) if testing_agent else ()
            async with gate:
                result = await wmctl("rename", *options, "--", profile, new_name)
            return command_text(result.stdout)

        @mcp.tool(annotations=ToolAnnotations(destructiveHint=True))
        async def waydroid_delete_profile(profile: str) -> str:
            """Permanently delete a stopped, released disposable profile and its Android data."""
            options = ("--testing-only",) if testing_agent else ()
            async with gate:
                result = await wmctl("delete", *options, "--", profile, timeout=130)
            return command_text(result.stdout)

    @mcp.tool()
    async def android_shell(profile: str, command: str) -> str:
        """Run an Android shell command in a managed profile, for example input tap 250 400."""
        async with gate:
            check_profile(profile)
            result = await adb(profile, "shell", "-T", command)
        return command_text(result.stdout or result.stderr)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def android_screenshot(profile: str) -> Image:
        """Capture the selected Android display as a PNG image."""
        async with gate:
            check_profile(profile)
            result = await adb(profile, "exec-out", "screencap", "-p")
        if not result.stdout.startswith(PNG_SIGNATURE):
            raise ToolError("Android did not return a PNG screenshot.")
        return Image(data=result.stdout, format="png")

    @mcp.tool()
    async def android_install_apk(profile: str, apk_path: str) -> str:
        """Install or update an APK from an absolute local path in the selected profile."""
        async with gate:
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
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--profile", help="expose only this profile to the client")
    scope.add_argument("--testing", metavar="AGENT", help="reserve profiles from the testing pool")
    args = parser.parse_args()
    if args.testing and not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", args.testing):
        parser.error("--testing requires a short agent name")
    server_for(args.config, args.profile, args.testing).run(transport="stdio")


if __name__ == "__main__":
    main()
