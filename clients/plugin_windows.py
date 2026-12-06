"""Windows-only local NTFS handle and ACL operations, implemented with system DLLs."""
import ctypes as c
from ctypes import wintypes as w
from contextlib import ExitStack, contextmanager
import msvcrt
import os
from pathlib import Path
import secrets
import ntpath

kernel = c.WinDLL("kernel32", use_last_error=True)
advapi = c.WinDLL("advapi32", use_last_error=True)
PTR = c.c_void_p
PP = c.POINTER(PTR)
DWORD = w.DWORD
HANDLE = w.HANDLE


def api(dll, name, result, *args):
    fn = getattr(dll, name)
    fn.argtypes, fn.restype = args, result
    return fn


class Attributes(c.Structure):
    _fields_ = [("length", DWORD), ("descriptor", PTR), ("inherit", w.BOOL)]


class FileInfo(c.Structure):
    _fields_ = [("attrs", DWORD), ("created", w.FILETIME), ("accessed", w.FILETIME),
                ("written", w.FILETIME), ("volume", DWORD), ("size_high", DWORD), ("size_low", DWORD),
                ("links", DWORD), ("index_high", DWORD), ("index_low", DWORD)]


create = api(kernel, "CreateFileW", HANDLE, w.LPCWSTR, DWORD, DWORD, c.POINTER(Attributes),
             DWORD, DWORD, HANDLE)
mkdir = api(kernel, "CreateDirectoryW", w.BOOL, w.LPCWSTR, c.POINTER(Attributes))
info = api(kernel, "GetFileInformationByHandle", w.BOOL, HANDLE, c.POINTER(FileInfo))
file_type = api(kernel, "GetFileType", DWORD, HANDLE)
close = api(kernel, "CloseHandle", w.BOOL, HANDLE)
free = api(kernel, "LocalFree", PTR, PTR)
current_process = api(kernel, "GetCurrentProcess", HANDLE)
open_token = api(advapi, "OpenProcessToken", w.BOOL, HANDLE, DWORD, PP)
token_info = api(advapi, "GetTokenInformation", w.BOOL, HANDLE, DWORD, PTR, DWORD, c.POINTER(DWORD))
sid_string = api(advapi, "ConvertSidToStringSidW", w.BOOL, PTR, PP)
make_sd = api(advapi, "ConvertStringSecurityDescriptorToSecurityDescriptorW", w.BOOL,
              w.LPCWSTR, DWORD, PP, c.POINTER(DWORD))
get_security = api(advapi, "GetSecurityInfo", DWORD, HANDLE, DWORD, DWORD, PP, PP, PP, PP, PP)
get_ace = api(advapi, "GetAce", w.BOOL, PTR, DWORD, PP)
drive_type = api(kernel, "GetDriveTypeW", w.UINT, w.LPCWSTR)
volume_info = api(kernel, "GetVolumeInformationW", w.BOOL, w.LPCWSTR, w.LPWSTR, DWORD,
                  c.POINTER(DWORD), c.POINTER(DWORD), c.POINTER(DWORD), w.LPWSTR, DWORD)
INVALID = PTR(-1).value
READ_CONTROL = 0x20000
READ_ATTR = 0x80
OPEN_EXISTING, CREATE_NEW, OPEN_ALWAYS = 3, 1, 4
GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
# BACKUP_SEMANTICS opens directories; OPEN_REPARSE_POINT opens the link itself.
OPEN_FLAGS = 0x02000000 | 0x00200000


def checked(ok):
    if not ok:
        raise c.WinError(c.get_last_error())


def sid_text(sid):
    value = PTR()
    checked(sid_string(sid, c.byref(value)))
    try:
        return c.wstring_at(value)
    finally:
        free(value)


