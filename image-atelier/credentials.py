"""Windows generic credentials, scoped to the current user on this PC."""
import ctypes as c
from ctypes import wintypes as wt
import os

GENERIC = 1
LOCAL_MACHINE = 2
NOT_FOUND = 1168


class Credential(c.Structure):
    _fields_ = [
        ('Flags', wt.DWORD), ('Type', wt.DWORD), ('TargetName', wt.LPWSTR),
        ('Comment', wt.LPWSTR), ('LastWritten', wt.FILETIME),
        ('CredentialBlobSize', wt.DWORD), ('CredentialBlob', c.c_void_p),
        ('Persist', wt.DWORD), ('AttributeCount', wt.DWORD),
        ('Attributes', c.c_void_p), ('TargetAlias', wt.LPWSTR), ('UserName', wt.LPWSTR),
    ]


def _api():
    if os.name != 'nt':
        raise ValueError('Windows資格情報はWindowsでのみ利用できます。')
    dll = c.WinDLL('advapi32', use_last_error=True)
    dll.CredReadW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, c.POINTER(c.POINTER(Credential))]
    dll.CredWriteW.argtypes = [c.POINTER(Credential), wt.DWORD]
    dll.CredDeleteW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD]
    dll.CredFree.argtypes = [c.c_void_p]
    dll.CredFree.restype = None
    return dll


def _failure():
    return ValueError(f'Windows資格情報を操作できません（エラー {c.get_last_error()}）。')


def read(target: str) -> str:
    return read_entry(target)[0]


def read_entry(target: str) -> tuple[str, int]:
    """Read the blob and its non-secret Windows write timestamp in the same operation."""
    api = _api()
    ptr = c.POINTER(Credential)()
    if not api.CredReadW(target, GENERIC, 0, c.byref(ptr)):
        if c.get_last_error() == NOT_FOUND:
            return '', 0
        raise _failure()
    try:
        item = ptr.contents
        stamp = (item.LastWritten.dwHighDateTime << 32) | item.LastWritten.dwLowDateTime
        return c.string_at(item.CredentialBlob, item.CredentialBlobSize).decode('utf-16-le'), stamp
    except UnicodeError:
        raise ValueError('Windows資格情報の形式が不正です。再登録してください。') from None
    finally:
        api.CredFree(ptr)


def write(target: str, key: str) -> None:
    blob = c.create_string_buffer(key.encode('utf-16-le'))
    item = Credential(Type=GENERIC, TargetName=target, Persist=LOCAL_MACHINE,
                      UserName='Image Atelier', CredentialBlobSize=c.sizeof(blob)-1,
                      CredentialBlob=c.addressof(blob))
    try:
        if not _api().CredWriteW(c.byref(item), 0):
            raise _failure()
    finally:
        c.memset(blob, 0, c.sizeof(blob))


def delete(target: str) -> None:
    if not _api().CredDeleteW(target, GENERIC, 0) and c.get_last_error() != NOT_FOUND:
        raise _failure()
