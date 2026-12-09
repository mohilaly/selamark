"""Ed25519 signatures (RFC 8032), checked against the RFC's own test vectors and against OpenSSL."""

import base64
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

from selamark_app import signature

# RFC 8032, section 7.1, tests 1 to 3 and "SHA(abc)": secret, public key, message, signature.
VECTORS = [
    (
        "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
        "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
        "",
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b",
    ),
    (
        "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
        "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
        "72",
        "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00",
    ),
    (
        "c5aa8df43f9f837bedb7442f31dcb7b166d38535076f094b85ce3a2e0b4458f7",
        "fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025",
        "af82",
        "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a",
    ),
    (
        "833fe62409237b9d62ec77587520911e9a759cec1d19755b7da901b96dca3d42",
        "ec172b93ad5e563bf4932c70e1245034c35467ef2efd4d64ebf819683467e2bf",
        "ddaf35a193617abacc417349ae20413112e6fa4e89a97ea20a9eeee64b55d39a2192992a274fc1a836ba3c23a3feebbd"
        "454d4423643ce80e2a9ac94fa54ca49f",
        "dc2a4459e7369633a52b1bf277839a00201009a3efbf3ecb69bea2186c26b58909351fc9ac90b3ecfdfbc7c66431e030"
        "3dca179c138ac17ad9bef1177331a704",
    ),
]


@pytest.mark.parametrize("secret, public, message, sig", VECTORS)
def test_the_rfcs_vectors(secret, public, message, sig):
    secret, public, message, sig = map(bytes.fromhex, (secret, public, message, sig))
    assert signature.public_key(secret) == public
    assert signature.sign(secret, message) == sig
    assert signature.verify(public, message, sig)


@pytest.mark.parametrize("secret, public, message, sig", VECTORS)
def test_any_change_is_refused(secret, public, message, sig):
    public, message, sig = map(bytes.fromhex, (public, message, sig))
    assert not signature.verify(public, message + b"\0", sig), "another message"
    for i in (0, 31, 32, 63):
        bad = bytearray(sig)
        bad[i] ^= 1
        assert not signature.verify(public, message, bytes(bad)), f"signature byte {i} changed"
    other = bytes.fromhex(VECTORS[0][1] if public != bytes.fromhex(VECTORS[0][1]) else VECTORS[1][1])
    assert not signature.verify(other, message, sig), "another key"


def test_a_second_form_of_the_same_signature_is_refused():
    """s and s + q pass the same equation; RFC 8032 accepts only s < q, so a signature has one form."""
    _, public, message, sig = map(bytes.fromhex, VECTORS[1])
    s = int.from_bytes(sig[32:], "little") + signature.Q
    assert not signature.verify(public, message, sig[:32] + s.to_bytes(32, "little"))


def test_a_point_written_in_a_second_form_is_refused():
    """y is written below p (RFC 8032, 5.1.3). The neutral point written as y = p + 1 would take any
    signature of the form ([s]B, s), for any message."""
    s = 12345
    forged = signature._compress(signature._mul(s, signature._G)) + s.to_bytes(32, "little")
    assert signature.verify((1).to_bytes(32, "little"), b"anything", forged), (
        "the canonical form, as the RFC allows"
    )
    assert not signature.verify((signature.P + 1).to_bytes(32, "little"), b"anything", forged)


@pytest.mark.parametrize(
    "public, sig",
    [
        (b"", bytes(64)),
        (bytes(31), bytes(64)),
        (bytes(33), bytes(64)),
        (bytes(32), bytes(63)),
        (bytes(32), bytes(65)),
        (b"\xff" * 32, bytes(64)),
    ],
)  # y >= p: not a point
def test_wrong_lengths_and_non_points_are_refused_not_raised(public, sig):
    assert signature.verify(public, b"x", sig) is False


def test_a_new_key_signs_and_verifies():
    secret = signature.new_secret()
    assert len(secret) == 32 and secret != signature.new_secret()
    pub = signature.public_key(secret)
    assert signature.verify(pub, b"SHA256SUMS", signature.sign(secret, b"SHA256SUMS"))


def openssl_3() -> bool:
    """An openssl that signs a raw message with Ed25519 (`pkeyutl -rawin`): OpenSSL 3 or later. macOS's
    own /usr/bin/openssl is LibreSSL, which cannot."""
    if shutil.which("openssl") is None:
        return False
    said = subprocess.run(["openssl", "version"], capture_output=True, text=True).stdout.split()
    return (
        len(said) > 1
        and said[0] == "OpenSSL"
        and said[1].split(".")[0].isdigit()
        and int(said[1].split(".")[0]) >= 3
    )


