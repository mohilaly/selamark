"""Ed25519 signatures (RFC 8032): how the app knows an update was made by SELAMARK's own release key.

Adapted from the reference code in RFC 8032, section 6 (Simplified BSD License: see
THIRD-PARTY-NOTICES.md), in plain Python, so the app needs no library for it. `verify` is all the
app uses: it checks public data and holds no secret. `sign` and `new_secret` are for the release
tool (tools/sign_release.py) and the tests; signing happens once per release, on a computer of the
team's, not in the app.
"""
from __future__ import annotations

import hashlib
import secrets

P = 2 ** 255 - 19                                           # the field
Q = 2 ** 252 + 27742317777372353535851937790883648493       # the group's order
_D = -121665 * pow(121666, P - 2, P) % P
_SQRT_M1 = pow(2, (P - 1) // 4, P)


def _hash(data: bytes) -> int:
    return int.from_bytes(hashlib.sha512(data).digest(), "little") % Q


# Points in extended coordinates (X, Y, Z, T): x = X/Z, y = Y/Z, x*y = T/Z.

def _add(a, b):
    A, B = (a[1] - a[0]) * (b[1] - b[0]) % P, (a[1] + a[0]) * (b[1] + b[0]) % P
    C, D = 2 * a[3] * b[3] * _D % P, 2 * a[2] * b[2] % P
    E, F, G, H = B - A, D - C, D + C, B + A
    return (E * F, G * H, F * G, E * H)


def _mul(s: int, pt):
    acc = (0, 1, 1, 0)
    while s > 0:
        if s & 1:
            acc = _add(acc, pt)
        pt = _add(pt, pt)
        s >>= 1
    return acc


def _equal(a, b) -> bool:
    return (a[0] * b[2] - b[0] * a[2]) % P == 0 and (a[1] * b[2] - b[1] * a[2]) % P == 0


def _x(y: int, sign: int) -> int | None:
    """The x of the point with this y and sign; None when there is no such point."""
    if y >= P:
        return None
    x2 = (y * y - 1) * pow(_D * y * y + 1, P - 2, P) % P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (P + 3) // 8, P)
    if (x * x - x2) % P:
        x = x * _SQRT_M1 % P
    if (x * x - x2) % P:
        return None
    return P - x if (x & 1) != sign else x


_GY = 4 * pow(5, P - 2, P) % P
_G = (_x(_GY, 0), _GY, 1, _x(_GY, 0) * _GY % P)


def _compress(pt) -> bytes:
    zi = pow(pt[2], P - 2, P)
    x, y = pt[0] * zi % P, pt[1] * zi % P
    return (y | ((x & 1) << 255)).to_bytes(32, "little")


def _decompress(b: bytes):
    y = int.from_bytes(b, "little")
    sign, y = y >> 255, y & ((1 << 255) - 1)
    x = _x(y, sign)
    return None if x is None else (x, y, 1, x * y % P)


def _expand(secret: bytes) -> tuple[int, bytes]:
    if len(secret) != 32:
        raise ValueError("an Ed25519 secret is 32 bytes")
    h = hashlib.sha512(secret).digest()
    return (int.from_bytes(h[:32], "little") & ((1 << 254) - 8)) | (1 << 254), h[32:]


def new_secret() -> bytes:
    return secrets.token_bytes(32)


def public_key(secret: bytes) -> bytes:
    return _compress(_mul(_expand(secret)[0], _G))


def sign(secret: bytes, message: bytes) -> bytes:
    a, prefix = _expand(secret)
    public = _compress(_mul(a, _G))
    r = _hash(prefix + message)
    R = _compress(_mul(r, _G))
    return R + ((r + _hash(R + public + message) * a) % Q).to_bytes(32, "little")


def verify(public: bytes, message: bytes, sig: bytes) -> bool:
    """Whether `sig` is `public`'s signature of `message`. Anything malformed is False, never an error."""
    if len(public) != 32 or len(sig) != 64:
        return False
    A, R = _decompress(public), _decompress(sig[:32])
    if A is None or R is None:
        return False
    s = int.from_bytes(sig[32:], "little")
    if s >= Q:                                  # one form per signature (RFC 8032, 5.1.7)
        return False
    return _equal(_mul(s, _G), _add(R, _mul(_hash(sig[:32] + public + message), A)))
