from __future__ import annotations

import struct
import zlib
from pathlib import Path


def save_bgra_bmp(path: str | Path, captured) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    width, height = captured.width, captured.height
    row_bytes = width * 4
    if len(captured.data) < row_bytes * height:
        raise ValueError("截图像素数据长度不足")
    file_size = 54 + row_bytes * height
    header = struct.pack("<2sIHHI", b"BM", file_size, 0, 0, 54)
    dib = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 32, 0, row_bytes * height, 0, 0, 0, 0)
    with target.open("wb") as handle:
        handle.write(header)
        handle.write(dib)
        for y in range(height - 1, -1, -1):
            handle.write(captured.data[y * captured.stride : y * captured.stride + row_bytes])
    return target


def save_bgra_png(path: str | Path, captured) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    width, height = captured.width, captured.height
    if width <= 0 or height <= 0:
        raise ValueError("截图尺寸无效")
    row_bytes = width * 4
    if len(captured.data) < row_bytes * height:
        raise ValueError("截图像素数据长度不足")
    raw = bytearray()
    for y in range(height):
        row = captured.data[y * captured.stride : y * captured.stride + row_bytes]
        rgb = bytearray(width * 3)
        rgb[0::3] = row[2::4]
        rgb[1::3] = row[1::4]
        rgb[2::3] = row[0::4]
        raw.append(0)
        raw.extend(rgb)

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)

    signature = b"\x89PNG\r\n\x1a\n"
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    compressed = zlib.compress(bytes(raw), 6)
    target.write_bytes(signature + chunk(b"IHDR", header) + chunk(b"IDAT", compressed) + chunk(b"IEND", b""))
    return target
