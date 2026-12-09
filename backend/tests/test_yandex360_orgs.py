"""Two Yandex 360 organisations: an address goes to the org its domain says,
a bare login (no domain) is refused."""
import pytest

from app.services import yandex360 as y


CFG = {
    "YANDEX_ORG_ID": "1", "YANDEX_DIRECTORY_TOKEN": "tv",
    "YANDEX_CLIENT_ID": "c", "YANDEX_CLIENT_SECRET": "s",
    "YANDEX_RUPTLY_ORG_ID": "8269342", "YANDEX_RUPTLY_DIRECTORY_TOKEN": "tr",
    "YANDEX_RUPTLY_DOMAINS": "ruptly.video, @ruptly.tv",
    "YANDEX_DOMAINS": "viory.video",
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


def test_bare_login_is_refused(orgs):
    _, calls = orgs
    for login in ("anna", "bob", "nobody"):
        with pytest.raises(y.Yandex360Error, match="full address"):
            y.find_user(login)
    assert calls == []      # refused before any directory lookup


def test_ruptly_not_configured(orgs):
    cfg, _ = orgs
    cfg["YANDEX_RUPTLY_DIRECTORY_TOKEN"] = ""
    assert not y.org_enabled(y.RUPTLY)
    with pytest.raises(y.Yandex360Error):
        y.find_user("bob@ruptly.video")
    assert y.find_user("anna@viory.video")["_org"] == y.VIORY


def test_hint_domains(orgs):
    cfg, _ = orgs
    assert [(h["domain"], h["org"]) for h in y.hint_domains()] == [
        ("viory.video", "viory"), ("ruptly.video", "ruptly"), ("ruptly.tv", "ruptly")]
    cfg["YANDEX_RUPTLY_DIRECTORY_TOKEN"] = ""
    assert [h["domain"] for h in y.hint_domains()] == ["viory.video"]   # Ruptly not set up → not offered


def test_ruptly_uses_its_own_service_app_when_set(orgs, monkeypatch):
    cfg, _ = orgs
    assert y._client(y.RUPTLY) == ("c", "s")            # falls back to Viory's
    cfg.update(YANDEX_RUPTLY_CLIENT_ID="rc", YANDEX_RUPTLY_CLIENT_SECRET="rs")
    assert y._client(y.RUPTLY) == ("rc", "rs")
    assert y._client(y.VIORY) == ("c", "s")
    sent = {}

    class R:
        status_code = 200
        def json(self): return {"access_token": "t", "expires_in": 3600}
    monkeypatch.setattr(y.httpx, "post", lambda url, timeout, data: sent.update(data) or R())
    y.EmployeeToken("bob@ruptly.video").get()
    assert sent["client_id"] == "rc" and sent["subject_token"] == "2"
