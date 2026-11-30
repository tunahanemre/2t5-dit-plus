"""The update download addresses: exactly this repository's release files of the offered tag, and redirects only to GitHub's two release file hosts."""
import urllib.request
import pytest
from dit import selfupdate, updates
from test_selfupdate import Rig, rel

REPO = updates.REPO
TAG = "v0.3.0"
NAME = updates.DMG % "0.3.0"
GOOD = "https://github.com/%s/releases/download/%s/%s" % (REPO, TAG, NAME)

BAD = [
    "https://github.com/%s/releases/download/%s/../../../../evil/x/releases/download/v9/%s" % (REPO, TAG, NAME),
    "https://github.com/%s/releases/download/%s/%%2e%%2e/%s" % (REPO, TAG, NAME),
    "https://github.com/%s/releases/download/%%2e%%2e/%s" % (REPO, NAME),
    "https://user@example.com/%s/releases/download/%s/%s" % (REPO, TAG, NAME),
    "https://user:user@example.com/%s/releases/download/%s/%s" % (REPO, TAG, NAME),
    "https://github.com:8443/%s/releases/download/%s/%s" % (REPO, TAG, NAME),
    "https://github.com:443/%s/releases/download/%s/%s" % (REPO, TAG, NAME),
    "https://github.com/someone-else/2t5-dit-plus/releases/download/%s/%s" % (TAG, NAME),
    "https://github.com/%s-fork/releases/download/%s/%s" % (REPO, TAG, NAME),
    "https://raw.github.com/%s/releases/download/%s/%s" % (REPO, TAG, NAME),
    "https://raw.githubusercontent.com/%s/releases/download/%s/%s" % (REPO, TAG, NAME),
    "https://gist.github.com/%s/releases/download/%s/%s" % (REPO, TAG, NAME),
    "https://github.com.evil.example/%s/releases/download/%s/%s" % (REPO, TAG, NAME),
    "http://github.com/%s/releases/download/%s/%s" % (REPO, TAG, NAME),
    GOOD + "?x=1", GOOD + "#frag", GOOD + ";p=1",
    "https://github.com/%s/releases/download/v0.2.0/%s" % (REPO, NAME),                       # another tag than the one offered
    "https://github.com/%s/releases/download/%s/other.dmg" % (REPO, TAG),                      # another file name
    "https://github.com/%s/releases/download/%s//%s" % (REPO, TAG, NAME),
    "https://github.com/%s/releases/download/%s/%s/" % (REPO, TAG, NAME),
    "https://github.com\\@evil.example/%s/releases/download/%s/%s" % (REPO, TAG, NAME),
    "https://github.com/%s/releases/download/%s/%s\n" % (REPO, TAG, NAME),
    "", None, 5,
]


def test_the_real_shape_is_accepted():
    assert updates.asset_url_ok(GOOD, TAG, NAME)
    assert updates.asset_url_ok("https://GitHub.com/%s/releases/download/%s/%s" % (REPO, TAG, updates.SUMS), TAG, updates.SUMS)


@pytest.mark.parametrize("url", BAD)
def test_every_other_address_is_refused(url):
    assert not updates.asset_url_ok(url, TAG, NAME)
    r = rel(TAG)
    r["assets"][0]["browser_download_url"] = url
    assert updates.assets_of(r)[0] == ""


def test_assets_of_keeps_the_real_files_and_drops_a_wrong_tag_path():
    r = rel(TAG)
    assert updates.assets_of(r) == (GOOD, "https://github.com/%s/releases/download/%s/%s" % (REPO, TAG, updates.SUMS))
    r["assets"][1]["browser_download_url"] = "https://github.com/%s/releases/download/v9.9.9/%s" % (REPO, updates.SUMS)
    assert updates.assets_of(r)[1] == ""


def test_the_release_page_address_is_pinned_too():
    assert updates.release_page_ok("https://github.com/%s/releases/tag/%s" % (REPO, TAG), TAG)
    for bad in ("https://github.com/other/repo/releases/tag/%s" % TAG, "https://github.com/%s/releases/tag/v9" % REPO, "https://evil.example/%s/releases/tag/%s" % (REPO, TAG),
                "https://github.com/%s/releases/tag/%s?a=b" % (REPO, TAG), "https://github.com.evil/%s/releases/tag/%s" % (REPO, TAG)):
        assert not updates.release_page_ok(bad, TAG)


@pytest.mark.parametrize("url", BAD[:23])
def test_the_install_step_refuses_every_other_address(tmp_path, url):
    r = Rig(tmp_path / "r")
    r.store["update_asset_url"] = url
    with pytest.raises(selfupdate.UpdateError) as e:
        r.apply()
    assert e.value.code == "no_asset" and not r.fetched


def test_redirects_go_only_to_the_two_release_file_hosts_and_at_most_twice():
    h = selfupdate._GithubOnly()
    req = urllib.request.Request(GOOD)
    ok = "https://objects.githubusercontent.com/github-production-release-asset/1/abc?X-Amz=1"
    assert h.redirect_request(req, None, 302, "Found", {}, ok).full_url.startswith("https://objects.githubusercontent.com/")
    assert h.redirect_request(req, None, 302, "Found", {}, "https://release-assets.githubusercontent.com/x").full_url
    with pytest.raises(selfupdate.UpdateError):                                       # a third hop
        h.redirect_request(req, None, 302, "Found", {}, ok)
    for bad in ("https://evil.example/x", "https://raw.githubusercontent.com/x", "https://github.com/x", "http://objects.githubusercontent.com/x", "https://objects.githubusercontent.com.evil.example/x",
                "https://user@example.com/x", "https://objects.githubusercontent.com:8443/x", "https://other.githubusercontent.com/x"):
        with pytest.raises(selfupdate.UpdateError):
            selfupdate._GithubOnly().redirect_request(req, None, 302, "Found", {}, bad)
    assert selfupdate._GithubOnly().hops == 0


def test_the_first_hop_must_be_github_com_itself(tmp_path):
    for bad in ("https://objects.githubusercontent.com/%s/releases/download/v1/x" % REPO, "https://github.com:444/a/b/releases/download/v1/x", "http://github.com/a/b/releases/download/v1/x"):
        with pytest.raises(selfupdate.UpdateError) as e:
            selfupdate._download(bad, str(tmp_path / "f"), 10)
        assert e.value.code == "bad_url"
