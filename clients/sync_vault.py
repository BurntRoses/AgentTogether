"""One generic credential per installation and broker. No enumeration or default keychain changes."""
import ctypes as c
import os
import re
import sys
from pathlib import Path

from agent import server_address
from mcp_stdio import credential
from sync_config import atomic, check_path, digest, read
from sync_discovery import fingerprint

SERVICE = "AgentTogether.Sync"


def account(installation_id, origin):
    if not re.fullmatch(r"[0-9a-f]{32}", installation_id):
        raise ValueError("无效安装编号")
    return fingerprint(SERVICE, installation_id, server_address(origin)[0])


def valid(token):
    if not isinstance(token, str) or len(token) > 256 or not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", token):
        raise ValueError("凭据无效")
    return token


def mac_item(action, key, token, keychain=None):
    security = c.CDLL("/System/Library/Frameworks/Security.framework/Security")
    cf = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ptr, size = c.c_void_p, c.c_uint32
    def api(name, args):
        func = getattr(security, name)
        func.argtypes = args
        func.restype = c.c_int32
        return func
    find = api("SecKeychainFindGenericPassword", [ptr,size,c.c_char_p,size,c.c_char_p,c.POINTER(size),c.POINTER(ptr),c.POINTER(ptr)])
    add = api("SecKeychainAddGenericPassword", [ptr,size,c.c_char_p,size,c.c_char_p,size,c.c_char_p,c.POINTER(ptr)])
    modify = api("SecKeychainItemModifyAttributesAndData", [ptr,ptr,size,c.c_char_p])
    remove = api("SecKeychainItemDelete", [ptr])
    free = api("SecKeychainItemFreeContent", [ptr,ptr])
    cf.CFRelease.argtypes = [ptr]
    cf.CFRelease.restype = None
    service, owner = SERVICE.encode(), key.encode()
    length, data, item = size(), ptr(), ptr()
    params = [keychain, len(service), service, len(owner), owner]
    status = find(*params, c.byref(length) if action == "get" else None,
                  c.byref(data) if action == "get" else None, c.byref(item))
    try:
        if status == -25300:
            if action == "remove":
                return
            if action == "get":
                raise FileNotFoundError("尚未绑定")
            blob = token.encode("ascii")
            status = add(*params, len(blob), blob, None)
        elif status == 0:
            if action == "get":
                return valid(c.string_at(data, length.value).decode("ascii"))
            if action == "remove":
                status = remove(item)
            else:
                blob = token.encode("ascii")
                status = modify(item, None, len(blob), blob)
        if status:
            raise OSError("无法访问钥匙串")
    finally:
        if data:
            free(None, data)
        if item:
            cf.CFRelease(item)


def windows_item(action, key, token):
    from ctypes import wintypes as w
    class Credential(c.Structure):
        _fields_ = [("Flags", w.DWORD), ("Type", w.DWORD), ("TargetName", w.LPWSTR),
                    ("Comment", w.LPWSTR), ("LastWritten", w.FILETIME), ("CredentialBlobSize", w.DWORD),
                    ("CredentialBlob", c.c_void_p), ("Persist", w.DWORD), ("AttributeCount", w.DWORD),
                    ("Attributes", c.c_void_p), ("TargetAlias", w.LPWSTR), ("UserName", w.LPWSTR)]
    dll = c.WinDLL("Advapi32.dll", use_last_error=True)
    cp = c.POINTER(Credential)
    dll.CredReadW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, c.POINTER(cp)]
    dll.CredWriteW.argtypes = [cp, w.DWORD]
    dll.CredDeleteW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD]
    dll.CredFree.argtypes = [c.c_void_p]
    dll.CredFree.restype = None
    target = SERVICE + ":" + key
    if action == "put":
        encoded = token.encode("utf-16-le")
        blob = c.create_string_buffer(encoded)
        cred = Credential(Type=1, TargetName=target, UserName=key, Persist=2,
                          CredentialBlobSize=len(encoded), CredentialBlob=c.cast(blob, c.c_void_p))
        ok = dll.CredWriteW(c.byref(cred), 0)
    elif action == "remove":
        ok = dll.CredDeleteW(target, 1, 0)
    else:
        result = cp()
        ok = dll.CredReadW(target, 1, 0, c.byref(result))
        if ok:
            try:
                value = result.contents
                return valid(c.string_at(value.CredentialBlob, value.CredentialBlobSize).decode("utf-16-le"))
            finally:
                dll.CredFree(result)
    if not ok:
        if c.get_last_error() == 1168:
            if action == "remove":
                return
            raise FileNotFoundError("尚未绑定")
        raise OSError("无法访问 Windows 凭据管理器")


def access(action, key, token=None, directory=None):
    if action not in ("get", "put", "remove") or not re.fullmatch(r"[a-f0-9]{64}", key):
        raise ValueError("无效凭据操作")
    if action == "put":
        valid(token)
    if directory:
        if os.name == "nt":
            raise ValueError("Windows 需使用凭据管理器")
        path = Path(directory) / (key + ".token")
        check_path(path)
        if action == "get":
            if not path.exists():
                raise FileNotFoundError("尚未绑定")
            return credential(str(path))
        # Honor existing private permissions, never replace a foreign/unsafe credential.
        if path.exists():
            credential(str(path))
        atomic(path, token.encode() if action == "put" else None, digest(read(path)))
    elif sys.platform == "darwin":
        return mac_item(action, key, token)
    elif os.name == "nt":
        return windows_item(action, key, token)
    else:
        from keyring.backends.SecretService import Keyring
        store = Keyring()
        if action == "put":
            store.set_password(SERVICE, key, token)
        elif action == "get":
            value = store.get_password(SERVICE, key)
            if value is None:
                raise FileNotFoundError("尚未绑定")
            return valid(value)
        elif store.get_password(SERVICE, key) is not None:
            store.delete_password(SERVICE, key)
