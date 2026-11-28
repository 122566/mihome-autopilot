"""ECJPAKE（secp256k1，米家中枢网关/极客版定制实现）纯 Python 复刻。

来源：网关前端 bundle `gateway.<hash>.js` 中的 `class u`，逐行比对还原。

线上编码（三处不对称，照抄即可）：
    #K(pt) = [uint32be 65][0x04][X32be][Y32be]       69B   —— 仅用于 ZKP 哈希输入
    #P(pt) = [0x41][0x04][X32be][Y32be]              66B   —— 线上点
    #D(zk) = #P(V) || [0x20] || r32be                99B   —— ZKP
    #V()   = [0x03][uint16be 22]                      3B    —— 仅 server→client 带

往返结构：
    client→server: #P(S) || #D(zk)                   165B
    server→client: #V() || #P(S) || #D(zk)           168B
读取侧按 role 决定是否跳过前 3 字节。

数学（关键）：n = x3*curveOrder + secret，模 N 恒等于 secret；
故两侧 m = long_priv * secret，共享点
    v = (S_peer - long_peer * m_self) * long_self
对两侧对称，结果为 sha256(v.x) 32B。
"""
from __future__ import annotations

import hashlib
import secrets

from ecdsa import SECP256k1
from ecdsa.ellipticcurve import Point

CURVE = SECP256k1.curve
G: Point = SECP256k1.generator
N: int = SECP256k1.order
VERSION_BYTES = bytes([3, 0, 22])
ROLE_CLIENT, ROLE_SERVER = "client", "server"


def _be32(v: int) -> bytes:
    return (int(v) % N).to_bytes(32, "big")


def _pt(p: Point) -> Point:
    if p.x() is None or p.y() is None:      # 无穷远点：Point 的 x/y 是 None
        raise ValueError("点是无穷远点，拒绝参与运算")
    return Point(CURVE, p.x(), p.y(), N)


def ser_k(p: Point) -> bytes:
    out = bytearray(69)
    out[0:4] = (65).to_bytes(4, "big")
    out[4] = 0x04
    out[5:37] = _be32(p.x())
    out[37:69] = _be32(p.y())
    return bytes(out)


def ser_p(p: Point) -> bytes:
    out = bytearray(66)
    out[0] = 0x41
    out[1] = 0x04
    out[2:34] = _be32(p.x())
    out[34:66] = _be32(p.y())
    return bytes(out)


def ser_d(v: Point, r: int) -> bytes:
    out = bytearray(99)
    out[0:66] = ser_p(v)
    out[66] = 0x20
    out[67:99] = _be32(r)
    return bytes(out)


def parse_p(buf: bytes) -> Point:
    if len(buf) != 66 or buf[0] != 0x41 or buf[1] != 0x04:
        raise ValueError(f"非法点编码 len={len(buf)} head={buf[:2].hex()}")
    x = int.from_bytes(buf[2:34], "big")
    y = int.from_bytes(buf[34:66], "big")
    p = CURVE.p()
    if (y * y - (x * x * x + CURVE.a() * x + CURVE.b())) % p != 0:
        raise ValueError("点不在曲线上")
    return Point(CURVE, x, y, N)


def parse_d(buf: bytes) -> tuple[Point, int]:
    if len(buf) != 99 or buf[66] != 0x20:
        raise ValueError(f"非法 ZKP 编码 len={len(buf)}")
    r = int.from_bytes(buf[67:99], "big")
    # r 必须在 [1, N-1]。r=0 会让 r*G 变成无穷远点（x/y 为 None），
    # 后续点运算抛 TypeError 而不是干净的协议错误；r>=N 则是非规范编码。
    if not 0 < r < N:
        raise ValueError(f"非法 ZKP 标量 r={r}")
    return parse_p(buf[0:66]), r


