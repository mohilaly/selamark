"""No update request and no traced link is ever sent on to this computer or the local network, and
Get It opens nothing but a release's page.

- A link's redirect is followed only to an address out on the internet, judged also through an IPv4
  address carried inside an IPv6 one (mapped ::ffff:a.b.c.d, 6to4 2002::/16, NAT64 64:ff9b::/96,
  the old compatible ::a.b.c.d). Checked against a model of these forms written here from their
  RFCs (4291, 3056, 6052), with addresses Hypothesis draws, many of them in special ranges.
- The update check is redirected only within GitHub's API over HTTPS; the local stand-in (tests,
  self-test) is reached only by a request that started on it. A download is redirected only to
  GitHub's file hosts, or from the stand-in to the stand-in itself.
- Get It and Release Page open exactly https://github.com/<repo>/releases/latest or
  .../releases/tag/<tag>.

No network: every address is an IP literal, never looked up.
"""

from __future__ import annotations

import ipaddress
import re
import urllib.parse
import urllib.request

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from selamark_app import fetch, update

MASK = 0xFFFFFFFF


def v4_outside(v: ipaddress.IPv4Address) -> bool:
    return v.is_global and not v.is_multicast


def carried(a: ipaddress.IPv6Address) -> list[ipaddress.IPv4Address]:
    """The IPv4 addresses an IPv6 address carries, by the RFCs' layouts."""
    n, out = int(a), []
    if n >> 32 == 0xFFFF:  # ::ffff:0:0/96, mapped (RFC 4291 2.5.5.2)
        out.append(n & MASK)
    if n >> 32 == 0:  # ::/96, compatible (RFC 4291 2.5.5.1)
        out.append(n & MASK)
    if n >> 112 == 0x2002:  # 2002:V4ADDR::/48, 6to4 (RFC 3056 2)
        out.append((n >> 80) & MASK)
    if n >> 32 == 0x0064_FF9B_0000_0000_0000_0000:  # 64:ff9b::/96, NAT64 well-known prefix (RFC 6052 2.1)
        out.append(n & MASK)
    return [ipaddress.IPv4Address(x) for x in out]


def outside(a) -> bool:
    """The model: out on the internet, and so is every IPv4 address it carries."""
    if a.version == 4:
        return v4_outside(a)
    return a.is_global and not a.is_multicast and all(v4_outside(v) for v in carried(a))


FORMS = {
    "mapped": lambda v: ipaddress.IPv6Address((0xFFFF << 32) | int(v)),
    "compatible": lambda v: ipaddress.IPv6Address(int(v)),
    "6to4": lambda v: ipaddress.IPv6Address((0x2002 << 112) | (int(v) << 80)),
    "6to4, host part set": lambda v: ipaddress.IPv6Address((0x2002 << 112) | (int(v) << 80) | 0x1),
    "nat64": lambda v: ipaddress.IPv6Address((0x64FF9B << 96) | int(v)),
}
addresses = (
    st.ip_addresses(v=4)
    | st.ip_addresses(v=6)
    | st.builds(lambda v, f: FORMS[f](v), st.ip_addresses(v=4), st.sampled_from(sorted(FORMS)))
)


def literal(a) -> str:
    return f"[{a}]" if a.version == 6 else str(a)


@settings(max_examples=1500, deadline=None)
@given(addresses)
def test_a_link_is_redirected_only_out_on_the_internet_also_through_ipv4_inside_ipv6(a):
    """Rule: a link's redirect to an address is followed exactly when the address is out on the
    internet and so is every IPv4 address it carries (mapped, compatible, 6to4, NAT64). Harm: a
    link sent on to this computer or the local network reaches a service there (SSRF)."""
    expected = outside(a)
    assert fetch.address_ok(literal(a)) is expected, a
    handler = fetch._Redirects(refuse_local=True)
    req = urllib.request.Request("https://example.com/film.mp4")
    target = f"http://{literal(a)}:8080/film.mp4"
    if expected:
        assert handler.redirect_request(req, None, 302, "Found", {}, target).full_url == target
    else:
        with pytest.raises(fetch.FetchError) as e:
            handler.redirect_request(req, None, 302, "Found", {}, target)
        assert str(e.value) == fetch.LOCAL_WORDS


@settings(max_examples=300, deadline=None)
@given(st.ip_addresses(v=4), st.sampled_from(sorted(FORMS)))
def test_an_ipv4_address_inside_ipv6_leads_no_further_than_itself(v, form):
    """Rule: an IPv6 form of an IPv4 address is never judged further out than that address. Harm: a
    local IPv4 address written as IPv6 slips past the check (B021)."""
    if not fetch.address_ok(str(v)):
        assert not fetch.address_ok(f"[{FORMS[form](v)}]"), (v, form)


# ---------- the update check and the download ----------

API_STARTS = [update.LATEST_URL, "https://api.github.com/repositories/1/releases/latest"]
LOCAL_STARTS = ["http://127.0.0.1:8080/repos/owner/selamark/releases/latest", "http://127.0.0.1:9/old"]
DOWNLOAD_STARTS = [update.DOWNLOADS + "v1.0.0/x.exe", "http://127.0.0.1:8080/dl/v1.0.0/x.exe"]
schemes = st.sampled_from(["https", "http", "HTTPS", "ftp", "file"])
users = st.sampled_from(["", "u@", "u:p@", ":@"])
hosts = st.sampled_from(
    [
        "api.github.com",
        "API.GitHub.com",
        "api.github.com.evil.example",
        "github.com",
        "evil.example",
        "127.0.0.1",
        "127.1",
        "localhost",
        "10.0.0.1",
        "[::1]",
        "[::ffff:127.0.0.1]",
        "release-assets.githubusercontent.com",
        "objects.githubusercontent.com",
        "objects.githubusercontent.com.evil.example",
    ]
)
ports = st.sampled_from([None, 443, 80, 8080, 9, 8443])
paths = st.sampled_from(["/latest", "/repos/x/releases/latest", "/", "/a?b=1#c"])