@pytest.mark.skipif(not openssl_3(), reason="needs OpenSSL 3 or later (pkeyutl -rawin)")
def test_openssl_and_this_module_agree(tmp_path):
    """The same key through OpenSSL makes the same signature, and OpenSSL's own signature verifies here."""
    secret, public, message, sig = map(bytes.fromhex, VECTORS[2])
    (tmp_path / "k.der").write_bytes(bytes.fromhex("302e020100300506032b657004220420") + secret)
    (tmp_path / "m").write_bytes(message)
    run = lambda *a: subprocess.run(["openssl", *a], cwd=tmp_path, check=True, capture_output=True)
    run("pkey", "-inform", "DER", "-in", "k.der", "-out", "k.pem")
    run("pkeyutl", "-sign", "-inkey", "k.pem", "-rawin", "-in", "m", "-out", "s")
    assert (tmp_path / "s").read_bytes() == sig
    run("genpkey", "-algorithm", "ed25519", "-out", "n.pem")
    run("pkey", "-in", "n.pem", "-pubout", "-outform", "DER", "-out", "n.pub")
    run("pkeyutl", "-sign", "-inkey", "n.pem", "-rawin", "-in", "m", "-out", "n.sig")
    pub = (tmp_path / "n.pub").read_bytes()[-32:]
    assert signature.verify(pub, message, (tmp_path / "n.sig").read_bytes())
    assert not signature.verify(pub, message + b"!", (tmp_path / "n.sig").read_bytes())


# ---------- SECURITY.md: checking a release by hand, with OpenSSL ----------

ROOT = Path(__file__).parents[2]
SPKI = bytes.fromhex(
    "302a300506032b6570032100"
)  # DER of an Ed25519 public key, up to its 32 bytes (RFC 8410)


def pem(public: bytes) -> str:
    return f"-----BEGIN PUBLIC KEY-----\n{base64.b64encode(SPKI + public).decode()}\n-----END PUBLIC KEY-----"


def unindented(path: Path) -> str:
    """A Markdown file with each line's indent taken off (its code blocks sit inside a list)."""
    return "\n".join(ln.strip() for ln in path.read_text(encoding="utf-8").splitlines())


def test_security_md_gives_the_release_key_built_into_the_app():
    """The key printed for a check by hand is the one the app checks with, as hex and as OpenSSL reads it."""
    from selamark_app import update

    doc = unindented(ROOT / "SECURITY.md")
    (key,) = update.RELEASE_KEYS
    assert key in doc and pem(bytes.fromhex(key)) in doc
    assert "tools/sign_release.py verify" not in doc, "a check by hand runs no code from the repository"


@pytest.mark.skipif(not openssl_3(), reason="needs OpenSSL 3 or later (pkeyutl -rawin)")
def test_the_check_security_md_gives_accepts_a_signature_and_refuses_a_changed_list(tmp_path):
    """SECURITY.md's own commands, run as written on files named as it names them: the key as PEM,
    the hex signature turned into bytes, then OpenSSL's verdict."""
    doc = unindented(ROOT / "SECURITY.md")
    (verify,) = re.findall(r"^openssl pkeyutl -verify .*$", doc, re.M)
    (to_bytes,) = re.findall(r"^xxd -r -p .*$", doc, re.M)
    _, public, message, sig = map(bytes.fromhex, VECTORS[2])
    (tmp_path / "selamark-release.pem").write_text(pem(public) + "\n")
    (tmp_path / "SHA256SUMS.txt").write_bytes(message)
    (tmp_path / "SHA256SUMS.txt.sig").write_text(sig.hex() + "\n")
    src, out = re.fullmatch(r"xxd -r -p (\S+) > (\S+)", to_bytes).groups()
    if shutil.which("xxd"):
        with open(tmp_path / out, "wb") as f:
            subprocess.run(["xxd", "-r", "-p", src], cwd=tmp_path, stdout=f, check=True)
    else:
        (tmp_path / out).write_bytes(bytes.fromhex((tmp_path / src).read_text()))
    assert (tmp_path / out).read_bytes() == sig
    ok = subprocess.run(shlex.split(verify), cwd=tmp_path, capture_output=True, text=True)
    assert ok.returncode == 0 and "Signature Verified Successfully" in ok.stdout, ok.stdout + ok.stderr
    (tmp_path / "SHA256SUMS.txt").write_bytes(message + b"!")
    bad = subprocess.run(shlex.split(verify), cwd=tmp_path, capture_output=True, text=True)
    assert bad.returncode != 0 and "Signature Verified Successfully" not in bad.stdout
