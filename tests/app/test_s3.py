"""The S3 requests the online vault makes (selamark_app/s3.py), against a bucket on this computer."""

import threading
from datetime import UTC, datetime

import pytest
from fake_bucket import FakeBucket

from sela_mark.progress import Cancelled
from selamark_app import s3


@pytest.fixture
def fake():
    b = FakeBucket(page=2)
    yield b
    b.close()


@pytest.fixture
def bucket(fake, monkeypatch):
    monkeypatch.setattr(s3, "PAUSES_S", (0, 0, 0))
    return s3.Bucket(fake.endpoint, fake.NAME, fake.KEY_ID, fake.SECRET)


def test_a_request_is_signed_as_amazons_own_worked_example():
    """docs.aws.amazon.com, "Signature calculations for the Authorization header", GET Object."""
    got = s3.signature(
        "GET",
        "/test.txt",
        "",
        {
            "host": "examplebucket.s3.amazonaws.com",
            "range": "bytes=0-9",
            "x-amz-content-sha256": s3.EMPTY,
            "x-amz-date": "20130524T000000Z",
        },
        s3.EMPTY,
        "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        "us-east-1",
        datetime(2013, 5, 24, tzinfo=UTC),
    )
    assert got == "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"


def test_what_is_put_is_got_listed_over_every_page_and_deleted(bucket, fake):
    for i in range(5):
        bucket.put(f"jobs/{i}", bytes([i]) * (i + 1))
    bucket.put("other", b"x")
    assert bucket.get("jobs/3") == b"\x03" * 4
    assert [(o.key, o.size) for o in bucket.list("jobs/")] == [(f"jobs/{i}", i + 1) for i in range(5)]
    bucket.delete("jobs/3")
    assert bucket.head("jobs/3") is None and bucket.head("jobs/4").size == 5
    with pytest.raises(s3.BucketError) as e:
        bucket.get("jobs/3")
    assert e.value.why is s3.Why.NOT_FOUND


def test_a_put_that_may_only_make_or_only_replace_never_writes_over_another(bucket):
    first = bucket.put("vault.json", b"mine", only_new=True)
    with pytest.raises(s3.BucketError) as e:
        bucket.put("vault.json", b"theirs", only_new=True)
    assert e.value.why is s3.Why.CHANGED and bucket.get("vault.json") == b"mine"
    bucket.put("vault.json", b"second", replacing=first)
    with pytest.raises(s3.BucketError):
        bucket.put("vault.json", b"late", replacing=first)
    assert bucket.get("vault.json") == b"second"


def test_a_large_file_goes_up_in_parts_and_comes_down_whole(bucket, fake, tmp_path, monkeypatch):
    monkeypatch.setattr(s3, "PART", 1000)
    src, back, heard = tmp_path / "a", tmp_path / "b", []
    src.write_bytes(bytes(range(256)) * 13)
    bucket.upload("refs/a", src, tick=heard.append)
    assert fake.objects["refs/a"] == src.read_bytes() and sum(heard) == src.stat().st_size
    assert len(heard) == 4 and not fake.uploads
    bucket.download("refs/a", back, src.stat().st_size)
    assert back.read_bytes() == src.read_bytes()


def test_a_part_that_fails_is_sent_again(bucket, fake, tmp_path, monkeypatch):
    monkeypatch.setattr(s3, "PART", 1000)
    src, left = tmp_path / "a", [503, 500]
    src.write_bytes(b"z" * 2500)
    fake.fail = lambda m, k, q: left.pop() if q.get("partNumber") == "2" and left else None
    bucket.upload("refs/a", src)
    assert fake.objects["refs/a"] == src.read_bytes() and not left


def test_an_upload_that_is_stopped_or_refused_leaves_nothing(bucket, fake, tmp_path, monkeypatch):
    monkeypatch.setattr(s3, "PART", 1000)
    src, stop = tmp_path / "a", threading.Event()
    src.write_bytes(b"z" * 2500)
    with pytest.raises(Cancelled):
        bucket.upload("refs/a", src, tick=lambda n: stop.set(), cancel=stop)
    assert not fake.objects and not fake.uploads
    fake.fail = lambda m, k, q: 403 if "partNumber" in q else None
    with pytest.raises(s3.BucketError) as e:
        bucket.upload("refs/a", src)
    assert e.value.why is s3.Why.DENIED and not fake.objects and not fake.uploads


def test_a_download_cut_short_goes_on_from_where_it_stopped(bucket, fake, tmp_path, monkeypatch):
    fake.objects["refs/a"] = bytes(range(256)) * 40
    real, cut = fake._get, [True]

    def half(h, key, q, body):
        if not cut:
            return real(h, key, q, body)
        cut.clear()
        h.send_response(200)
        h.send_header("Content-Length", "10240")
        h.send_header("ETag", fake.etag(fake.objects[key]))
        h.end_headers()
        h.wfile.write(fake.objects[key][:5000])
        h.close_connection = True

    monkeypatch.setattr(fake, "_get", half)
    bucket.download("refs/a", tmp_path / "b", 10240)
    assert (tmp_path / "b").read_bytes() == fake.objects["refs/a"]
    with pytest.raises(s3.BucketError) as e:
        bucket.download("refs/a", tmp_path / "c", 999)
    assert e.value.why is s3.Why.DAMAGED and not (tmp_path / "c").exists()


def test_what_went_wrong_is_told_apart(bucket, fake):
    fake.fail = lambda m, k, q: 403
    with pytest.raises(s3.BucketError) as e:
        bucket.list("")
    assert e.value.why is s3.Why.DENIED
    fake.fail = lambda m, k, q: 503
    with pytest.raises(s3.BucketError) as e:
        bucket.get("a")
    assert e.value.why is s3.Why.SERVER and len(fake.log) == 1 + 4, "a server's fault is tried again"
    gone = s3.Bucket("http://127.0.0.1:9", "vault", "k", "s")
    with pytest.raises(s3.BucketError) as e:
        gone.get("a")
    assert e.value.why is s3.Why.OFFLINE


def test_the_secret_never_leaves_and_only_https_is_used(bucket, fake):
    assert fake.SECRET not in repr(bucket)
    for bad in ("http://example.com", "ftp://example.com", "https://", "https://u:p@example.com"):
        with pytest.raises(ValueError):
            s3.Bucket(bad, "vault", "k", "s")
    for bad in ("", "a/b", "../x", "A B"):
        with pytest.raises(ValueError):
            s3.Bucket("https://example.com", bad, "k", "s")


def test_https_uses_the_trusted_roots_the_packaged_mac_app_needs(monkeypatch):
    import ssl

    from selamark_app import update

    asked = []
    monkeypatch.setattr(s3, "PAUSES_S", ())
    monkeypatch.setattr(update, "tls", lambda: asked.append(1) or ssl.create_default_context())
    with pytest.raises(s3.BucketError):
        s3.Bucket("https://127.0.0.1:9", "vault", "id", "secret").get("x")
    assert asked
