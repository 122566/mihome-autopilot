"""业务帧编解码（复刻 `Nr` 与 `h`）。

DATA 帧载荷 = [原始长度:uint32 小端][raw-deflate(JSON)]，解压时跳过前 4 字节。
"""
from __future__ import annotations

import json
import struct
import zlib


def _deflate_raw(data: bytes) -> bytes:
    co = zlib.compressobj(9, zlib.DEFLATED, -15)
    return co.compress(data) + co.flush()


def _inflate_raw(data: bytes) -> bytes:
    co = zlib.decompressobj(-15)
    out = co.decompress(data)
    # flush 出缓冲区残留；未结束的流（eof 为 False）说明数据被截断
    out += co.flush()
    if not co.eof:
        raise ValueError("deflate 流不完整（可能被截断）")
    return out


def encode(payload) -> bytes:
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
    return struct.pack("<I", len(raw)) + _deflate_raw(raw)


def decode(buf: bytes):
    if len(buf) < 4:
        raise ValueError("frame too short")
    want = struct.unpack("<I", buf[:4])[0]
    raw = _inflate_raw(buf[4:])
    # 帧头带了原始长度，就该校验。截断的 deflate 流用 decompressobj 不会报错，
    # 只会静默返回半截数据 → json 解析出个残缺对象或抛莫名的 JSONDecodeError。
    if want and len(raw) != want:
        raise ValueError(f"帧长度不符：头声明 {want}，实际解出 {len(raw)}")
    return json.loads(raw.decode())


def peek_len(buf: bytes) -> int:
    return struct.unpack("<I", buf[:4])[0] if len(buf) >= 4 else -1
