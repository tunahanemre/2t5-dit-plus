"""File-system guards: export folders on a camera card, a symlinked .partial, a refused export folder is not created, a name with a line break in the proxy join list."""
import errno, os
import pytest
from dit import config, db, engine, export, guard, standalone, syncexport


def test_export_folder_ok_refuses_a_camera_card_and_shares_the_check_with_sync(tmp_path, monkeypatch):
    vols = tmp_path / "vols"
    (vols / "CARD" / "DCIM").mkdir(parents=True)
    (vols / "CARD" / "out").mkdir()
    (vols / "DISK" / "out").mkdir(parents=True)
    monkeypatch.setattr(config, "VOLUMES", str(vols))
    monkeypatch.setattr(guard, "volume_uuid", lambda p: None)
    monkeypatch.setattr(db, "get_setting", lambda k, d=None: d)
    monkeypatch.setattr(syncexport, "source_roots", lambda pid=None: [])
    assert "camera card" in export.folder_ok(str(vols / "CARD" / "out"))
    assert export.folder_ok(str(vols / "DISK" / "out")) is None
    assert export.on_camera_card(str(vols / "CARD")) and not export.on_camera_card(str(vols / "DISK"))
    for mark in ("PRIVATE", "CONTENTS", "XDROOT", "BPAV", "AVF_INFO", "MP_ROOT"):
        assert mark in export.CARD_ROOT_MARKS
    assert "camera card" in (syncexport.folder_check(None, str(vols / "CARD" / "out")) or "")


class _Stub:
    """Just what Offload._copy_one needs up to the point where the partial is opened."""
    def __init__(self, root):
        self.dests = {"A": {"root": root, "rel_dir": "dest"}}
        self.failed = []
        self.algo = "xxh64"
        self.progress = None

    full = engine.Offload.full
    _copy_one = engine.Offload._copy_one

    def _prove(self, role): pass
    def _fd(self, *a, **k): pass
    def _file_fail(self, role, rel, e): self.failed.append(e)


def test_a_symlink_planted_as_the_partial_is_refused_and_a_regular_leftover_is_truncated(tmp_path, monkeypatch):
    root = tmp_path / "root"
    (root / "dest").mkdir(parents=True)
    monkeypatch.setattr(guard, "safe_mkdirs", lambda r, rel: os.makedirs(os.path.join(r, rel), exist_ok=True))
    victim = tmp_path / "victim.txt"
    victim.write_bytes(b"precious")
    os.symlink(victim, root / "dest" / "a.mov.partial")
    s = _Stub(str(root))
    s._copy_one("a.mov", {}, ["A"], str(tmp_path / "nosuchsource"), False)
    assert victim.read_bytes() == b"precious"
    assert len(s.failed) == 1 and isinstance(s.failed[0], OSError) and s.failed[0].errno in (errno.ELOOP, errno.EMLINK)
    (root / "dest" / "b.mov.partial").write_bytes(b"old leftover bytes")
    s2 = _Stub(str(root))
    with pytest.raises(engine.SourceLost):
        s2._copy_one("b.mov", {}, ["A"], str(tmp_path / "nosuchsource"), False)
    assert s2.failed == [] and (root / "dest" / "b.mov.partial").read_bytes() == b""          # resume semantics unchanged: a regular partial is truncated


def test_a_refused_export_folder_is_not_created(tmp_path, monkeypatch):
    clip_dir = tmp_path / "media"
    clip_dir.mkdir()
    f = clip_dir / "a.mov"
    f.write_bytes(b"x")
    clip = {"files": [str(f)], "fam": "ffmpeg"}
    out_dir = str(clip_dir / "newfolder")                                    # inside the clip's own folder: refused
    job = {"clip_id": 1, "preset": "p", "out_dir": out_dir}
    monkeypatch.setattr(standalone, "JOBS", {7: job})
    monkeypatch.setattr(standalone, "get_clip", lambda cid: clip)
    monkeypatch.setattr(standalone, "ensure_probe", lambda c: c)
    standalone._do_export(7)
    assert job["state"] == "failed" and "own folder" in job["reason"]
    assert not os.path.exists(out_dir)


@pytest.mark.parametrize("first,refused", [("a\nfile '/etc/hosts'.mov", True), ("a.mov", False)])
def test_a_name_with_a_line_break_is_never_written_to_the_join_list(tmp_path, monkeypatch, first, refused):
    from dit import proxy, dailies, decoders, projroot
    root = tmp_path / "drive"
    root.mkdir()
    ran = []

    class Runner:
        def run(self, a, argv, b):
            ran.append(argv)
            return "stop here"                                               # the control case ends at the join step

    members = [first, "b.mov"]
    monkeypatch.setattr(proxy, "take_of", lambda j, r: (members, "tk", {m: {"technical": {}} for m in members}))
    monkeypatch.setattr(proxy, "source_path", lambda j, m: "/v/" + m)
    monkeypatch.setattr(decoders, "family", lambda p, t: "ffmpeg")
    monkeypatch.setattr(decoders, "ffmpeg", lambda: "/usr/bin/ffmpeg")
    monkeypatch.setattr(dailies, "source_facts", lambda j, m: {"tc": "00:00:00:00", "frames": 5, "tech": {}, "rel": m})
    monkeypatch.setattr(dailies, "normalize", lambda p: p)
    monkeypatch.setattr(dailies, "encode_clip", lambda f, preset, tgt, runner, verify=False: {"ok": True, "frames": 5})
    monkeypatch.setattr(proxy, "is_native", lambda t, p: False)
    monkeypatch.setattr(proxy, "target_for", lambda j: ({"role": "A", "rel_dir": "p"}, str(root), "folder"))
    monkeypatch.setattr(projroot, "player_dir", lambda rd: "proxies")
    monkeypatch.setattr(guard, "safe_mkdirs", lambda r, rel: os.makedirs(os.path.join(r, rel), exist_ok=True))
    monkeypatch.setattr(proxy, "set_state", lambda *a, **k: {})
    r = proxy.build_player(1, first, Runner())
    lists = [os.path.join(dp, f) for dp, _d, fs in os.walk(root) for f in fs if f.endswith(".list.txt")]
    assert r["ok"] is False
    if refused:
        assert "line break" in r["reason"] and ran == [] and lists == []
    else:
        assert ran and "line break" not in r["reason"]
