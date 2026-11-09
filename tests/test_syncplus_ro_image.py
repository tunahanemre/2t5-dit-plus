"""SYNC+ S1 on a KERNEL read-only disk image (hdiutil attach -readonly, through tests/helpers.py Imgs): the whole flow (add, sync, multicam, rename, export) with the source volume mounted
read-only by the kernel, so a write to it cannot succeed whatever the code does (ffmpeg and children included). The image is a sandbox image; nothing real is touched."""
import errno, os, shutil, tempfile, time
import pytest
from helpers import Imgs, SANDBOX
from sp_rig import sp, add, make_set, sweep, tree  # noqa: F401
from dit import syncexport, synclanes, names, avsync, db, syncplus


@pytest.fixture
def ro_image(sp):
    make_set(sp)
    imgs = Imgs(tempfile.mkdtemp(prefix="syncplus-ro-", dir=SANDBOX if os.path.isdir(SANDBOX) else None))
    imgs.make("SPRO", mb=128)
    imgs.prefill("SPRO", lambda mp: shutil.copytree(sp.media, os.path.join(mp, "MEDIA")))
    mp = imgs.attach("SPRO", readonly=True)
    yield mp
    imgs.cleanup()


def test_s1_full_flow_on_a_kernel_read_only_image(sp, ro_image):
    root = os.path.join(ro_image, "MEDIA")
    # the kernel really refuses a write here
    with pytest.raises(OSError) as e:
        open(os.path.join(root, "probe.txt"), "w")
    assert e.value.errno in (errno.EROFS, errno.EACCES)
    before = tree(root)
    d = add(sp, root)
    assert d["state"] == "done" and d["added"] == {"video": 2, "sound": 1}, d
    sweep(sp.session)
    lan = synclanes.lanes(sp.session)
    assert {t["label"] for t in lan["tracks"]["video"]} == {"A cam", "B cam"} and lan["counts"]["synced"] >= 1
    # hand placement, rename, undo, refresh: all of them write the private database only
    b = next(c for c in avsync.load_clips(sp.session) if c["name"] == "B001C001.mov")
    synclanes.track_action(sp.session, {"action": "assign", "clips": [{"job_id": b["job_id"], "rel": b["rel"]}], "track": "video|A cam"}, "sp")
    synclanes.track_action(sp.session, {"action": "rename", "track": "video|A cam", "name": "Wide"}, "sp")
    synclanes.undo(sp.session)
    assert __import__("sp_rig").wait_batch(syncplus.refresh(sp.session))["state"] == "done"
    for target in ("resolve", "premiere", "avid", "edl"):
        r = syncexport.start(sp.session, {"target": target, "folder": sp.out})
        for _ in range(600):
            st = syncexport.status(r["export"])
            if st["state"] != "running":
                break
            time.sleep(0.2)
        assert st["state"] == "done", (target, st)
    assert tree(root) == before                                              # names, sizes, mtimes, inodes, xattrs: identical
    assert not [n for dp, dn, fn in os.walk(root) for n in fn if n.startswith("._") or n == ".DS_Store" or n.endswith((".json", ".xml", ".ale", ".edl"))]
