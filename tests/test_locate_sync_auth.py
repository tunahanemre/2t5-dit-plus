"""T24: the object finder's sync route takes the node auth: in a group only SIGNED requests (the shared bearer is refused), without a group the bearer works (the hand-made pair).
Real server processes (three nodes), like tests/test_mesh.py."""
import pytest

from test_mesh import trio, form, secret_of, signed, TOKEN       # noqa: F401
from dit import group


def test_locate_changes_needs_the_node_auth_signed_in_a_group_bearer_without(trio):
    w = trio
    a, b, c = w.n
    st, j = a.get("/api/locate/changes?after=0", token=TOKEN)[:2]
    assert st == 200 and j["items"] == [] and "db_id" in j and "slot" in j           # no group yet: the bearer of the hand-made pair still works
    form(w)
    assert a.get("/api/locate/changes?after=0", token=TOKEN)[0] == 401              # the bearer is retired in a group
    assert a.get("/api/locate/changes?after=0")[0] == 401                            # no auth at all
    sec, ep = secret_of(a)
    k1, k2 = group._derive(sec, 1, 0), group._derive(sec, 2, 0)
    st, j, h = signed(a, "/api/locate/changes?after=0&limit=50", 1, k1, ep)
    assert st == 200 and j["items"] == [] and j["slot"] == 0
    assert signed(a, "/api/locate/changes?after=0&limit=50", 1, k1, ep, hdr=h)[0] == 401          # replay
    assert signed(a, "/api/locate/changes?after=0", 1, "ab" * 32, ep)[0] == 401                  # a key from another group
    assert signed(a, "/api/locate/changes?after=0", 7, k1, ep)[0] == 401                         # not a member
    assert signed(a, "/api/locate/changes?after=0&author=1", 1, k1, ep)[0] == 200                # a member asking for ITS OWN rows held here
    assert signed(a, "/api/locate/changes?after=0&author=2", 1, k1, ep)[0] == 403                # ... but not for another member's
    assert signed(a, "/api/locate/changes?after=0&author=0", 2, k2, ep)[0] == 200                # the serving Mac's own slot is the normal stream
    assert a.post("/api/locate/pause", {})[0] in (200, 503)                                      # a local POST is a window action: the route exists and answers
