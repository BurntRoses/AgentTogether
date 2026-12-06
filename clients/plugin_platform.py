"""Local platform services for the lightweight plugin. All file contents are bytes."""
from contextlib import contextmanager
import base64
import os
from pathlib import Path, PureWindowsPath
import secrets
import shlex
import shutil
import stat
import sys

if os.name == "nt":
    if __package__:
        from . import plugin_windows as win
    else:
        import plugin_windows as win


def platform_name():
    return {"darwin": "macos", "win32": "windows", "linux": "linux"}[sys.platform]


def state_root():
    if os.name == "nt":
        local = Path(os.environ["LOCALAPPDATA"])
        if not local.is_absolute():
            raise ValueError("需要本机用户的 LocalAppData 目录。")
        return local / "AgentTogether" / "codex-pairing"
    return Path.home() / ".local/share/agenttogether/codex-pairing"


def _check_posix(fd, directory=False):
    info = os.fstat(fd)
    mode = 0o700 if directory else 0o600
    valid_type = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if not valid_type or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != mode:
        raise ValueError("需要本人独占读写的普通文件或目录。")


@contextmanager
def _posix_open(path, flags, directory=False):
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o700 if directory else 0o600)
    try:
        _check_posix(fd, directory)
        yield fd
    finally:
        os.close(fd)


def check_private_dir(path):
    if os.name == "nt":
        win.check(path, directory=True)
    else:
        with _posix_open(path, os.O_RDONLY | os.O_DIRECTORY, True):
            pass
    return Path(path)


def ensure_private_dir(path):
    path = Path(path)
    if os.name == "nt":
        win.make_directory(path)
    else:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return check_private_dir(path)


def check_private_file(path):
    if os.name == "nt":
        win.check(path)
    else:
        with _posix_open(path, os.O_RDONLY):
            pass
    return Path(path)


def ensure_private_file(path):
    if os.name == "nt":
        win.ensure_file(path)
    else:
        with _posix_open(path, os.O_RDWR | os.O_CREAT):
            pass
    return Path(path)


def read_private(path, max_bytes):
    if max_bytes < 0:
        raise ValueError("读取上限须为非负整数。")
    if os.name == "nt":
        return win.read_file(path, max_bytes)
    with _posix_open(path, os.O_RDONLY) as fd:
        with os.fdopen(fd, "rb", closefd=False) as src:
            data = src.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("私有文件超出读取上限。")
    return data


def write_private(path, data):
    path = Path(path)
    if not isinstance(data, bytes):
        raise TypeError("私有文件内容须为 bytes。")
    if os.name == "nt":
        win.write_file(path, data)
        return
    check_private_dir(path.parent)
    if path.exists() or path.is_symlink():
        check_private_file(path)
    tmp = path.with_name(".at-" + secrets.token_hex(16))
    with _posix_open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY) as fd:
        try:
            with os.fdopen(fd, "wb", closefd=False) as out:
                out.write(data)
                out.flush()
                os.fsync(fd)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


@contextmanager
def directory_lock(path):
    if os.name == "nt":
        with win.directory_lock(path):
            yield
    else:
        import fcntl
        with _posix_open(path, os.O_RDONLY | os.O_DIRECTORY, True) as fd:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield


def _ps_literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def hook_command(python_executable):
    if os.name != "nt":
        if not Path(python_executable).is_absolute():
            raise ValueError("需要 Python 的绝对路径。")
        return shlex.quote(str(python_executable)) + ' -I -B "$PLUGIN_ROOT/clients/codex_turn_return.py"'
    if not PureWindowsPath(python_executable).is_absolute():
        raise ValueError("需要 Python 的绝对路径。")
    # ASCII-only command survives cmd.exe and PowerShell. The child inherits hook
    # stdin/stdout; neither stream passes through a PowerShell text pipeline.
    script = (
        "$ErrorActionPreference='Stop'\n"
        "$p=New-Object System.Diagnostics.ProcessStartInfo\n"
        "$p.UseShellExecute=$false\n"
        "$p.FileName=" + _ps_literal(python_executable) + "\n"
        "$f=Join-Path $env:PLUGIN_ROOT 'clients/codex_turn_return.py'\n"
        "$p.Arguments='-I -B -X utf8 \"'+$f+'\"'\n"
        "$child=[Diagnostics.Process]::Start($p)\n"
        "$child.WaitForExit()\nexit $child.ExitCode"
    )
    return "powershell.exe -NoLogo -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(
        script.encode("utf-16le")).decode("ascii")


def codex_command():
    if os.name != "nt":
        return ["codex"]
    exe = shutil.which("codex.exe")
    if exe:
        return [exe]
    shim, node = shutil.which("codex.cmd"), shutil.which("node.exe")
    if shim and node:
        entry = Path(shim).parent / "node_modules/@openai/codex/bin/codex.js"
        if entry.is_file():
            return [node, str(entry)]
    raise FileNotFoundError("请安装本机 Codex CLI，并将其加入 PATH。")


def check_market_path(path):
    if os.name == "nt":
        win.check_market_path(path)
