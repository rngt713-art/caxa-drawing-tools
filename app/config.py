import base64
import ctypes
from ctypes import wintypes
import json
import os
import sys
import tempfile

try:
    import win32crypt
except Exception:
    win32crypt = None


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_byte)),
    ]


def _configure_dpapi_dlls():
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    return crypt32, kernel32


def _dpapi_protect(data: bytes) -> bytes:
    source_buffer = ctypes.create_string_buffer(data)
    source = _DataBlob(
        len(data), ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_byte))
    )
    target = _DataBlob()
    crypt32, kernel32 = _configure_dpapi_dlls()
    if not crypt32.CryptProtectData(
        ctypes.byref(source),
        "caxa-uploader",
        None,
        None,
        None,
        0x1,
        ctypes.byref(target),
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(target.pbData, target.cbData)
    finally:
        if target.pbData:
            kernel32.LocalFree(ctypes.cast(target.pbData, ctypes.c_void_p))


def _dpapi_unprotect(data: bytes) -> bytes:
    source_buffer = ctypes.create_string_buffer(data)
    source = _DataBlob(
        len(data), ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_byte))
    )
    target = _DataBlob()
    crypt32, kernel32 = _configure_dpapi_dlls()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(source),
        None,
        None,
        None,
        None,
        0x1,
        ctypes.byref(target),
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(target.pbData, target.cbData)
    finally:
        if target.pbData:
            kernel32.LocalFree(ctypes.cast(target.pbData, ctypes.c_void_p))

APP_DIR = (
    os.path.dirname(os.path.abspath(sys.executable))
    if getattr(sys, "frozen", False)
    else os.path.dirname(os.path.abspath(__file__))
)
CONFIG_PATH = os.path.join(APP_DIR, "config.json")

DEFAULTS = {
    "caxa_server_ip": "",
    "caxa_server_port": 8900,
    "caxa_user": "",
    "caxa_password_enc": "",
    "vision_server": "http://127.0.0.1:8081",
    "vision_script": "",
    "vision_thinking": False,
    "timeout_seconds": 60,
    "pending_folder": "",
    "excel_output": "",
    "dup_new_version": False,
    "borrow_only_missing": True,
    "duplicate_policy": "append_iteration",
    "start_workflow_after_upload": False,
    "workflow_performer": "",
    "workflow_template_id": 1,
    "workflow_template_instance_id": 31,
    "workflow_process_def_id": "2",
    "workflow_activity_def_id": "4",
    "query_reuse_upload_config": True,
    "query_caxa_server_ip": "",
    "query_caxa_server_port": 8900,
    "query_caxa_user": "",
    "query_caxa_password_enc": "",
    "design_tree_sort_mode": "ascii_asc",
    "ui_theme": "light",
    "last_export_dir": "",
}


def _protect(text: str) -> str:
    if not text:
        return ""
    try:
        raw = text.encode("utf-16-le")
        if win32crypt is not None:
            blob = win32crypt.CryptProtectData(
                raw, "caxa-uploader", None, None, None, 0
            )
        else:
            blob = _dpapi_protect(raw)
        return base64.b64encode(blob).decode("ascii")
    except Exception as exc:
        raise RuntimeError("DPAPI encryption failed: %s" % exc) from exc


def _unprotect_status(enc: str) -> tuple[str, bool]:
    if not enc:
        return "", True
    try:
        blob = base64.b64decode(enc)
        if win32crypt is not None:
            data = win32crypt.CryptUnprotectData(
                blob, None, None, None, 0
            )[1]
        else:
            data = _dpapi_unprotect(blob)
        return data.decode("utf-16-le"), True
    except Exception:
        return "", False


def _unprotect(enc: str) -> str:
    return _unprotect_status(enc)[0]


def load() -> dict:
    cfg = dict(DEFAULTS)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                saved = json.load(f)
            cfg.update({k: v for k, v in saved.items() if k in DEFAULTS})
        except Exception:
            pass
    # 局域网客户端：启动脚本可用环境变量 VISION_SERVER 覆盖视觉服务地址，
    # 用户不用进设置（如“客户端启动.bat”）
    env_vision = os.environ.get("VISION_SERVER", "").strip()
    if env_vision:
        cfg["vision_server"] = env_vision
    # 思维链开关只留在中央机：环境变量 VISION_THINKING=1 可开启（客户端无此入口）
    env_think = os.environ.get("VISION_THINKING", "").strip()
    if env_think:
        cfg["vision_thinking"] = env_think.lower() in ("1", "true", "yes", "on")
    return cfg


def save(cfg: dict):
    clean = {k: cfg.get(k, DEFAULTS.get(k, "")) for k in DEFAULTS}
    directory = os.path.dirname(CONFIG_PATH) or "."
    os.makedirs(directory, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=".config-",
        suffix=".tmp",
        dir=directory,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(clean, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, CONFIG_PATH)
    except Exception:
        try:
            os.remove(temporary)
        except OSError:
            pass
        raise


def set_credentials(user: str, password: str):
    cfg = load()
    cfg["caxa_user"] = user
    cfg["caxa_password_enc"] = _protect(password)
    save(cfg)


def get_password_status(cfg: dict) -> tuple[str, bool]:
    """Return (password, decrypt_ok).

    Empty stored ciphertext is a valid empty password. A non-empty ciphertext
    that cannot be decrypted under the current Windows user (for example after
    restoring a backup onto a reinstalled system) is reported separately so
    callers do not silently overwrite it with an empty password.
    """
    return _unprotect_status(str(cfg.get("caxa_password_enc") or ""))


def get_password(cfg: dict) -> str:
    return get_password_status(cfg)[0]
