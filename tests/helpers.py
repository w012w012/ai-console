"""Small binary builders for PNG / MP4 / multipart test fixtures."""
from __future__ import annotations

import struct
import zlib


def png_chunk(ctype: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF)


def make_png(
    width: int = 4,
    height: int = 4,
    text_chunks: dict[str, str] | None = None,
    itxt_chunks: dict[str, str] | None = None,
    ztxt_chunks: dict[str, str] | None = None,
) -> bytes:
    """Build a minimal valid-header PNG with optional text metadata chunks."""
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    out = [sig, png_chunk(b"IHDR", ihdr)]
    for k, v in (text_chunks or {}).items():
        out.append(png_chunk(b"tEXt", k.encode("latin-1") + b"\x00" + v.encode("latin-1")))
    for k, v in (ztxt_chunks or {}).items():
        out.append(png_chunk(b"zTXt", k.encode("latin-1") + b"\x00\x00" + zlib.compress(v.encode("utf-8"))))
    for k, v in (itxt_chunks or {}).items():
        payload = k.encode("latin-1") + b"\x00\x00\x00en\x00\x00" + v.encode("utf-8")
        out.append(png_chunk(b"iTXt", payload))
    raw = b"\x00" * (width * height * 3 + height)
    out.append(png_chunk(b"IDAT", zlib.compress(raw)))
    out.append(png_chunk(b"IEND", b""))
    return b"".join(out)


def _box(ctype: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), ctype) + payload


def make_mp4(duration_s: float = 12.5, timescale: int = 1000, width: int = 1280, height: int = 720) -> bytes:
    """Build a tiny synthetic MP4 with moov/mvhd + trak/tkhd (enough for metadata parsing)."""
    duration = int(duration_s * timescale)
    mvhd = b"\x00\x00\x00\x00" + b"\x00" * 8 + struct.pack(">II", timescale, duration) + b"\x00" * 80
    tkhd = b"\x00" * 76 + struct.pack(">II", width << 16, height << 16)
    moov = _box(b"moov", _box(b"mvhd", mvhd) + _box(b"trak", _box(b"tkhd", tkhd)))
    ftyp = _box(b"ftyp", b"isom\x00\x00\x02\x00isom")
    mdat = _box(b"mdat", b"\x00" * 16)
    return ftyp + moov + mdat


def make_multipart(
    fields: dict[str, str],
    files: list[tuple[str, str, bytes, str]],
    boundary: str = "----ai-console-test-boundary",
) -> tuple[bytes, str]:
    parts: list[bytes] = []
    for k, v in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        )
    for name, filename, content, ctype in files:
        parts.append(
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
                f'filename="{filename}"\r\nContent-Type: {ctype}\r\n\r\n'
            ).encode()
            + content
            + b"\r\n"
        )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"