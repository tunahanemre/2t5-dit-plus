"""uninstall: a throwaway home, launchd replaced by a recorder, never the live job. Also the plain-words /api/update additions (last result, download size)."""
import json, os, plistlib, re, sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import testenv  # noqa: F401
from dit import installer, selfupdate, updates

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LABEL = "test.dit.uninstall"


def make_install(tmp, with_state=True):
    home = str(tmp / "home")
    p = installer.paths(home, LABEL)
    for d in (p["support"], p["data"], os.path.join(p["data"], "reports"), os.path.dirname(p["plist"]), p["logs"]):
        os.makedirs(d, exist_ok=True)
    for i in range(7):
        open(os.path.join(p["data"], "reports", "r%d.pdf" % i), "w").write("report %d" % i)
    open(os.path.join(p["data"], "dit.db"), "w").write("db")
    plistlib.dump({"Label": LABEL, "ProgramArguments": ["/rt/python3.12", "/rt/server.py"], "EnvironmentVariables": {"DIT_X": "1"}}, open(p["plist"], "wb"))
    if with_state:
        json.dump({"app_path": "/Applications/2T5 DIT+.app", "port": 2560}, open(p["state"], "w"))
    return home, p


def count(path):
    return sum(len(f) for _r, _d, f in os.walk(path))


class Ctl:
    def __init__(self): self.calls = []
    def __call__(self, args): self.calls.append(args); return 0, ""


def test_keep_moves_the_plist_aside_and_leaves_every_data_file(tmp_path):
    home, p = make_install(tmp_path)
    before = count(p["data"])
    ctl = Ctl()
    res = installer.uninstall(home=home, label=LABEL, runner=ctl, data="keep")
    assert res["stopped"] and ctl.calls[0][0] == "bootout" and ctl.calls[0][1].endswith("/" + LABEL)        # its OWN label only
    assert not os.path.exists(p["plist"]) and os.path.isfile(res["plist_moved_to"]) and "/removed/" in res["plist_moved_to"]
    assert count(p["data"]) == before + 1 and "data_moved_to" not in res                                      # +1 = the moved plist now sits in <data>/removed (support is the data folder)
    assert os.path.isfile(os.path.join(p["data"], "dit.db")) and len(os.listdir(os.path.join(p["data"], "reports"))) == 7


def test_bin_moves_the_data_folder_to_the_bin_after_the_audit_line_and_deletes_nothing(tmp_path):
    home, p = make_install(tmp_path)
    total = count(p["data"])
    order = []
    trash = str(tmp_path / "Bin")
    res = installer.uninstall(home=home, label=LABEL, runner=Ctl(), data="bin", before_data=lambda d: order.append(("audit", os.path.isdir(d))), trash_dir=trash)
    assert order == [("audit", True)]                                                                         # the audit line ran while the data folder was still there
    assert not os.path.exists(p["data"]) and os.path.isdir(res["data_moved_to"]) and res["data_moved_to"].startswith(trash)
    assert count(res["data_moved_to"]) == total + 1                                                           # every file arrived (plus the moved plist)


def test_bin_refuses_a_folder_that_is_not_the_apps_own_and_never_touches_the_secrets_folder(tmp_path):
    home, p = make_install(tmp_path)
    secrets = os.path.join(home, ".private-config"); os.makedirs(secrets); open(os.path.join(secrets, "k.env"), "w").write("x")
    os.environ["DIT_INSTALL_HOME"] = home
    try:
        installer.uninstall(home=home, label=LABEL, runner=Ctl(), data="bin", trash_dir=str(tmp_path / "Bin"))
    finally:
        os.environ.pop("DIT_INSTALL_HOME", None)
    assert os.path.isfile(os.path.join(secrets, "k.env"))
    outside = tmp_path / "elsewhere"; outside.mkdir()
    real_paths = installer.paths
    installer.paths = lambda h=None, l=installer.DEFAULT_LABEL: {**real_paths(h, l), "data": str(outside)}
    try:
        with pytest.raises(installer.InstallError):
            installer.trash_data(home, LABEL, str(tmp_path / "Bin2"))
    finally:
        installer.paths = real_paths
    assert outside.is_dir()


def test_refused_while_a_job_runs_and_on_a_copy_not_installed_from_the_app(tmp_path):
    home, p = make_install(tmp_path)
    with pytest.raises(installer.InstallError, match="offload"):
        installer.uninstall_preflight(home=home, label=LABEL, busy=lambda: True)
    home2, _p2 = make_install(tmp_path / "src", with_state=False)
    with pytest.raises(installer.InstallError, match="not installed from the app download"):
        installer.uninstall_preflight(home=home2, label=LABEL)
    assert installer.uninstall_preflight(home=home, label=LABEL) ["data"] == p["data"]


