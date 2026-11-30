"""Put real files on the Windows clipboard as CF_HDROP."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path


CF_TEXT = 1
CF_UNICODETEXT = 13
CF_HDROP = 15
GMEM_MOVEABLE = 0x0002


class DROPFILES(ctypes.Structure):
    _fields_ = [
        ("pFiles", wintypes.DWORD),
        ("pt", wintypes.POINT),
        ("fNC", wintypes.BOOL),
        ("fWide", wintypes.BOOL),
    ]


def _user32():
    if os.name != "nt":
        raise OSError("文件剪贴板仅支持 Windows")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL
    return user32, kernel32


def _open_clipboard(user32, attempts: int = 10):
    for _index in range(attempts):
        if user32.OpenClipboard(None):
            return
        ctypes.windll.kernel32.Sleep(20)
    raise ctypes.WinError(ctypes.get_last_error())


def _alloc_bytes(kernel32, data: bytes):
    handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    pointer = kernel32.GlobalLock(handle)
    if not pointer:
        kernel32.GlobalFree(handle)
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        ctypes.memmove(pointer, data, len(data))
    finally:
        kernel32.GlobalUnlock(handle)
    return handle


def _dropfiles_bytes(paths: list[Path]) -> bytes:
    header = DROPFILES()
    header.pFiles = ctypes.sizeof(DROPFILES)
    header.fWide = True
    payload = b"".join(
        str(path).encode("utf-16-le") + b"\x00\x00"
        for path in paths
    ) + b"\x00\x00"
    return bytes(header) + payload


def set_file_clipboard(paths) -> list[str]:
    values = [Path(value).resolve() for value in paths]
    if not values:
        raise ValueError("没有可复制的文件")
    missing = [str(path) for path in values if not path.is_file()]
    if missing:
        raise FileNotFoundError("文件不存在：%s" % missing[0])

    user32, kernel32 = _user32()
    drop_handle = _alloc_bytes(kernel32, _dropfiles_bytes(values))
    text_handle = _alloc_bytes(
        kernel32,
        ("\r\n".join(str(path) for path in values) + "\x00").encode(
            "utf-16-le"
        ),
    )
    opened = False
    try:
        _open_clipboard(user32)
        opened = True
        if not user32.EmptyClipboard():
            raise ctypes.WinError(ctypes.get_last_error())
        if not user32.SetClipboardData(CF_HDROP, drop_handle):
            raise ctypes.WinError(ctypes.get_last_error())
        drop_handle = None
        if not user32.SetClipboardData(CF_UNICODETEXT, text_handle):
            raise ctypes.WinError(ctypes.get_last_error())
        text_handle = None
        return [str(path) for path in values]
    finally:
        if opened:
            user32.CloseClipboard()
        if drop_handle:
            kernel32.GlobalFree(drop_handle)
        if text_handle:
            kernel32.GlobalFree(text_handle)


def get_file_clipboard() -> list[str]:
    user32, kernel32 = _user32()
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.DragQueryFileW.argtypes = [
        wintypes.HANDLE,
        wintypes.UINT,
        wintypes.LPWSTR,
        wintypes.UINT,
    ]
    shell32.DragQueryFileW.restype = wintypes.UINT
    _open_clipboard(user32)
    try:
        handle = user32.GetClipboardData(CF_HDROP)
        if not handle:
            return []
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            return []
        try:
            count = shell32.DragQueryFileW(
                handle, 0xFFFFFFFF, None, 0
            )
            paths = []
            for index in range(count):
                length = shell32.DragQueryFileW(
                    handle, index, None, 0
                )
                buffer = ctypes.create_unicode_buffer(length + 1)
                shell32.DragQueryFileW(
                    handle, index, buffer, length + 1
                )
                paths.append(buffer.value)
            return paths
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()
