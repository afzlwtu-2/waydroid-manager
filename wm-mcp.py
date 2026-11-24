# /// script
# requires-python = ">=3.11"
# dependencies = ["mcp>=2.3,<3"]
# ///
"""Local MCP tools for managing and using Waydroid Manager profiles."""

import argparse
import json
from pathlib import Path
import subprocess
from typing import Literal

import anyio
from mcp.server import MCPServer
from mcp.server.mcpserver import Image
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

WMCTL = Path(__file__).resolve().with_name("wmctl")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def command_text(output):
    text = output.decode(errors="replace")
    if len(text) > 32000:
        return text[:32000] + "\n[output truncated]"
    return text.strip()


def server_for(config, allowed_profile):
    mcp = MCPServer(
        "Waydroid Manager",
        instructions="List managed profiles, then choose a profile for every Android action. "
                     "Use android_shell with Android's input or am commands to interact with apps.",
    )

    def check_profile(profile):
        if allowed_profile is not None and profile != allowed_profile:
            raise ToolError(f"This server exposes only {allowed_profile!r}.")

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

    async def adb(profile, *args, timeout=45):
        check_profile(profile)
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
    async def waydroid_profiles() -> dict[str, list[dict[str, str | int | bool]]]:
        """List available managed profiles, runtime state, configured resolution and ADB targets."""
        profiles = (allowed_profile,) if allowed_profile else ()
        result = await wmctl("status", "--json", *profiles, timeout=15)
        return {"profiles": json.loads(result.stdout)}

    @mcp.tool()
    async def waydroid_profile_action(profile: str, action: Literal["start", "stop", "restart"],
                                      headless: bool | None = None) -> str:
        """Start, stop or restart a named profile. Starting waits for Android and its ADB port."""
        check_profile(profile)
        options = ()
        if headless is not None and action != "stop":
            options = ("--headless" if headless else "--window",)
        result = await wmctl(action, profile, *options, timeout=305)
        return command_text(result.stdout) or f"{profile} stopped."

    if allowed_profile is None:
        @mcp.tool()
        async def waydroid_add_profile(profile: str, width: int = 1280, height: int = 720,
                                       headless: bool = True, address: str | None = None) -> str:
            """Register a new managed profile and allocate a private address."""
            options = ["--width", str(width), "--height", str(height)]
            if headless:
                options.append("--headless")
            if address:
                options.extend(("--address", address))
            result = await wmctl("add", profile, *options)
            return command_text(result.stdout)

    @mcp.tool()
    async def android_shell(profile: str, command: str) -> str:
        """Run an Android shell command in a managed profile, for example input tap 250 400."""
        result = await adb(profile, "shell", "-T", command)
        return command_text(result.stdout or result.stderr)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def android_screenshot(profile: str) -> Image:
        """Capture the selected Android display as a PNG image."""
        result = await adb(profile, "exec-out", "screencap", "-p")
        if not result.stdout.startswith(PNG_SIGNATURE):
            raise ToolError("Android did not return a PNG screenshot.")
        return Image(data=result.stdout, format="png")

    @mcp.tool()
    async def android_install_apk(profile: str, apk_path: str) -> str:
        """Install or update an APK from an absolute local path in the selected profile."""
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
    parser.add_argument("--profile", help="expose only this profile to the client")
    args = parser.parse_args()
    server_for(args.config, args.profile).run(transport="stdio")


if __name__ == "__main__":
    main()
