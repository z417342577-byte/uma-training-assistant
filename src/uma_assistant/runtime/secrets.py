from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
from pathlib import Path


class SecretStoreError(RuntimeError):
    pass


class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


class DpapiSecretStore:
    """Stores one secret per name encrypted with the current Windows user's DPAPI key."""

    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _blob(data: bytes) -> tuple[DATA_BLOB, ctypes.Array]:
        buffer = ctypes.create_string_buffer(data)
        blob = DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)))
        return blob, buffer

    @staticmethod
    def _crypt32():
        if os.name != "nt":
            raise SecretStoreError("DPAPI 仅支持 Windows")
        library = ctypes.WinDLL("crypt32", use_last_error=True)
        library.CryptProtectData.argtypes = [
            ctypes.POINTER(DATA_BLOB), wt.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(DATA_BLOB)
        ]
        library.CryptUnprotectData.argtypes = [
            ctypes.POINTER(DATA_BLOB), ctypes.POINTER(wt.LPWSTR), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(DATA_BLOB)
        ]
        library.CryptProtectData.restype = wt.BOOL
        library.CryptUnprotectData.restype = wt.BOOL
        return library

    def _path(self, name: str) -> Path:
        safe = "".join(char for char in name if char.isalnum() or char in "_-.")
        if not safe:
            raise ValueError("凭据名称无效")
        return self.directory / f"{safe}.dpapi"

    def set(self, name: str, value: str) -> None:
        if not value:
            self.delete(name)
            return
        library = self._crypt32()
        source, _source_buffer = self._blob(value.encode("utf-8"))
        output = DATA_BLOB()
        if not library.CryptProtectData(ctypes.byref(source), "UmaAssistant", None, None, None, 0x01, ctypes.byref(output)):
            raise SecretStoreError(f"DPAPI 加密失败：{ctypes.get_last_error()}")
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        try:
            encrypted = ctypes.string_at(output.pbData, output.cbData)
            self._path(name).write_bytes(encrypted)
        finally:
            kernel32.LocalFree(ctypes.cast(output.pbData, ctypes.c_void_p))

    def get(self, name: str) -> str:
        path = self._path(name)
        if not path.is_file():
            return ""
        library = self._crypt32()
        source, _source_buffer = self._blob(path.read_bytes())
        output = DATA_BLOB()
        if not library.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 0x01, ctypes.byref(output)):
            raise SecretStoreError(f"DPAPI 解密失败：{ctypes.get_last_error()}")
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        try:
            return ctypes.string_at(output.pbData, output.cbData).decode("utf-8")
        finally:
            kernel32.LocalFree(ctypes.cast(output.pbData, ctypes.c_void_p))

    def delete(self, name: str) -> None:
        self._path(name).unlink(missing_ok=True)