@st.composite
def redirects(draw, starts):
    """(start, where it is sent, scheme, user, host, port of that place; None for a relative one)."""
    start = draw(st.sampled_from(starts))
    if draw(st.integers(0, 5)) == 0:
        return start, draw(st.sampled_from(["/latest", "latest", "../x"])), None
    scheme, user, host, port, path = (draw(s) for s in (schemes, users, hosts, ports, paths))
    netloc = f"{user}{host}" + (f":{port}" if port is not None else "")
    named = user.strip(":@") != ""  # ":@" names no user and no password: nothing is sent
    return start, f"{scheme}://{netloc}{path}", (scheme.lower(), named, host.lower(), port)


def followed(handler, start: str, target: str) -> bool:
    req = urllib.request.Request(start)
    try:
        new = handler.redirect_request(req, None, 302, "Found", {}, target)
    except update.UpdateError as e:
        assert e.problem is update.Problem.SERVER
        return False
    assert new.full_url == urllib.parse.urljoin(start, target)
    return True


def port_of(url: str) -> int | None:
    return urllib.parse.urlsplit(url).port


@settings(max_examples=600, deadline=None)
@given(redirects(API_STARTS + LOCAL_STARTS))
def test_the_update_check_is_redirected_only_within_githubs_api_or_the_stand_in_it_started_on(case):
    """Rule: the check follows a redirect only to GitHub's API over HTTPS (port 443, no user), or,
    for a check that started on the local stand-in, to the stand-in; never from GitHub to this
    computer. Harm: GitHub's answer (or whoever spoofs it) sends the check to a local service."""
    start, target, place = case
    local_start = start.startswith("http://127.0.0.1:")
    if place is None:  # a relative address stays where the check is
        expected = True
    else:
        scheme, user, host, port = place
        to_api = scheme == "https" and host == "api.github.com" and port in (None, 443) and not user
        to_stand_in = scheme == "http" and host == "127.0.0.1" and port is not None and not user
        expected = to_api or (local_start and to_stand_in)
    assert followed(update._StayOnTheApi(), start, target) is expected, (start, target)


@settings(max_examples=600, deadline=None)
@given(redirects(DOWNLOAD_STARTS))
def test_a_download_is_redirected_only_to_githubs_file_hosts_or_within_the_stand_in(case):
    """Rule: a release file's download follows a redirect only to GitHub's file hosts over HTTPS
    (port 443, no user); from the local stand-in only to the stand-in, same port. Harm: an installer
    fetched from somewhere else, or a download sent to a service on this computer."""
    start, target, place = case
    local_start = start.startswith("http://127.0.0.1:")
    if place is None:  # github.com itself is no file host; the stand-in stays the stand-in
        expected = local_start
    else:
        scheme, user, host, port = place
        if local_start:
            expected = scheme == "http" and host == "127.0.0.1" and port == port_of(start)
        else:
            expected = (
                scheme == "https" and host in update.DOWNLOAD_HOSTS and port in (None, 443) and not user
            )
    assert followed(update._StayOnGitHubFiles(), start, target) is expected, (start, target)


# ---------- Get It, Release Page ----------

PAGES = "https://github.com/mohilaly/selamark/releases"
TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*")
starts = st.sampled_from(
    [
        PAGES,
        PAGES.replace("https", "http"),
        PAGES.replace("github.com", "GITHUB.com"),
        PAGES.replace("github.com", "github.com:443"),
        PAGES.replace("github.com", "u" + "@github.com"),  # a user before the host
        PAGES.replace("mohilaly", "someone"),
        PAGES.replace("github.com", "github.com.evil.example"),
        "https://objects.githubusercontent.com/x/releases",
    ]
)
segments = st.sampled_from(
    ["tag", "latest", "download", "v1.2.3", "v1.2.3-rc.1", "..", ".", "", "x.exe", "%2e%2e", "SHA256SUMS.txt"]
) | st.text(alphabet="az09.-_+/?#@:%\\ ", min_size=1, max_size=6)
ends = st.sampled_from(["", "?download=1", "#top", "?", "#", " "])


@settings(max_examples=1000, deadline=None)
@given(starts, st.lists(segments, min_size=1, max_size=4), ends)
def test_get_it_opens_only_a_releases_page(start, parts, end):
    """Rule: the browser is asked to open exactly https://github.com/<repo>/releases/latest or
    .../releases/tag/<tag> (a tag of letters, digits and . _ + -, starting with a letter or digit):
    no download, no other page, host, user, port, query, fragment or dot segment. Harm: a release's
    answer makes the browser download an unsigned installer (B211)."""
    url = start + "/" + "/".join(parts) + end
    rest = url.removeprefix(PAGES + "/")
    expected = url.startswith(PAGES + "/") and (
        rest == "latest" or (rest.startswith("tag/") and TAG.fullmatch(rest.removeprefix("tag/")) is not None)
    )
    try:
        assert update.checked_page(url) == url
        accepted = True
    except ValueError:
        accepted = False
    assert accepted is expected, url
