from __future__ import annotations

import os
import pytest

from app.central_link import cipher, codec, ecjpake


def test_codec_roundtrip_and_truncation():
    payload = {"jsonrpc": "2.0", "id": 1, "method": "/api/getDevList", "params": {"ok": True}}
    buf = codec.encode(payload)
    assert codec.decode(buf) == payload
    with pytest.raises(ValueError):
        codec.decode(buf[:-3])


def test_cipher_encrypt_decrypt_and_replay():
    key = os.urandom(16)
    salt = os.urandom(8)
    tx = cipher.FrameCipher(key, salt)
    rx = cipher.FrameCipher(key, salt)

    f1 = tx.encrypt(b"hello-hub")
    f2 = tx.encrypt(b"second-frame")
    assert rx.decrypt(f1) == b"hello-hub"
    assert rx.decrypt(f2) == b"second-frame"
    with pytest.raises(cipher.ReplayError):
        rx.decrypt(f1)


def test_ecjpake_handshake_shared_key():
    from app.central_link import CentralLink
    link = CentralLink("127.0.0.1", 80)
    assert link.connected is False
    link.session_established = True
    link.ws = object()
    assert link.connected is True

    c = ecjpake.ECJPAKE(ecjpake.ROLE_CLIENT, "123456")
    s = ecjpake.ECJPAKE(ecjpake.ROLE_SERVER, "123456")

    r1_c = c.write_round_one()
    r1_s = s.write_round_one()
    c.read_round_one(r1_s)
    s.read_round_one(r1_c)

    r2_c = c.write_round_two()
    r2_s = s.write_round_two()
    assert c.read_round_two(r2_s) == s.read_round_two(r2_c)
