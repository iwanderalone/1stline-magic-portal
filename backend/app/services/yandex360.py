"""Yandex 360 service application — act as any employee without their password.

The organisation's service application exchanges an employee's uid for a
one-hour OAuth token (RFC 8693 token exchange). With it the backup tool reads
the personal Disk (cloud_api:disk.read) and the mailbox over IMAP XOAUTH2
(mail:imap_ro). The uid comes from the 360 directory (directory:read_users).
Ported from the standalone yd2nc backup script, which uses the same app.

Two organisations: Viory (YANDEX_ORG_ID) and, optionally, Ruptly
(YANDEX_RUPTLY_ORG_ID + its own directory token). Which one an address
belongs to is decided by its domain (YANDEX_RUPTLY_DOMAINS); the service
application is Viory's unless Ruptly's own is set (YANDEX_RUPTLY_CLIENT_ID).

Everything here is synchronous: it runs inside the backup worker thread.
"""
from __future__ import annotations

import threading
import time

import httpx

from app.core.config import get_settings

OAUTH_URL = "https://oauth.yandex.ru/token"
API_360 = "https://api360.yandex.net"
DISK_API = "https://cloud-api.yandex.net/v1/disk"

_USERS_TTL = 600  # the directory changes rarely; one listing serves a whole batch
_users_cache: dict[str, dict] = {}   # org key → {"at", "org", "by_email"}
_users_lock = threading.Lock()

VIORY, RUPTLY = "viory", "ruptly"


class Yandex360Error(RuntimeError):
    pass


def _cfg(key: str) -> str:
    from app.core.dynamic_settings import eff
    return (eff(key, getattr(get_settings(), key)) or "").strip()


def _org_creds(org: str) -> tuple[str, str]:
    """(organisation id, directory token) for an org key."""
    if org == RUPTLY:
        return _cfg("YANDEX_RUPTLY_ORG_ID"), _cfg("YANDEX_RUPTLY_DIRECTORY_TOKEN")
    return _cfg("YANDEX_ORG_ID"), _cfg("YANDEX_DIRECTORY_TOKEN")


def _client(org: str) -> tuple[str, str]:
    """(client id, secret) of the service application for an org key —
    Ruptly's own when set, otherwise Viory's (one app enabled in both)."""
    if org == RUPTLY and _cfg("YANDEX_RUPTLY_CLIENT_ID"):
        return _cfg("YANDEX_RUPTLY_CLIENT_ID"), _cfg("YANDEX_RUPTLY_CLIENT_SECRET")
    return _cfg("YANDEX_CLIENT_ID"), _cfg("YANDEX_CLIENT_SECRET")


def enabled() -> bool:
    return all(_cfg(k) for k in ("YANDEX_ORG_ID", "YANDEX_DIRECTORY_TOKEN",
                                  "YANDEX_CLIENT_ID", "YANDEX_CLIENT_SECRET"))


def org_enabled(org: str) -> bool:
    return enabled() and all(_org_creds(org))


def _domains(key: str) -> list[str]:
    return list(dict.fromkeys(d.strip().lower().lstrip("@") for d in _cfg(key).split(",") if d.strip()))


def ruptly_domains() -> set[str]:
    return set(_domains("YANDEX_RUPTLY_DOMAINS"))


def hint_domains() -> list[dict]:
    """Domains the backup form offers to complete a typed name with — Viory's,
    then Ruptly's once that org is set up — each with its org."""
    out = [{"domain": d, "org": VIORY} for d in _domains("YANDEX_DOMAINS")]
    if org_enabled(RUPTLY):
        seen = {h["domain"] for h in out}
        out += [{"domain": d, "org": RUPTLY} for d in _domains("YANDEX_RUPTLY_DOMAINS") if d not in seen]
    return out


def org_for(email: str) -> str:
    """Which organisation an address belongs to, by its domain."""
    domain = email.rsplit("@", 1)[1].lower() if "@" in email else ""
    return RUPTLY if domain and domain in ruptly_domains() else VIORY


def s3_subdir(email: str) -> str:
    """Ruptly archives go into their own folder under the usual prefixes."""
    return "Ruptly" if org_for(email) == RUPTLY else ""


