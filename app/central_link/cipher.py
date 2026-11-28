"""AES-GCM 分帧加密（复刻 gateway.6cbc85.js 的 `class p`）。

- 密钥 16 字节（AES-GCM-128），salt 8 字节
- IV = salt(8B) || counter(uint32 **小端**)
- 发送帧 = counter(4B LE) || ciphertext || tag(16B)
- 两方向各一个计数器，从 1 开始；收侧用 `<= last` 判定重放并拒绝
- 加密/解密共用同一个 key 与 salt（各建一个 cipher 对象），但计数器独立
"""
from __future__ import annotations

import struct

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class ReplayError(Exception):
    pass


class FrameCipher:
    def __init__(self, key: bytes, salt: bytes):
        if len(key) != 16:
            raise TypeError("key's length is not 16")
        if len(salt) != 8:
            raise TypeError("salt's length is not 8")
        self._key = key
        self._salt = salt
        self._aead = AESGCM(key)
        self._tx = 1
        self._rx_last = 0

    def _iv(self, counter: int) -> bytes:
        return self._salt + struct.pack("<I", counter)

    def encrypt(self, plaintext: bytes) -> bytes:
        if self._tx > 0xFFFFFFFF:
            raise OverflowError("self counter overflow")
        c = self._tx
        self._tx += 1
        ct = self._aead.encrypt(self._iv(c), plaintext, None)
        return struct.pack("<I", c) + ct

    def decrypt(self, frame: bytes) -> bytes:
        if len(frame) < 4 + 16:
            raise ValueError("frame too short")
        counter = struct.unpack("<I", frame[:4])[0]
        if counter <= self._rx_last:
            raise ReplayError(f"replay attack: counter {counter} <= {self._rx_last}")
        # 必须先验 tag 再推进计数器：否则一条伪造帧（counter 很大、tag 非法）
        # 就能把 _rx_last 顶到极高，之后所有真实帧都被误判 replay，RX 永久废掉。
        try:
            plain = self._aead.decrypt(self._iv(counter), frame[4:], None)
        except InvalidTag as exc:
            raise ValueError("authentication or decryption failed") from exc
        self._rx_last = counter
        return plain
