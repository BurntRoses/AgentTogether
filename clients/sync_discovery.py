"""Discover only registered application locations and explicitly selected configuration roots."""
import hashlib
import json
import os
import platform
import plistlib
import re
import shutil
import subprocess
from pathlib import Path

ADAPTER_VERSION = "1.0"
NAMES = {"codex": "Codex", "workbuddy": "WorkBuddy", "muse": "Muse"}


def fingerprint(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def system_name():
    if os.name == "nt":
        return "windows"
    if platform.system() == "Darwin":
        return "macos"
    if "microsoft" in platform.release().lower():
        return "wsl"
    return "linux"


def installations(*, probe_cli=True):
    """Return an installation observation, never a claim about an account or a running host."""
    found = {}
    if system_name() == "macos":
        apps = {"codex": ("Codex.app", "ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app"),
                "workbuddy": ("WorkBuddy.app",), "muse": ("Muse.app",)}
        for key, names in apps.items():
            for base in (Path("/Applications"), Path.home() / "Applications"):
                for name in names:
                    path = base / name
                    try:
                        with (path / "Contents/Info.plist").open("rb") as source:
                            info = plistlib.load(source)
                        version = info.get("CFBundleShortVersionString") or info.get("CFBundleVersion")
                        found[key] = {"source": "app_bundle", "path": str(path), "version": version}
                        break
                    except (OSError, plistlib.InvalidFileException, ValueError):
                        continue
                if key in found:
                    break
    elif os.name == "nt":
        import winreg
        for key, name in NAMES.items():
            app_key = rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{name}.exe"
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(hive, app_key) as reg:
                        exe = Path(winreg.QueryValueEx(reg, None)[0].strip('"'))
                    if exe.is_file():
                        found[key] = {"source": "app_paths", "path": str(exe), "version": None}
                        break
                except OSError:
                    continue
    cli = shutil.which("codex") if probe_cli else None
    if cli:
        try:
            probe = subprocess.run([cli, "--version"], capture_output=True, timeout=3, check=True)
            match = re.fullmatch(rb"codex-cli ([0-9][a-zA-Z0-9.+-]{0,79})", probe.stdout.strip())
            if match:
                found["codex"] = {"source": "cli_version", "path": cli, "version": match[1].decode()}
        except (OSError, subprocess.SubprocessError):
            pass
    return found


def inventory(homes, workspaces, device_id=None):
    system = system_name()
    device = device_id or fingerprint(system, platform.node())[:24]
    found = installations()
    rows = []

    def add(key, root, relative=None):
        path = root / relative if root else None
        evidence = found.get(key)
        iid = fingerprint(system, device, key, os.path.normcase(str(path or "manual")))[:32]
        rows.append(dict(installation_id=iid, adapter_id=key, adapter_version=ADAPTER_VERSION,
                         name=NAMES[key], device=device, platform=system, installation=evidence,
                         config_path=str(path) if path else None, root=str(root) if root else None,
                         status="discovered" if evidence else "manual" if not path else "unavailable",
                         probe_source="none", host_verified=False))
    for home in dict.fromkeys(homes):
        add("codex", home, "config.toml")
    for project in dict.fromkeys(workspaces):
        add("workbuddy", project, ".workbuddy/mcp.json")
    if not workspaces:
        add("workbuddy", None)
    add("muse", None)
    return rows


if __name__ == "__main__":
    installed = installations(probe_cli=False)
    print(json.dumps([{"platform": key, "name": NAMES[key]} for key in ("codex", "workbuddy") if key in installed]))
