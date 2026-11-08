"""Repair batch R3: security residuals (page-token cookie, eject behind the token, standalone path forms, Keychain key off argv, fresh nonce per wrapped key)."""
import types
import pytest
from dit import group, slateai, standalone
import server


# ---- 1. a non-ASCII cookie is "no", never an exception ----
def _handler(cookie):
    return types.SimpleNamespace(headers={"Cookie": cookie}, server=types.SimpleNamespace(server_address=("127.0.0.1", 2561)))


def test_page_ok_never_raises_on_a_non_ascii_cookie(monkeypatch):
    monkeypatch.setattr(server, "PAGE_TOKEN", "tok123")
    ok = server.Handler._page_ok
    assert ok(_handler("dit_page_2561=tok123")) is True
    assert ok(_handler("dit_page_2561=toké中")) is False
    assert ok(_handler("a=b; dit_page_2561=ÿþ; dit_page_2561=tok123")) is True      # a bad cookie does not hide a good one
    assert ok(_handler("dit_page_2561=wrong")) is False
    assert ok(_handler("")) is False


# ---- 3. eject needs the page token, like the other privileged page actions ----
def test_eject_is_a_page_token_path():
    assert server._page_path("/api/volume/eject")
    assert server._page_path("/api/settings") and server._page_path("/api/project/3/delete")
    assert not server._page_path("/api/volume/mark-card")


# ---- 2. the service refuses any non-plain standalone address ----
@pytest.mark.parametrize("rest", ["peek/", "/peek", "peek//", "a//b", "playlist/../peek", "./peek", "x/./y", "", "/", "a\\b"])
def test_standalone_dispatch_refuses_variants(rest, monkeypatch):
    monkeypatch.setattr(standalone, "TOKEN", "t")
    h = types.SimpleNamespace(headers={standalone.HEADER: "t"}, client_address=("127.0.0.1", 1))
    for m in ("GET", "POST"):
        out = standalone.dispatch(m, rest, {"path": "/etc/passwd"}, {"paths": ["/etc/passwd"]}, h)
        assert isinstance(out, tuple) and out[0] == 404, (m, rest, out)


# ---- 4. the key never goes on argv ----
def test_key_set_never_puts_the_key_on_argv(monkeypatch):
    monkeypatch.setattr(slateai, "KEYSTORE", None)
    calls, stored = [], {}

    def fake_run(argv, **kw):
        calls.append((list(argv), kw.get("input")))
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")
    monkeypatch.setattr(slateai.subprocess, "run", fake_run)
    monkeypatch.setattr(slateai, "key_get", lambda p: stored.get(p))
    for key in ["sk-plain123456", 'ab"cd\\ef-ghijk', 'q"""\\\\z']:
        stored["claude"] = key                                           # the (mocked) Keychain kept what was sent
        calls.clear()
        assert slateai._key_set("claude", key) is True
        for argv, _ in calls:
            assert key not in " ".join(argv) and "-w" not in argv, argv
        assert calls and calls[0][0] == ["/usr/bin/security", "-i"]
        assert calls[0][1].count("\n") == 1
    s = slateai.keychain_script("claude", 'a"b\\c')
    assert '-w "a\\"b\\\\c"' in s


def test_key_set_fails_plainly_when_the_keychain_did_not_keep_it(monkeypatch):
    monkeypatch.setattr(slateai, "KEYSTORE", None)
    calls = []
    monkeypatch.setattr(slateai.subprocess, "run", lambda argv, **kw: calls.append(list(argv)) or types.SimpleNamespace(returncode=1, stdout="", stderr=""))
    monkeypatch.setattr(slateai, "key_get", lambda p: None)
    with pytest.raises(ValueError):
        slateai._key_set("claude", 'ab"cd')
    assert all(a == ["/usr/bin/security", "-i"] for a in calls)         # no argv fallback was tried


# ---- 5. a fresh nonce per wrapped key ----
def test_wrap_uses_a_fresh_nonce_per_key():
    k1, k2 = "11" * 32, "22" * 32
    b1, b2 = group.wrap(k1, "CODE-1"), group.wrap(k2, "CODE-1")
    assert b1.startswith("v3.") and group.unwrap(b1, "CODE-1") == k1 and group.unwrap(b2, "CODE-1") == k2
    assert group.wrap(k1, "CODE-1") != b1                                # same key twice: different blob
    import base64
    r1, r2 = base64.b64decode(b1[3:]), base64.b64decode(b2[3:])
    x = bytes(a ^ b for a, b in zip(r1[16:], r2[16:]))
    assert x != bytes(a ^ b for a, b in zip(bytes.fromhex(k1), bytes.fromhex(k2)))     # the two-time pad is gone
    with pytest.raises(ValueError):                                       # the wrong code is refused, not turned into a wrong key
        group.unwrap(b1, "OTHER")
    raw = bytearray(base64.b64decode(b1[3:])); raw[16] ^= 1               # one bit flipped in the ciphertext
    with pytest.raises(ValueError):                                       # refused, not stored as a wrong key (sec-6)
        group.unwrap("v3." + base64.b64encode(bytes(raw)).decode(), "CODE-1")


def test_old_v1_blobs_still_open():
    import base64
    k = "ab" * 32
    ks = group._stream(group.wrap_key_of("CODE"), 32)
    v1 = base64.b64encode(bytes(a ^ b for a, b in zip(bytes.fromhex(k), ks))).decode()
    assert group.unwrap(v1, "CODE") == k
