"""Keyed randomness and the Tardos fingerprint code.

Every random choice (patterns, bit biases, codewords) comes from the job's secret key and a
label. The draws use only stable primitives, so a copy made today is still readable after a
library upgrade: HMAC-SHA256 seeds NumPy's SeedSequence and PCG64 bit generator (both
documented as stream-stable), and uniforms and normals are made here from the raw 64-bit words,
not with Generator methods (whose algorithms NumPy may change).
"""
from __future__ import annotations

import hashlib
import hmac
import math

import numpy as np

SCHEME = "selamark-v2"


def _words(key: bytes, n: int, *label: object) -> np.ndarray:
    msg = "/".join([SCHEME, *map(str, label)]).encode()
    digest = hmac.new(key, msg, hashlib.sha256).digest()
    seed = np.random.SeedSequence([int(x) for x in np.frombuffer(digest, dtype="<u8")])
    return np.random.PCG64(seed).random_raw(n).astype(np.uint64)


def uniform(key: bytes, n: int, *label: object) -> np.ndarray:
    """n uniforms in (0, 1), 53-bit, prefix-stable in n."""
    return ((_words(key, n, *label) >> np.uint64(11)).astype(np.float64) + 0.5) / float(1 << 53)


def normal(key: bytes, n: int, *label: object) -> np.ndarray:
    """n standard normals (Box-Muller), prefix-stable in n."""
    m = (n + 1) // 2
    u = uniform(key, 2 * m, *label)
    r = np.sqrt(-2.0 * np.log(u[0::2]))
    t = 2.0 * np.pi * u[1::2]
    return np.stack([r * np.cos(t), r * np.sin(t)], 1).ravel()[:n]


def biases(key: bytes, n_bits: int, cutoff: float) -> np.ndarray:
    """Tardos bias per bit, arcsine distributed on [cutoff, 1 - cutoff]. Prefix-stable in n_bits."""
    t = np.arcsin(np.sqrt(cutoff))
    return np.sin(t + uniform(key, n_bits, "bias") * (np.pi / 2 - 2 * t)) ** 2


def codeword(key: bytes, recipient_id: str, p: np.ndarray) -> np.ndarray:
    """Boolean codeword of one recipient: bit i is 1 with probability exactly p[i]."""
    return uniform(key, len(p), "code", recipient_id) < p


def _weights(x: np.ndarray, p: np.ndarray) -> np.ndarray:
    # Zero mean, unit variance when x ~ Bernoulli(p).
    return np.where(x, np.sqrt((1 - p) / p), -np.sqrt(p / (1 - p)))


def score(y: np.ndarray, x: np.ndarray, p: np.ndarray) -> float:
    """Symmetric Tardos score of codeword x against soft observations y in [-1, 1] (+1 = bit 1)."""
    return float(np.sum(y * _weights(x, p)))


def score_parts(y: np.ndarray, x: np.ndarray, p: np.ndarray) -> np.ndarray:
    """Each bit's share of `score`: they sum to it."""
    return y * _weights(x, p)


def log10_false_alarm_bound(s: float, y: np.ndarray, p: np.ndarray) -> float:
    """log10 of a Chernoff upper bound on P(score >= s) for a codeword drawn independently of y.

    Meaning: if this recipient's copy was NOT used, the chance that their codeword would score
    at least s against this evidence is at most 10**result. It conditions on the evidence y, so it
    needs no model of the video or the attack. It covers one pre-registered test; testing several
    files, settings or manifests needs the error budget split between them.
    """
    if s <= 0:
        return 0.0
    a, b = np.log(p), np.log1p(-p)
    hi = y * np.sqrt((1 - p) / p)
    lo = -y * np.sqrt(p / (1 - p))

    def log_bound(lam: float) -> float:
        return float(np.sum(np.logaddexp(a + lam * hi, b + lam * lo)) - lam * s)

    from scipy.optimize import minimize_scalar      # here: importing SciPy takes a second, and the app's
    res = minimize_scalar(log_bound, bounds=(0.0, 50.0), method="bounded")    # engine process starts on it
    return min(res.fun, 0.0) / math.log(10)


def false_alarm_bound(s: float, y: np.ndarray, p: np.ndarray) -> float:
    return 10 ** log10_false_alarm_bound(s, y, p)