def test_the_plan_says_what_goes_and_what_stays_in_words(tmp_path):
    home, p = make_install(tmp_path)
    plan = installer.uninstall_plan(home, LABEL)
    text = " ".join(plan["removes"] + plan["stays"] + [plan["also_option"]])
    assert LABEL in text and p["data"] in text and "Bin" in text and "report" in text.lower() and "footage" in text


def test_the_work_runs_in_a_separate_one_shot_job_and_never_boots_out_the_live_service(tmp_path):
    home, p = make_install(tmp_path)
    ctl = Ctl()
    out = installer.start_uninstaller(home=home, label=LABEL, data="bin", launchctl=ctl)
    job = plistlib.load(open(os.path.join(p["logs"], LABEL + ".uninstaller.plist"), "rb"))
    assert out["job"] == LABEL + ".uninstaller" and job["KeepAlive"] is False and "--data" in job["ProgramArguments"] and "bin" in job["ProgramArguments"]
    assert [c[0] for c in ctl.calls] == ["bootout", "bootstrap"] and all(LABEL + ".uninstaller" in c[-1] or c[-1].endswith(".plist") for c in ctl.calls)   # only its own job label
    assert os.path.exists(p["plist"])                                                                          # the service itself is untouched until the job runs


def test_the_cli_needs_the_yes_flag_and_writes_the_result(tmp_path, capsys):
    home, p = make_install(tmp_path)
    assert installer.main(["uninstall", "--home", home, "--label", LABEL, "--no-load"]) == 2
    assert os.path.exists(p["plist"])
    assert installer.main(["uninstall", "--yes", "--oneshot", "--no-load", "--home", home, "--label", LABEL]) == 0
    r = json.load(open(os.path.join(p["logs"], "uninstall-result.json")))
    assert r["ok"] and not os.path.exists(p["plist"])


def test_the_installer_never_deletes_anything():
    src = open(os.path.join(ROOT, "dit", "installer.py")).read()
    code = "\n".join(l for l in src.splitlines() if not l.strip().startswith("#"))
    for bad in ("rmtree", "os.remove", "os.unlink", "rm -rf", ".unlink(", "pkill", "killall"):
        assert bad not in code.split('"""', 2)[2] or bad not in re.sub(r'""".*?"""', "", code, flags=re.S), bad
    assert "rmtree" not in code and "os.remove" not in code and "rm -rf" not in code and "pkill" not in code


def test_the_routes_are_owner_only_and_the_bin_option_has_its_own_confirmation():
    srv = open(os.path.join(ROOT, "server.py")).read()
    owner = srv.split("OWNER_POST = {", 1)[1].split("}", 1)[0]
    assert '"/api/uninstall"' in owner and '"/api/uninstall/plan"' in owner
    body = srv.split('@route("POST", "/api/uninstall")', 1)[1].split("def _update_alert", 1)[0]
    assert 'confirm_data' in body and body.index("audit.log") < body.index("start_uninstaller")


# ---- /api/update: the last result in words and the download size ----------------------------------------------------------------------------------
def test_last_result_in_plain_words(tmp_path):
    home, p = make_install(tmp_path)
    assert selfupdate.last_result(home, LABEL) is None
    os.makedirs(os.path.join(p["support"], "updates"))
    json.dump({"ok": False, "reason": "health_failed", "rollback": True, "at": "2026-11-18T13:00:00", "from": "0.2.0", "to": "0.3.0"}, open(os.path.join(p["support"], "updates", "last-result.json"), "w"))
    r = selfupdate.last_result(home, LABEL)
    assert not r["ok"] and "old version was put back" in r["text"] and "running again" in r["text"]
    json.dump({"ok": True, "from": "0.2.0", "to": "0.3.0"}, open(os.path.join(p["support"], "updates", "last-result.json"), "w"))
    assert selfupdate.last_result(home, LABEL)["text"] == "Updated from 0.2.0 to 0.3.0."


def test_the_feed_size_is_stored_and_reported():
    class S(dict):
        def set(self, k, v): self[k] = v
    r = {"tag_name": "v0.3.0", "html_url": "https://github.com/%s/releases/tag/v0.3.0" % updates.REPO, "assets": [
        {"name": updates.DMG % "0.3.0", "size": 123456789, "browser_download_url": "https://github.com/%s/releases/download/v0.3.0/%s" % (updates.REPO, updates.DMG % "0.3.0")},
        {"name": updates.SUMS, "size": 90, "browser_download_url": "https://github.com/%s/releases/download/v0.3.0/%s" % (updates.REPO, updates.SUMS)}]}
    s = S()
    out = updates.check(s, "0.2.0", fetch=lambda u, e: (200, "e", [r]), now=lambda: 1e9)
    assert out["size"] == 123456789 and out["available"]