def _load_users(org_key: str) -> dict[str, dict]:
    org, token = _org_creds(org_key)
    if not (org and token):
        raise Yandex360Error(f"Yandex 360 organisation '{org_key}' is not configured "
                             f"(Admin → Settings → Mailbox Backup)")
    headers = {"Authorization": f"OAuth {token}"}
    by_email: dict[str, dict] = {}
    page = 1
    with httpx.Client(timeout=30) as client:
        while True:
            r = client.get(f"{API_360}/directory/v1/org/{org}/users",
                           params={"page": page, "perPage": 1000}, headers=headers)
            if r.status_code != 200:
                raise Yandex360Error(f"Yandex 360 directory ({org_key}): HTTP {r.status_code} {r.text[:200]} "
                                     f"(check the organisation ID and the directory token's directory:read_users)")
            data = r.json()
            for u in data.get("users", []):
                u["_org"] = org_key
                if u.get("nickname"):
                    by_email.setdefault(u["nickname"].lower(), u)   # bare login
                for addr in [u.get("email"), *(u.get("aliases") or [])]:
                    if not addr:
                        continue
                    addr = addr.lower()
                    if "@" not in addr and u.get("email"):   # aliases are bare logins
                        addr = f"{addr}@{u['email'].split('@', 1)[1].lower()}"
                    by_email.setdefault(addr, u)
            if page >= data.get("pages", 1):
                return by_email
            page += 1


def find_user(email: str, allow_blocked: bool = False) -> dict:
    """The directory entry for an address (primary or alias); its
    `_org` says which organisation it is in. A bare login is refused — the
    domain decides the org. A blocked account is refused unless `allow_blocked` — the
    backup unblocks it itself (see set_enabled)."""
    def _lookup(org_key: str, force: bool) -> dict | None:
        with _users_lock:
            org = _org_creds(org_key)[0]
            c = _users_cache.get(org_key)
            if force or not c or time.time() - c["at"] > _USERS_TTL or c["org"] != org:
                c = _users_cache[org_key] = {"by_email": _load_users(org_key), "at": time.time(), "org": org}
            return c["by_email"].get(email.lower())

    def _find(org_key: str) -> dict | None:
        user = _lookup(org_key, force=False)
        # The usual flow is "unblock the leaver, back up" — a cached listing would
        # still say blocked (or not hired yet), so check the directory again first.
        if not user or user.get("isEnabled") is False:
            user = _lookup(org_key, force=True)
        return user

    # Only full addresses: the same login can exist in Viory and Ruptly, and
    # a guess could back up (and block) the wrong person.
    if "@" not in email:
        raise Yandex360Error(f"'{email}': enter the full address with the domain "
                             f"(e.g. {email}@viory.video or {email}@ruptly.video)")
    user = _find(org_for(email))
    if not user:
        raise Yandex360Error(f"{email} is not an employee of the Yandex 360 organisation")
    if user.get("isEnabled") is False and not allow_blocked:
        raise Yandex360Error(f"{email} is blocked in Yandex 360 — unblock it for the backup, block it again after")
    return user


def set_enabled(uid: int | str, enabled: bool, org_key: str = VIORY) -> None:
    """Block (False) or unblock (True) an employee of `org_key`. Needs that
    org's directory token to carry directory:write_users. Blocking keeps the
    mail and Disk; it only stops the employee from signing in."""
    org, token = _org_creds(org_key)
    r = httpx.patch(f"{API_360}/directory/v1/org/{org}/users/{uid}", timeout=30,
                    headers={"Authorization": f"OAuth {token}"},
                    json={"isEnabled": enabled})
    if r.status_code != 200:
        hint = " (does the directory token have directory:write_users?)" if r.status_code in (401, 403) else ""
        raise Yandex360Error(f"Yandex 360: could not {'unblock' if enabled else 'block'} user {uid}: "
                             f"HTTP {r.status_code} {r.text[:200]}{hint}")
    # The cached listing would otherwise still say the old state for up to _USERS_TTL.
    with _users_lock:
        for u in (_users_cache.get(org_key) or {}).get("by_email", {}).values():
            if str(u.get("id")) == str(uid):
                u["isEnabled"] = enabled


class EmployeeToken:
    """A one-hour token for one employee, renewed 5 minutes before it expires."""

    def __init__(self, email: str):
        self.email = email
        user = find_user(email)
        self.uid = str(user["id"])
        self.org = user.get("_org", org_for(email))
        self._lock = threading.Lock()
        self._token, self._expires = None, 0.0

    def get(self, force: bool = False) -> str:
        with self._lock:
            if force or not self._token or time.time() > self._expires - 300:
                r = httpx.post(OAUTH_URL, timeout=30, data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                    "client_id": _client(self.org)[0],
                    "client_secret": _client(self.org)[1],
                    "subject_token": self.uid,
                    "subject_token_type": "urn:yandex:params:oauth:token-type:uid",
                })
                if r.status_code != 200:
                    raise Yandex360Error(f"employee token for {self.email}: HTTP {r.status_code} {r.text[:200]} "
                                         f"(is the service application registered with this scope?)")
                data = r.json()
                self._token = data["access_token"]
                self._expires = time.time() + int(data.get("expires_in", 3600))
            return self._token

    def xoauth2(self) -> bytes:
        return f"user={self.email}\x01auth=Bearer {self.get()}\x01\x01".encode()