def user_sid():
    token = HANDLE()
    checked(open_token(current_process(), 8, c.byref(token)))
    try:
        size = DWORD()
        token_info(token, 1, None, 0, c.byref(size))
        if c.get_last_error() != 122:  # ERROR_INSUFFICIENT_BUFFER
            raise c.WinError(c.get_last_error())
        buf = c.create_string_buffer(size.value)
        checked(token_info(token, 1, buf, size.value, c.byref(size)))
        return sid_text(PTR.from_buffer(buf).value)
    finally:
        close(token)


@contextmanager
def security(directory=False):
    sid = user_sid()
    descriptor = PTR()
    inherit = "OICI" if directory else ""
    sddl = f"O:{sid}D:P(A;{inherit};FA;;;{sid})"
    checked(make_sd(sddl, 1, c.byref(descriptor), None))
    try:
        yield Attributes(c.sizeof(Attributes), descriptor, False)
    finally:
        free(descriptor)


def check_acl(handle):
    owner, acl, descriptor = PTR(), PTR(), PTR()
    code = get_security(handle, 1, 5, c.byref(owner), None, c.byref(acl), None, c.byref(descriptor))
    if code:
        raise c.WinError(code)
    try:
        sid = user_sid()
        if not owner or sid_text(owner) != sid or not acl:
            raise ValueError("需要当前用户拥有且具有私有访问控制的文件。")
        # ACL.AceCount is a WORD at offset 4. For a simple ACCESS_ALLOWED_ACE
        # the SID starts immediately after ACE_HEADER and ACCESS_MASK.
        allowed = {sid, "S-1-5-18", "S-1-5-32-544"}  # current user, SYSTEM, Administrators
        for index in range(c.c_ushort.from_address(acl.value + 4).value):
            ace = PTR()
            checked(get_ace(acl, index, c.byref(ace)))
            kind = c.c_ubyte.from_address(ace.value).value
            if kind == 1:  # ACCESS_DENIED_ACE grants no rights.
                continue
            if kind != 0 or sid_text(ace.value + 8) not in allowed:
                raise ValueError("Windows ACL 授权了其他主体或包含未支持的规则。")
    finally:
        free(descriptor)


def local_path(path):
    path = Path(path)
    if (not path.is_absolute() or len(path.drive) != 2 or path.drive[1] != ":" or
            not path.drive[0].isascii() or not path.drive[0].isalpha() or len(path.parts) < 2):
        raise ValueError("请使用本机盘符下的绝对路径。")
    reserved = getattr(ntpath, "isreserved", None)
    for part in path.parts[1:]:
        if (part.endswith((" ", ".")) or any(ch in '<>:"|?*' or ord(ch) < 32 for ch in part)
                or (reserved(part) if reserved else Path(part).is_reserved())):
            raise ValueError("Windows 文件路径包含无效名称。")
    if drive_type(path.anchor) not in (2, 3):  # removable or fixed local volume
        raise ValueError("请选择本机磁盘上的目录。")
    flags = DWORD()
    checked(volume_info(path.anchor, None, 0, None, None, c.byref(flags), None, 0))
    if not flags.value & 8:  # FILE_PERSISTENT_ACLS
        raise ValueError("此磁盘不支持 Windows 文件访问控制。")
    return path


def extended(path):
    return "\\\\?\\" + str(path)


@contextmanager
def opened(path, access, *, directory=False, share=3, disposition=OPEN_EXISTING, attributes=None):
    handle = create(extended(path), access, share, c.byref(attributes) if attributes else None,
                    disposition, OPEN_FLAGS, None)
    if handle == INVALID:
        raise c.WinError(c.get_last_error())
    try:
        meta = FileInfo()
        checked(info(handle, c.byref(meta)))
        if (file_type(handle) != 1 or meta.attrs & 0x400 or bool(meta.attrs & 0x10) != directory
                or (not directory and meta.links != 1)):
            raise ValueError("路径包含重解析点或不是独立的本机文件。")
        yield handle
    finally:
        close(handle)


