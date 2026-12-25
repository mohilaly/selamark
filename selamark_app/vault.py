"""The online vault: a person's jobs in their own storage bucket (selamark_app/s3.py), encrypted on this
computer before they leave it, so any computer they sign in on lists every job and can trace a file
against all of them. The copies are never sent, and a trace never needs them.

What is in the bucket:

    vault.json                 the vault's id, and its key locked twice: by the passphrase and by the
                               recovery key (scrypt, then AES-256-GCM)
    jobs/<id>/<revision>       a job: its key file, and when it was made
    refs/<sha256>              its film's saved reference, as it lies beside the key file: already sealed
                               with the job's own key (sela_mark/reference.py)
    tracks/<id>                its film's activity track, so a search can rule the job out without its film
    checks/<id>/<id>           one check made against it

An id is an HMAC of the job's secret key, so one job has one id on every computer, two jobs of one name
have two, and an id tells nothing. Each object but `refs` is sealed with a key of its own (HKDF of the
vault's key and the object's name) and with the vault's id and the object's name as associated data: an
object moved, swapped or taken from another vault does not open.

A sync only ever adds. The reference goes first and the job after it, so a job that is listed is whole. A
changed key file is a new revision, made only if no other computer made it first. Nothing online is
deleted or replaced by anything else. A key file of this computer's own changes in one way: one with no
reference takes the reference another computer made for that job.

Plain Python, no Qt: it runs in the engine's process.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import enum
import hashlib
import hmac
import io
import json
import os
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from sela_mark.checks import checks_log
from sela_mark.detect import activity_track
from sela_mark.embed import Manifest, sha256
from sela_mark.errors import EngineError
from sela_mark.progress import CancelToken, Progress, Reporter, check
from sela_mark.reference import opened

from .s3 import Bucket, BucketError, Object
from .s3 import Why as Fault
from .search import DiskMemo

VERSION = 1
MAGIC = b"SELAMARK-VLT\x01"  # before every sealed object: the format and its version
CODE = "SELAMARK-online-1:"  # before a sign-in code
NONCE = 12
SCRYPT_N, SCRYPT_R, SCRYPT_P = 1 << 17, 8, 1  # about half a second and 128 MB per try
SCRYPT_MOST = (1 << 20, 16, 4)  # what a vault may ask of this computer
SHORTEST = 12  # characters of a passphrase
RECOVERY_BYTES = 20  # 160 random bits: 32 letters and digits


class Why(enum.Enum):
    WRONG_PASSPHRASE = "wrong passphrase"
    WEAK = "weak passphrase"
    BAD_CODE = "bad code"
    NO_VAULT = "no vault"  # the bucket holds none yet
    EXISTS = "exists"  # the bucket already holds one
    LATER_VERSION = "later version"
    DAMAGED = "damaged"


class VaultError(Exception):
    def __init__(self, why: Why, detail: str = ""):
        super().__init__(f"{why.value}: {detail}" if detail else why.value)
        self.why = why


@dataclass(frozen=True)
class Connection:
    """The bucket and the key that opens it (the storage's, not the vault's)."""

    endpoint: str
    bucket: str
    key_id: str
    secret: str = field(repr=False)

    def open(self) -> Bucket:
        return Bucket(self.endpoint, self.bucket, self.key_id, self.secret)

    def to_raw(self) -> dict[str, str]:
        return dict(endpoint=self.endpoint, bucket=self.bucket, key_id=self.key_id, secret=self.secret)

    @staticmethod
    def from_raw(d: dict) -> Connection:
        return Connection(*(str(d[k]) for k in ("endpoint", "bucket", "key_id", "secret")))


@dataclass(frozen=True)
class Access:
    """A vault opened: what this computer keeps, in the system's own credential store, while signed in."""

    connection: Connection
    vault_id: str
    key: bytes = field(repr=False)

    def dumps(self) -> str:
        return json.dumps(dict(connection=self.connection.to_raw(), vault=self.vault_id, key=self.key.hex()))

    @staticmethod
    def loads(text: str) -> Access:
        d = json.loads(text)
        return Access(Connection.from_raw(d["connection"]), str(d["vault"]), bytes.fromhex(d["key"]))


# ---------- locks: the passphrase, the recovery key, the sign-in code ----------


def _aes(key: bytes):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    return AESGCM(key)


