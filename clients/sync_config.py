"""Edit a single claimed service. Store only the owned before-image, never the host file."""
import hashlib
import json
import os
import stat
import tempfile
import tomllib
from pathlib import Path

SERVICE = "agenttogether"
BEGIN = "# >>> AgentTogether sync"
END = "# <<< AgentTogether sync"
ABSENT = "missing"
LIMIT = 8 * 1024 * 1024


class Problem(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def conflict():
    return Problem("conflict", "配置已变更或同名服务由其他安装管理，请重新预览。")


def check_path(path):
    # lstat from the root before opening; reject junctions on Windows as well.
    for part in (*reversed(path.parents), path):
        try:
            props = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(props.st_mode) or getattr(props, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise Problem("unsafe_path", "配置路径中含有链接，请选择实际目录。")


def read(path, limit=LIMIT):
    check_path(path)
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or (limit is not None and info.st_size > limit) or info.st_nlink > 1:
        raise Problem("unsafe_path", "只支持普通、无硬链接且不超过 8 MiB 的配置文件。")
    return path.read_bytes()


def digest(raw):
    return ABSENT if raw is None else hashlib.sha256(raw).hexdigest()


def atomic(path, raw, expected, *, limit=LIMIT):
    check_path(path.parent)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    old = read(path, limit)
    if digest(old) != expected:
        raise conflict()
    if raw is None:
        if old is not None:
            path.unlink()
        return
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".agenttogether-")
    try:
        with os.fdopen(fd, "wb") as out:
            if old is not None and os.name != "nt":
                os.fchmod(out.fileno(), stat.S_IMODE(path.stat().st_mode) & 0o777)
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
        if digest(read(path, limit)) != expected:
            raise conflict()
        if old is not None and os.name == "nt":
            import ctypes
            from ctypes import wintypes
            replace = ctypes.windll.kernel32.ReplaceFileW
            replace.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
            if not replace(str(path), tmp, None, 0, None, None):
                raise OSError("ReplaceFileW")
        else:
            os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise conflict()
    return result


def parse(adapter, raw):
    try:
        text = raw.decode("utf-8") if raw is not None else ""
        if adapter == "codex":
            obj = tomllib.loads(text)
            group = "mcp_servers"
        else:
            obj = json.loads(text, object_pairs_hook=unique) if raw is not None else {}
            group = "mcpServers"
        if not isinstance(obj, dict) or not isinstance(obj.get(group, {}), dict):
            raise conflict()
        entries = obj.get(group, {})
        if SERVICE in entries and not isinstance(entries[SERVICE], dict):
            raise conflict()
        return text, group in obj, entries.get(SERVICE)
    except (UnicodeError, tomllib.TOMLDecodeError, json.JSONDecodeError, RecursionError):
        raise Problem("invalid_config", "宿主配置格式有误，原文件已保留。") from None


def spans(text, start):
    # Locate complete JSON values without reserializing neighboring settings or secrets.
    decoder = json.JSONDecoder()
    def skip(i):
        while text[i:i+1] in (" ", "\n", "\r", "\t"):
            i += 1
        return i
    i = skip(start + 1)
    result = {}
    while text[i] != "}":
        key, end = decoder.raw_decode(text, i)
        left = skip(skip(end) + 1)
        _, right = decoder.raw_decode(text, left)
        result[key] = (i, left, right)
        i = skip(right)
        if text[i] == "}":
            break
        i = skip(i + 1)
    return result


def edit_member(text, start, key, value):
    members = spans(text, start)
    if key in members:
        key_start, left, right = members[key]
        if value is not None:
            return text[:left] + value + text[right:]
        keys = list(members)
        idx = keys.index(key)
        if idx:
            key_start = members[keys[idx-1]][2]
        elif len(keys) > 1:
            right = members[keys[1]][0]
        return text[:key_start] + text[right:]
    if value is None:
        return text
    end = next(reversed(members.values()))[2] if members else start + 1
    pair = ("," if members else "") + json.dumps(key) + ":" + value
    return text[:end] + pair + text[end:]


def toml_block(entry):
    quoted = lambda x: json.dumps(x, ensure_ascii=False)
    return (f"\n{BEGIN}\n[mcp_servers.{SERVICE}]\ncommand = {quoted(entry['command'])}\n"
            f"args = {quoted(entry['args'])}\n{END}\n")


def render(adapter, raw, before, after, created_group):
    text, _, actual = parse(adapter, raw)
    if actual != before:
        raise conflict()
    if adapter == "codex":
        if before is not None:
            block = toml_block(before)
            if text.count(block) != 1:
                raise conflict()
            text = text.replace(block, toml_block(after) if after else "", 1)
        elif after:
            if BEGIN in text or END in text:
                raise conflict()
            text += toml_block(after)
    else:
        text = text if raw is not None else "{}\n"
        start = text.index("{")
        group = spans(text, start).get("mcpServers")
        entry = json.dumps(after, ensure_ascii=False) if after else None
        if group:
            group_start = group[1]
            if after is None and created_group and len(spans(text, group_start)) == 1:
                text = edit_member(text, start, "mcpServers", None)
            else:
                text = edit_member(text, group_start, SERVICE, entry)
        elif after:
            text = edit_member(text, start, "mcpServers", '{"agenttogether":' + entry + '}')
    result = text.encode()
    if parse(adapter, result)[2] != after:
        raise conflict()
    return result