class ECJPAKE:
    def __init__(self, role: str, secret: str):
        if role not in (ROLE_CLIENT, ROLE_SERVER):
            raise ValueError('role 只能是 "client" 或 "server"')
        self.role = role
        self.peer_role = ROLE_SERVER if role == ROLE_CLIENT else ROLE_CLIENT
        self.secret_int = int.from_bytes(secret.encode(), "big")
        self.step = 0
        self.x1 = self.x2 = 0                 # short / long 私钥
        self.S_self = self.L_self = None      # #A / #_
        self.sh_peer = self.l_peer = None     # #T / #B
        self.failed = False

    # ---------------- ZKP ----------------
    @staticmethod
    def _hash_z(base: Point, pub: Point, v: Point, role_name: str) -> int:
        # bundle #z(e,t,r,i,n)：拼接顺序是 K(base) || K(V) || K(pub) || u32(len)||role。
        # 注意 V 在 pub 之前——这是线上实测确认的顺序（拿真实客户端 R1 验签通过）。
        nb = role_name.encode()
        blob = ser_k(base) + ser_k(v) + ser_k(pub) + len(nb).to_bytes(4, "big") + nb
        return int.from_bytes(hashlib.sha256(blob).digest(), "big") % N

    @classmethod
    def _sign(cls, base: Point, priv: int, role_name: str) -> tuple[Point, int]:
        k = secrets.randbelow(N - 1) + 1
        V = k * base
        z = cls._hash_z(base, priv * base, V, role_name)   # pub = priv*base（非 priv*G）
        return V, (k - z * priv) % N

    @classmethod
    def _verify(cls, base: Point, pub: Point, V: Point, r: int, role_name: str) -> bool:
        z = cls._hash_z(base, pub, V, role_name)
        return _pt(_pt(r * base) + _pt(z * pub)) == _pt(V)

    # ---------------- round 1 ----------------
    def write_round_one(self) -> bytes:
        if self.step != 0:
            raise RuntimeError("顺序错误：write_round_one")
        self.x1 = secrets.randbelow(N - 1) + 1
        self.x2 = secrets.randbelow(N - 1) + 1
        self.S_self, self.L_self = self.x1 * G, self.x2 * G
        V1, r1 = self._sign(G, self.x1, self.role)
        V2, r2 = self._sign(G, self.x2, self.role)
        self.step = 1
        return ser_p(self.S_self) + ser_d(V1, r1) + ser_p(self.L_self) + ser_d(V2, r2)

    def read_round_one(self, data: bytes) -> None:
        if self.step != 1:
            raise RuntimeError("顺序错误：read_round_one")
        if len(data) != 330:
            raise ValueError(f"round one 长度 {len(data)} != 330")
        self.sh_peer = parse_p(data[0:66])
        V1, r1 = parse_d(data[66:165])
        self.l_peer = parse_p(data[165:231])
        V2, r2 = parse_d(data[231:330])
        if not self._verify(G, self.sh_peer, V1, r1, self.peer_role):
            self.failed = True
            raise ValueError("ECJPAKE round one 校验失败（short 点）")
        if not self._verify(G, self.l_peer, V2, r2, self.peer_role):
            self.failed = True
            raise ValueError("ECJPAKE round one 校验失败（long 点）")
        self.step = 2

    # ---------------- round 2 ----------------
    def write_round_two(self) -> bytes:
        if self.step != 2:
            raise RuntimeError("顺序错误：write_round_two")
        # 签名基点：己方 short + 对端 short + 对端 long
        base = _pt(_pt(self.S_self + self.sh_peer) + self.l_peer)
        # x3*curveOrder + secret ≡ secret (mod N)
        n = self.secret_int % N
        s = (self.x2 * n) % N
        S = s * base
        V, r = self._sign(base, s, self.role)
        self.step = 3
        body = ser_p(S) + ser_d(V, r)
        return (VERSION_BYTES + body) if self.role == ROLE_SERVER else body

    def read_round_two(self, data: bytes) -> bytes:
        if self.step != 3:
            raise RuntimeError("顺序错误：read_round_two")
        # 校验基点：己方 short + 己方 long + 对端 short（== 对端签名基点）
        base = _pt(_pt(self.S_self + self.L_self) + self.sh_peer)
        body = data[3:] if self.role == ROLE_CLIENT else data
        if len(body) != 165:
            raise ValueError(f"round two 主体 {len(body)} != 165")
        peer_S = parse_p(body[0:66])
        V, r = parse_d(body[66:165])
        if not self._verify(base, peer_S, V, r, self.peer_role):
            self.failed = True
            raise ValueError("ECJPAKE round two 校验失败（登录码不匹配？）")
        m = (self.x2 * (self.secret_int % N)) % N
        v = _pt((_pt(peer_S) + _pt(self.l_peer * m) * -1)) * self.x2
        self.step = 4
        return hashlib.sha256(_be32(v.x())).digest()