def _stretch(secret: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    text = unicodedata.normalize("NFKC", secret).encode("utf-8")
    return Scrypt(salt=salt, length=32, n=n, r=r, p=p).derive(text)


def _lock(secret: str, data: bytes, about: str) -> dict:
    salt, nonce = os.urandom(16), os.urandom(NONCE)
    key = _stretch(secret, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    return dict(
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        salt=salt.hex(),
        nonce=nonce.hex(),
        locked=_aes(key).encrypt(nonce, data, about.encode()).hex(),
    )


def _unlock(secret: str, d: dict, about: str) -> bytes | None:
    """What `_lock` locked, None when `secret` does not open it."""
    from cryptography.exceptions import InvalidTag

    try:
        cost = tuple(int(d[k]) for k in ("n", "r", "p"))
        salt, nonce, locked = (bytes.fromhex(d[k]) for k in ("salt", "nonce", "locked"))
        if not all(0 < c <= most for c, most in zip(cost, SCRYPT_MOST, strict=True)):
            raise ValueError("it asks for more work than any vault does")
        key = _stretch(secret, salt, *cost)
        return _aes(key).decrypt(nonce, locked, about.encode())
    except InvalidTag:
        return None
    except (KeyError, TypeError, ValueError) as e:
        raise VaultError(Why.DAMAGED, str(e)) from e


def _recovery(text: str) -> str:
    """A recovery key as it was made, however it was typed."""
    return re.sub(r"[\s-]", "", text).upper()


def _typed(secret: str) -> str:
    """What a sign-in code is locked with: a passphrase as it is, a recovery key however it was typed."""
    key = _recovery(secret)
    return key if re.fullmatch(r"[A-Z2-7]{32}", key) else secret


def create(conn: Connection, passphrase: str) -> tuple[Access, str]:
    """Make a vault in an empty bucket; the access to it, and its recovery key, which is kept nowhere."""
    if len(passphrase.strip()) < SHORTEST:
        raise VaultError(Why.WEAK)
    vault_id, key = os.urandom(16).hex(), os.urandom(32)
    recovery = base64.b32encode(os.urandom(RECOVERY_BYTES)).decode("ascii")
    d = dict(
        format="SELAMARK vault",
        version=VERSION,
        vault=vault_id,
        slots=[
            dict(kind=kind) | _lock(secret, key, f"{vault_id}|{kind}")
            for kind, secret in (("passphrase", passphrase), ("recovery", recovery))
        ],
    )
    try:
        conn.open().put("vault.json", json.dumps(d, indent=2).encode(), only_new=True)
    except BucketError as e:
        if e.why is Fault.CHANGED:
            raise VaultError(Why.EXISTS) from e
        raise
    return Access(conn, vault_id, key), "-".join(re.findall("....", recovery))


def sign_in(conn: Connection, secret: str) -> Access:
    """Open the bucket's vault with its passphrase, or its recovery key."""
    bucket = conn.open()
    try:
        d = json.loads(bucket.get("vault.json"))
        if not isinstance(d, dict) or not isinstance(d.get("version"), int):
            raise ValueError("it is no vault")
        if d["version"] > VERSION:
            raise VaultError(Why.LATER_VERSION)
        vault_id, slots = str(d["vault"]), {s["kind"]: s for s in d["slots"]}
        tries = [(kind, slots[kind]) for kind in ("passphrase", "recovery") if kind in slots]
    except BucketError as e:
        if e.why is Fault.NOT_FOUND:
            raise VaultError(Why.NO_VAULT) from e
        raise
    except (ValueError, KeyError, TypeError) as e:
        raise VaultError(Why.DAMAGED, str(e)) from e
    damaged = None
    for kind, slot in tries:
        said = _recovery(secret) if kind == "recovery" else secret
        try:
            if key := _unlock(said, slot, f"{vault_id}|{kind}"):
                return Access(conn, vault_id, key)
        except VaultError as e:  # the other one may still open it
            damaged = e
    raise damaged or VaultError(Why.WRONG_PASSPHRASE)


def sign_in_code(conn: Connection, passphrase: str) -> str:
    """The bucket's address and key as one line to paste on another computer, locked with the passphrase."""
    d = _lock(_typed(passphrase), json.dumps(conn.to_raw()).encode(), CODE)
    return CODE + base64.urlsafe_b64encode(json.dumps(d, separators=(",", ":")).encode()).decode("ascii")


def read_code(code: str, passphrase: str) -> Connection:
    code = re.sub(r"\s", "", code)
    try:
        if not code.startswith(CODE):
            raise ValueError("it does not begin as one")
        d = json.loads(base64.urlsafe_b64decode(code.removeprefix(CODE)))
        plain = _unlock(_typed(passphrase), d, CODE)
        if plain is not None:
            return Connection.from_raw(json.loads(plain))
    except (VaultError, binascii.Error, ValueError, KeyError, TypeError) as e:
        raise VaultError(Why.BAD_CODE, str(e)) from e
    raise VaultError(Why.WRONG_PASSPHRASE)


# ---------- objects ----------


def _object_key(access: Access, name: str) -> tuple[bytes, bytes]:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    about = f"SELAMARK vault 1|{access.vault_id}|{name}".encode()
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=about).derive(access.key), about


def seal(access: Access, name: str, data: bytes) -> bytes:
    key, about = _object_key(access, name)
    nonce = os.urandom(NONCE)
    return MAGIC + nonce + _aes(key).encrypt(nonce, data, MAGIC + about)


def unseal(access: Access, name: str, data: bytes) -> bytes:
    from cryptography.exceptions import InvalidTag

    key, about = _object_key(access, name)
    at = len(MAGIC) + NONCE
    try:
        if not data.startswith(MAGIC):
            raise ValueError("it is not sealed as SELAMARK seals")
        return _aes(key).decrypt(data[len(MAGIC) : at], data[at:], MAGIC + about)
    except (InvalidTag, ValueError) as e:
        raise VaultError(Why.DAMAGED, f"{name}: {e or 'it was changed, or is not this object'}") from e


def _id(access: Access, what: str, text: str) -> str:
    return hmac.new(access.key, f"{what}|{text}".encode(), hashlib.sha256).hexdigest()[:32]


# ---------- a sync ----------


class Saved(enum.Enum):
    """What of a job is online."""

    COMPLETE = "online"  # its key and its film's reference: it can be traced from any computer
    KEY_ONLY = "key only"  # the job has no reference: tracing it elsewhere needs its original film
    NOT_YET = "not yet"


@dataclass(frozen=True)
class LocalJob:
    manifest: Path
    created: str


@dataclass(frozen=True)
class SyncRequest:
    access: Access
    jobs: tuple[LocalJob, ...]
    cache_dir: Path  # the search's (search.DiskMemo): where film tracks are kept
    folder: Path  # where jobs from other computers are kept


@dataclass(frozen=True)
class Synced:
    pulled: tuple[LocalJob, ...]  # jobs new to this computer
    saved: dict[Path, Saved]
    problems: tuple[str, ...]


STATE = "state.json"


def _read_state(folder: Path) -> dict:
    try:
        d = json.loads((folder / STATE).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and isinstance(d.get("jobs"), dict) else {}
    except (OSError, ValueError):
        return {}


def saved_here(folder: Path) -> dict[Path, Saved]:
    """What the last sync found online of each job, without asking again."""
    out = {}
    for s in _read_state(folder).get("jobs", {}).values():
        with contextlib.suppress(KeyError, TypeError, ValueError):
            out[Path(s["manifest"])] = Saved(s["saved"])
    return out


def sync(req: SyncRequest, progress: Reporter | None = None, cancel: CancelToken | None = None) -> Synced:
    return _Sync(req, progress, cancel).run()


class _Sync:
    def __init__(self, req: SyncRequest, progress: Reporter | None, cancel: CancelToken | None):
        self.req, self.access, self.cancel = req, req.access, cancel
        self.bucket = req.access.connection.open()
        self.memo = DiskMemo(req.cache_dir)
        self._out = progress
        self.problems: list[str] = []
        self.saved: dict[Path, Saved] = {}
        self.sent, self.to_send = 0, 1
        state = _read_state(req.folder)
        if state.get("vault") != self.access.vault_id:
            state = {"vault": self.access.vault_id, "jobs": {}}
        self.state = state

    def _say(self, text: str) -> None:
        if self._out:
            self._out(Progress("online", min(1.0, self.sent / self.to_send), text))

    def _keep_state(self) -> None:
        self.req.folder.mkdir(parents=True, exist_ok=True)
        tmp = self.req.folder / f"{STATE}.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.req.folder / STATE)

    def _alone(self, job: str, work: Callable[[], None]) -> None:
        """One job's trouble is its own; without a connection there is no use in going on."""
        check(self.cancel)
        try:
            work()
        except BucketError as e:
            if e.why is Fault.OFFLINE:
                raise
            self.problems.append(f"{job}: {fault_words(e)}")
        except (VaultError, EngineError, OSError, ValueError) as e:
            self.problems.append(f"{job}: {e}")

    def run(self) -> Synced:
        self._say("Looking at what is online")
        there = {o.key: o for o in self.bucket.list("")}
        self.there = there
        self.revisions: dict[str, int] = {}
        for k in there:
            if m := re.fullmatch(r"jobs/([0-9a-f]{32})/(\d{6})", k):
                self.revisions[m[1]] = max(int(m[2]), self.revisions.get(m[1], 0))
        mine: dict[str, tuple[LocalJob, Manifest]] = {}
        for j in self.req.jobs:
            try:
                m = Manifest.load(j.manifest)
            except (EngineError, OSError, ValueError) as e:
                self.problems.append(f"{j.manifest.name}: {e}")
                continue
            self.saved[j.manifest] = Saved.NOT_YET
            mine[_id(self.access, "job", m.key_hex)] = (j, m)
        self.to_send = 1 + sum(
            m.reference["size"] for _, m in mine.values() if m.reference and not self._ref_there(m)
        )
        try:
            for id_, (j, m) in mine.items():
                self._alone(m.job, lambda id_=id_, j=j, m=m: self._push(id_, j, m.key_hex))
            pulled: list[LocalJob] = []
            for id_ in self.revisions:
                known = self.state["jobs"].get(id_)
                if id_ in mine:
                    continue
                if known is None:
                    self._alone("A job online", lambda id_=id_: pulled.append(self._pull(id_)))
                elif known.get("unlisted") and Path(known["manifest"]).exists():
                    # Fetched by a sync that was cut off before the library could be told.
                    pulled.append(LocalJob(Path(known["manifest"]), known["created"]))
        finally:
            self._keep_state()
        self.sent = self.to_send
        self._say("Everything is online")
        return Synced(tuple(pulled), self.saved, tuple(self.problems))

    # ---------- one job, up ----------

    def _ref_there(self, m: Manifest) -> bool:
        o: Object | None = self.there.get(f"refs/{m.reference['sha256']}")
        return o is not None and o.size == m.reference["size"]

    def _push(self, id_: str, j: LocalJob, key_hex: str) -> None:
        # Read now, and once: the jobs before this one may have taken minutes, and a reference made
        # meanwhile must not be said to be online, nor named there, before it is.
        text = j.manifest.read_text(encoding="utf-8")
        m = self._checked(text, key_hex)
        self._send_reference(j, m)
        m = self._agree(id_, j, m, text)
        self._share_checks(id_, j.manifest)
        saved = Saved.COMPLETE if m.reference is not None and self._ref_there(m) else Saved.KEY_ONLY
        self.saved[j.manifest] = saved
        self.state["jobs"][id_] |= dict(manifest=str(j.manifest), saved=saved.value, unlisted=False)
        self._keep_state()
        self._send_track(id_, j, m)

    def _send_reference(self, j: LocalJob, m: Manifest) -> None:
        if m.reference is None or self._ref_there(m):
            return
        path, name = j.manifest.parent / m.reference["file"], f"refs/{m.reference['sha256']}"
        size = m.reference["size"]
        text = f"Saving {m.job} online"
        self._say(text)
        try:
            whole = path.stat().st_size == size and sha256(path) == m.reference["sha256"]
        except FileNotFoundError:
            whole = False
        if not whole:
            raise ValueError(
                "its saved reference is missing or damaged, so it can't be saved online. Make Reference makes "
                "a new one while the original film is at hand."
            )

        def tick(n: int) -> None:
            self.sent += n
            self._say(text)

        self.bucket.upload(name, path, tick, self.cancel)
        got = self.bucket.head(name)
        if got is None or got.size != size:
            raise ValueError("its saved reference did not arrive whole. It is sent again at the next sync.")
        self.there[name] = got

    def _send_track(self, id_: str, j: LocalJob, m: Manifest) -> None:
        """The track another computer tells films apart by, so that it need not download the reference of
        every film. One not known yet is made here from the reference, once: a minute or so for a film."""
        name = f"tracks/{id_}"
        track = self.memo.known_track(m.source_sha256, m.chain)
        if track is None and m.reference is not None:
            track = self.memo.known_track(m.reference["plain_sha256"], m.reference["chain"])
        if name in self.there:
            if track is None:
                self._get_track(id_, m)
            return
        if track is None and m.reference is not None and not self.state["jobs"][id_].get("no_track"):
            self._say(f"Reading {m.job} to tell its film from others")
            try:
                with opened(j.manifest) as film:
                    track = activity_track(film, m.reference["chain"], lambda _n: check(self.cancel))
            except FileNotFoundError:
                return  # the reference is not on this computer
            except (EngineError, OSError, ValueError, RuntimeError):
                self.state["jobs"][id_]["no_track"] = True  # not tried at every sync: a trace makes its own
                return
            self.memo.put_track(m.reference["plain_sha256"], m.reference["chain"], track)
        if track is None:
            return
        buf = io.BytesIO()
        np.save(buf, track, allow_pickle=False)
        self.bucket.put(name, seal(self.access, name, buf.getvalue()))

    def _agree(self, id_: str, j: LocalJob, m: Manifest, text: str) -> Manifest:
        """Make the job's newest revision online and its key file here say the same, where they may: a
        change made here goes up, one made elsewhere comes down only to a job that came from online,
        or as the reference a key file here lacks. `text`: the key file as `m` was read from it."""
        digest = hashlib.sha256(text.encode()).hexdigest()
        known, latest = self.state["jobs"].get(id_), self.revisions.get(id_, 0)
        if known and known.get("revision") == latest and known.get("digest") == digest:
            return m
        there = self._get_job(id_, latest) if latest else None
        if there is not None and there["key_file"] != text:
            theirs = self._checked(there["key_file"], m.key_hex)
            if j.manifest.read_text(encoding="utf-8") != text:
                raise ValueError("its key file changed meanwhile. It is looked at again at the next sync.")
            if m.reference is None or (
                theirs.reference is not None and not (known and known["digest"] != digest)
            ):
                if theirs.reference is not None and j.manifest.is_relative_to(self.req.folder):
                    _write(j.manifest, there["key_file"])
                    digest, m = hashlib.sha256(there["key_file"].encode()).hexdigest(), theirs
                elif theirs.reference is not None and m.reference is None:
                    # A key file of the person's own is as it was, and now names the reference too.
                    m.reference = theirs.reference
                    m.save(j.manifest)
                    digest = hashlib.sha256(j.manifest.read_text(encoding="utf-8").encode()).hexdigest()
                there = {"key_file": text}  # nothing here is newer: nothing goes up
        if there is None or there["key_file"] != text:
            latest += 1
            name = f"jobs/{id_}/{latest:06d}"
            data = json.dumps(dict(key_file=text, created=j.created), ensure_ascii=False).encode()
            try:
                self.bucket.put(name, seal(self.access, name, data), only_new=True)
            except BucketError as e:
                if e.why is Fault.CHANGED:
                    raise ValueError(
                        "another computer is saving it too. It is looked at again next time."
                    ) from e
                raise
        self.state["jobs"][id_] = dict(revision=latest, digest=digest)
        return m

    # ---------- one job, down ----------

    def _get_job(self, id_: str, revision: int) -> dict:
        name = f"jobs/{id_}/{revision:06d}"
        d = json.loads(unseal(self.access, name, self.bucket.get(name)))
        if not isinstance(d, dict) or not isinstance(d.get("key_file"), str):
            raise VaultError(Why.DAMAGED, name)
        return d

    def _checked(self, key_file: str, key_hex: str | None = None) -> Manifest:
        """The key file a job online holds, once every field is found sound (as any key file's)."""
        tmp = self.req.folder / f"incoming.{os.getpid()}.manifest.json"
        _write(tmp, key_file)
        try:
            m = Manifest.load(tmp)
        finally:
            tmp.unlink(missing_ok=True)
        if key_hex is not None and m.key_hex != key_hex:
            raise VaultError(Why.DAMAGED, "it holds another job")
        return m

    def _pull(self, id_: str) -> LocalJob:
        self._say("Listing the jobs of your other computers")
        latest = self.revisions[id_]
        d = self._get_job(id_, latest)
        m = self._checked(d["key_file"])
        if _id(self.access, "job", m.key_hex) != id_:
            raise VaultError(Why.DAMAGED, "it holds another job")
        path = self.req.folder / id_ / f"{_file_name(m.job)}.manifest.json"
        _write(path, d["key_file"])
        self._get_track(id_, m)
        self._share_checks(id_, path)
        saved = Saved.COMPLETE if m.reference is not None and self._ref_there(m) else Saved.KEY_ONLY
        self.saved[path] = saved
        self.state["jobs"][id_] = dict(
            revision=latest,
            digest=hashlib.sha256(d["key_file"].encode()).hexdigest(),
            manifest=str(path),
            saved=saved.value,
            created=str(d.get("created", "")),
            unlisted=True,  # until a sync finds it among this computer's jobs
        )
        return LocalJob(path, str(d.get("created", "")))

    def _get_track(self, id_: str, m: Manifest) -> None:
        """Kept as a search asks for it: under the original film, and under the reference that stands in
        for it here. Both have the frames of the job's own clock, so one track is true of both."""
        name = f"tracks/{id_}"
        if name not in self.there:
            return
        try:
            data = unseal(self.access, name, self.bucket.get(name))
            track = np.load(io.BytesIO(data), allow_pickle=False)
        except (VaultError, BucketError, ValueError) as e:  # a trace makes its own from the reference
            if isinstance(e, BucketError) and e.why is Fault.OFFLINE:
                raise
            self.problems.append(f"{m.job}: its film's track online can't be read, so a trace takes longer.")
            return
        self.memo.put_track(m.source_sha256, m.chain, track)
        if m.reference is not None:
            self.memo.put_track(m.reference["plain_sha256"], m.reference["chain"], track)

    # ---------- checks ----------

    def _share_checks(self, id_: str, manifest: Path) -> None:
        """Each check is an object of its own, so two computers' checks meet without either's being lost."""
        log = checks_log(manifest)
        try:
            here = [ln for ln in log.read_text(encoding="utf-8").splitlines() if ln.strip()]
        except FileNotFoundError:
            here = []
        prefix = f"checks/{id_}/"
        named = {prefix + _id(self.access, "check", ln): ln for ln in here}
        for name, line in named.items():
            if name not in self.there:
                self.bucket.put(name, seal(self.access, name, line.encode()))
        new = []
        for k in sorted(self.there):
            if k.startswith(prefix) and k not in named:
                try:
                    new.append(unseal(self.access, k, self.bucket.get(k)).decode("utf-8"))
                except (VaultError, BucketError) as e:  # one check's trouble holds back nothing else
                    if isinstance(e, BucketError) and e.why is Fault.OFFLINE:
                        raise
                    self.problems.append(f"A check of {manifest.name}: {fault_words(e)}")
        if new:
            with open(log, "a", encoding="utf-8") as f:
                f.write("".join(f"{ln}\n" for ln in new))


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.urandom(4).hex()}.tmp")
    tmp.write_bytes(text.encode("utf-8"))
    os.replace(tmp, path)


def _file_name(job: str) -> str:
    """A job's name as a file's: no folder, and nothing a file system refuses."""
    return re.sub(r"[^\w -]", "_", job).strip()[:80] or "job"


# ---------- a reference, for one trace ----------


def fetch_reference(
    access: Access,
    manifest: Path,
    tick: Callable[[int], None] = lambda n: None,
    cancel: CancelToken | None = None,
) -> None:
    """Bring a job's reference from online to where it belongs, beside the key file, once proven to be the
    one the key file names."""
    ref = Manifest.load(manifest).reference
    if ref is None:
        raise ValueError("the job has no saved reference")
    to = Path(manifest).parent / ref["file"]
    tmp = to.with_name(f"{to.name}.{os.urandom(4).hex()}.tmp")
    try:
        access.connection.open().download(f"refs/{ref['sha256']}", tmp, ref["size"], tick, cancel)
        if sha256(tmp) != ref["sha256"]:
            raise BucketError(Fault.DAMAGED, "not the reference this job saved")
        os.replace(tmp, to)
    finally:
        tmp.unlink(missing_ok=True)


# ---------- words ----------


def fault_words(e: BucketError | VaultError) -> str:
    """What went wrong and what to do, in one or two sentences."""
    if isinstance(e, BucketError):
        return e.words
    return {
        Why.WRONG_PASSPHRASE: "That passphrase does not open it.",
        Why.WEAK: f"Choose a passphrase of at least {SHORTEST} characters: a few words are easiest to remember.",
        Why.BAD_CODE: "That is not a whole sign-in code. Copy it again from the computer that is signed in.",
        Why.NO_VAULT: "This bucket holds no SELAMARK jobs yet.",
        Why.EXISTS: "This bucket already holds SELAMARK jobs. Sign in to them instead.",
        Why.LATER_VERSION: "These jobs were saved by a later version of SELAMARK. Update SELAMARK first.",
        Why.DAMAGED: "It was changed or damaged online, so it was not used.",
    }[e.why]
