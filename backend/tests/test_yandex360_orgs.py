"""Two Yandex 360 organisations: an address goes to the org its domain says,
a bare login is taken only when it is unambiguous and in Viory."""
import pytest

from app.services import yandex360 as y


CFG = {
    "YANDEX_ORG_ID": "1", "YANDEX_DIRECTORY_TOKEN": "tv",
    "YANDEX_CLIENT_ID": "c", "YANDEX_CLIENT_SECRET": "s",
    "YANDEX_RUPTLY_ORG_ID": "8269342", "YANDEX_RUPTLY_DIRECTORY_TOKEN": "tr",
    "YANDEX_RUPTLY_DOMAINS": "ruptly.video, @ruptly.tv",
}

DIRS = {
    "viory": {"anna@viory.video": {"id": 1, "email": "anna@viory.video", "isEnabled": True},
              "anna": {"id": 1, "email": "anna@viory.video", "isEnabled": True}},
    "ruptly": {"bob@ruptly.video": {"id": 2, "email": "bob@ruptly.video", "isEnabled": True},
               "bob": {"id": 2, "email": "bob@ruptly.video", "isEnabled": True}},
}


@pytest.fixture
def orgs(monkeypatch):
    cfg = dict(CFG)
    calls = []
    monkeypatch.setattr(y, "_cfg", lambda k: cfg.get(k, ""))

    def load(org_key):
        calls.append(org_key)
        if not all(y._org_creds(org_key)):
            raise y.Yandex360Error("not configured")
        return {k: {**v, "_org": org_key} for k, v in DIRS[org_key].items()}

    monkeypatch.setattr(y, "_load_users", load)
    y._users_cache.clear()
    yield cfg, calls
    y._users_cache.clear()


def test_org_by_domain(orgs):
    assert y.org_for("x@ruptly.video") == y.RUPTLY
    assert y.org_for("X@RUPTLY.TV") == y.RUPTLY
    assert y.org_for("x@viory.video") == y.VIORY
    assert y.org_for("x") == y.VIORY
    assert y.s3_subdir("x@ruptly.video") == "Ruptly"
    assert y.s3_subdir("x@viory.video") == ""


def test_address_only_asks_its_own_org(orgs):
    _, calls = orgs
    assert y.find_user("bob@ruptly.video")["_org"] == y.RUPTLY
    assert calls == ["ruptly"]


def test_bare_login_means_viory_only(orgs):
    assert y.find_user("anna")["_org"] == y.VIORY
    with pytest.raises(y.Yandex360Error, match="Ruptly employee.*bob@ruptly.video"):
        y.find_user("bob")


def test_bare_login_in_both_orgs_is_refused(orgs, monkeypatch):
    monkeypatch.setitem(DIRS["ruptly"], "anna", {"id": 3, "email": "anna@ruptly.video", "isEnabled": True})
    with pytest.raises(y.Yandex360Error, match="both Viory and Ruptly"):
        y.find_user("anna")
    assert y.find_user("anna@viory.video")["id"] == 1


def test_ruptly_not_configured(orgs):
    cfg, _ = orgs
    cfg["YANDEX_RUPTLY_DIRECTORY_TOKEN"] = ""
    assert not y.org_enabled(y.RUPTLY)
    with pytest.raises(y.Yandex360Error):
        y.find_user("bob@ruptly.video")
    with pytest.raises(y.Yandex360Error, match="not an employee"):
        y.find_user("bob")          # Ruptly isn't searched when it isn't set up
    assert y.find_user("anna")["_org"] == y.VIORY