@contextmanager
def parents(path, create_missing=False):
    # Pin each ancestor without FILE_SHARE_DELETE while operating on descendants.
    # A concurrent rename cannot swap a checked directory for a junction.
    with ExitStack() as stack:
        for parent in reversed(path.parents):
            if parent == Path(path.anchor):
                continue
            try:
                stack.enter_context(opened(parent, READ_ATTR, directory=True))
            except FileNotFoundError:
                if not create_missing:
                    raise
                make_one_directory(parent)
                stack.enter_context(opened(parent, READ_ATTR, directory=True))
        yield


def make_one_directory(path):
    with security(directory=True) as attrs:
        if not mkdir(extended(path), c.byref(attrs)) and c.get_last_error() != 183:
            raise c.WinError(c.get_last_error())


def make_directory(path):
    path = local_path(path)
    with parents(path, create_missing=True):
        make_one_directory(path)
        with opened(path, READ_CONTROL, directory=True) as handle:
            check_acl(handle)


def check(path, directory=False):
    path = local_path(path)
    with parents(path), opened(path, READ_CONTROL, directory=directory) as handle:
        check_acl(handle)


def ensure_file(path):
    path = local_path(path)
    with parents(path), security() as attrs:
        with opened(path, READ_CONTROL | GENERIC_WRITE, disposition=OPEN_ALWAYS, attributes=attrs) as handle:
            check_acl(handle)


def stream(handle, mode):
    # Duplicate the handle for the CRT; fdopen then owns only the duplicate.
    dup = HANDLE()
    checked(duplicate(current_process(), handle, current_process(), c.byref(dup), 0, False, 2))
    try:
        fd = msvcrt.open_osfhandle(dup.value, os.O_BINARY | (os.O_RDONLY if mode == "rb" else os.O_WRONLY))
    except BaseException:
        close(dup)
        raise
    return os.fdopen(fd, mode)


duplicate = api(kernel, "DuplicateHandle", w.BOOL, HANDLE, HANDLE, HANDLE, PP, DWORD, w.BOOL, DWORD)


def read_file(path, maximum):
    path = local_path(path)
    with parents(path), opened(path, READ_CONTROL | GENERIC_READ, share=5) as handle:
        check_acl(handle)
        with stream(handle, "rb") as src:
            data = src.read(maximum + 1)
    if len(data) > maximum:
        raise ValueError("私有文件超出读取上限。")
    return data


def write_file(path, data):
    path = local_path(path)
    with parents(path), opened(path.parent, READ_CONTROL, directory=True) as parent:
        check_acl(parent)
        try:
            with opened(path, READ_CONTROL) as handle:
                check_acl(handle)
        except FileNotFoundError:
            pass
        tmp = path.with_name(".at-" + secrets.token_hex(16))
        created = False
        try:
            with security() as attrs, opened(tmp, GENERIC_WRITE, disposition=CREATE_NEW, attributes=attrs) as handle:
                created = True
                with stream(handle, "wb") as out:
                    out.write(data)
                    out.flush()
                    os.fsync(out.fileno())
            os.replace(extended(tmp), extended(path))
        finally:
            if created:
                try:
                    os.unlink(extended(tmp))
                except FileNotFoundError:
                    pass


@contextmanager
def directory_lock(path):
    path = local_path(path)
    with ExitStack() as stack:
        stack.enter_context(parents(path))
        try:
            # Require write-data access but deny other writers to this directory
            # handle. Crash/exit closes the handle and releases the lock.
            handle = stack.enter_context(opened(path, READ_CONTROL | 2, share=1, directory=True))
        except OSError as exc:
            if exc.winerror == 32:
                raise BlockingIOError("此安装正在使用。") from None
            raise
        check_acl(handle)
        yield


def check_market_path(path):
    path = local_path(path)
    with ExitStack() as stack:
        for component in [*reversed(path.parents), path]:
            if component == Path(path.anchor):
                continue
            try:
                meta = os.lstat(extended(component))
                if meta.st_file_attributes & 0x400:
                    raise ValueError("插件目录须位于普通本机目录下。")
                stack.enter_context(opened(component, READ_ATTR, directory=bool(meta.st_file_attributes & 0x10)))
            except FileNotFoundError:
                return
