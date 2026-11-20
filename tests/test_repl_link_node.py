"""/api/repl/link for the dual-active role `node`: the real link text, never "No role set on this machine: read-only" (2026-11-20, found when the mini answered that text for a healthy group)."""
from dit import dual, repl, role


def _node_role(monkeypatch):
    monkeypatch.setattr(role, "get", lambda: {"role": "node", "epoch": 1, "node": "n1", "peer": None})
    monkeypatch.setattr(role, "node_id", lambda: "n1")


def test_a_node_gets_the_real_link_text(monkeypatch):
    _node_role(monkeypatch)
    monkeypatch.setattr(dual, "link_info", lambda hub=None: {"mode": "node", "role": "node", "slot": 1, "state": "not_syncing", "tone": "bad",
                                                             "text": "Not syncing: the other Mac is not reachable since 20:42. Working on its own; syncs by itself when it is back"})
    r = repl.link_info(None)
    assert r["role"] == "node" and r["slot"] == 1 and r["state"] == "not_syncing"
    assert r["text"].startswith("Not syncing") and "No role set" not in r["text"] and "read-only" not in r["text"]


def test_a_node_whose_link_cannot_be_read_still_never_says_read_only(monkeypatch):
    _node_role(monkeypatch)

    def boom(hub=None):
        raise RuntimeError("link not ready")
    monkeypatch.setattr(dual, "link_info", boom)
    r = repl.link_info(None)
    assert r["role"] == "node" and "No role set" not in r["text"] and "read-only" not in r["text"] and "offload" in r["text"]


def test_the_other_roles_keep_their_text(monkeypatch):
    monkeypatch.setattr(role, "get", lambda: {"role": "unconfigured", "epoch": 1})
    monkeypatch.setattr(role, "node_id", lambda: "n1")
    assert "No role set" in repl.link_info(None)["text"]
