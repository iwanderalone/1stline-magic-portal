"""Mailbox Backup tool — IMAP pull of a Yandex mailbox → .tar.zst → S3.

Ported from the standalone mailbox-decom script (decommission_mailbox.py).
Pipeline: IMAP fetch (Maildir layout) → tar.zst archive → SHA-256 → upload to
S3-compatible storage → HEAD-verify size → optional per-folder .mbox export →
local cleanup. The Yandex 360 service application signs in as the employee
(IMAP XOAUTH2, see yandex360.py) — no password is ever involved.

Jobs have a kind: "mail" (this pipeline) or "disk" (disk_backup_service) —
both share the queue, progress registry, cancel flags and watchdog below.

The blocking pipeline runs in a worker thread (asyncio.to_thread). Live
progress is kept in the in-memory JOBS registry; the DB row is written when
the job starts and when it finishes. Jobs do not survive an app restart —
`fail_stale_jobs()` marks orphans on startup.
"""
from __future__ import annotations

import asyncio
import base64
import datetime as dt
import hashlib
import imaplib
import json
import logging
import mailbox
import os
import re
import shutil
import socket
import tarfile
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from app.core.config import get_settings
from app.core.database import AsyncSessionFactory
from app.models.models import MailboxBackupJob, utcnow

logger = logging.getLogger(__name__)

IMAP_TIMEOUT = 120
# Yandex drops long IMAP sessions — reconnect and resume; give up only after
# this many consecutive drops with no fetched message in between.
MAX_DROPS_WITHOUT_PROGRESS = 5
RECONNECT_BACKOFF_MAX = 60  # seconds; backoff is 10s * attempt, capped here
# One round trip per message made fetching latency-bound (~5 msg/s). Fetch up to
# BATCH_SIZE messages per command, but never more than BATCH_MAX_BYTES at once
# (sizes are known upfront) so a folder of huge attachments can't blow up memory
# or the socket timeout. After any drop the batch collapses to 1 and ramps back up.
BATCH_SIZE = 100
BATCH_MAX_BYTES = 64 * 1024 * 1024
# A failed/cancelled job keeps what it already downloaded here, so the next run of
# the same mailbox only fetches what is missing instead of starting from zero.
RESUME_ROOT = Path(tempfile.gettempdir()) / "mbbackup-resume"
RESUME_TTL_SEC = 24 * 3600
# Some hangs (e.g. a DNS lookup that never returns) happen below imaplib's own
# socket timeout and never raise at all. If the job reports zero progress for
# this long, give up waiting on it rather than let it — and the serialized
# job queue behind it — block forever.
STALL_TIMEOUT_SEC = 360
_FS_INVALID = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def enabled() -> bool:
    from app.core.dynamic_settings import eff
    s = get_settings()
    return bool(s.S3_BUCKET
                and eff("S3_ACCESS_KEY_ID", s.S3_ACCESS_KEY_ID)
                and eff("S3_SECRET_ACCESS_KEY", s.S3_SECRET_ACCESS_KEY))


# ─── live progress registry ──────────────────────────────────────────

@dataclass
class JobProgress:
    phase: str = "queued"
    folders_total: int = 0
    folders_done: int = 0
    messages_total: int = 0
    messages_done: int = 0
    current_folder: str = ""
    # Generic byte counters, reused across whichever phase currently has a
    # known total (archiving/hashing/uploading) — reset at each transition.
    bytes_total: int = 0
    bytes_done: int = 0
    updated_at: float = field(default_factory=time.time)

    def touch(self):
        self.updated_at = time.time()


JOBS: dict[int, JobProgress] = {}       # job_id → live progress (this process only)
_CANCELS: dict[int, threading.Event] = {}  # job_id → cancel flag (set from the API, read in the worker thread)
_RUNNING: set[str] = set()              # "<kind>:<email>" — concurrency guard
_GLOBAL_LOCK: asyncio.Lock = asyncio.Lock()  # one pipeline at a time — batch jobs run sequentially


class BackupCancelled(Exception):
    """Raised inside the pipeline when the job's cancel flag is set."""


def is_busy(email: str, kind: str) -> bool:
    return f"{kind}:{email.lower()}" in _RUNNING


def request_cancel(job_id: int) -> bool:
    """Flag a live job for cancellation. Returns False if the job is not
    tracked by this process (e.g. orphaned by a restart)."""
    if job_id not in JOBS:
        return False
    _CANCELS.setdefault(job_id, threading.Event()).set()
    return True


# ─── Yandex 360 account: unblocked for the backup, blocked after ─────

@dataclass
class AccountPlan:
    uid: str
    action: str                 # "block" | "restore" (see MailboxBackupJob.account_action)
    jobs: set[int] = field(default_factory=set)
    ok: bool = True             # every finished job so far succeeded


_ACCOUNTS: dict[str, AccountPlan] = {}   # email → plan; settled when its last job ends


def plan_account(email: str, uid: str, action: str, job_ids: list[int]) -> None:
    """Register what to do with the account once all of `job_ids` end. A second
    batch for the same person while the first is still running joins it."""
    plan = _ACCOUNTS.get(email)
    if plan is None:
        _ACCOUNTS[email] = AccountPlan(uid=uid, action=action, jobs=set(job_ids))
        return
    plan.jobs |= set(job_ids)
    if action == "restore":
        plan.action = "restore"


def account_decision(plan: AccountPlan) -> bool:
    """Block the account? A previously blocked one always goes back to blocked;
    an active one only after a fully successful backup."""
    return plan.action == "restore" or (plan.action == "block" and plan.ok)


async def _settle_account(job_id: int, email: str, ok: bool) -> None:
    plan = _ACCOUNTS.get(email)
    if plan is None or job_id not in plan.jobs:
        return
    plan.jobs.discard(job_id)
    plan.ok = plan.ok and ok
    if plan.jobs:
        return                  # another job for this person is still queued/running
    _ACCOUNTS.pop(email, None)
    from app.models.models import ActivityLog
    from app.services import yandex360
    if account_decision(plan):
        try:
            await asyncio.to_thread(yandex360.set_enabled, plan.uid, False, yandex360.org_for(email))
            result = "blocked"
        except Exception as e:  # noqa: BLE001
            logger.exception("[mbbackup] could not block %s", email)
            result = f"block failed: {e}"[:300]
    else:
        result = "left active — the backup did not succeed"
    async with AsyncSessionFactory() as db:
        job = await db.get(MailboxBackupJob, job_id)
        if job:
            job.account_result = result
        db.add(ActivityLog(username="system", action="y360_account_blocked" if result == "blocked"
                           else "y360_account_block", details=f"{email}: {result}"))
        await db.commit()
    logger.info("[mbbackup] account %s after backup: %s", email, result)


def _check_cancel(cancel: threading.Event):
    if cancel.is_set():
        raise BackupCancelled()


# ─── modified UTF-7 (RFC 3501) folder names ──────────────────────────

def imap_utf7_decode(b: bytes) -> str:
    if isinstance(b, str):
        b = b.encode("ascii", errors="replace")
    result: list[str] = []
    i = 0
    while i < len(b):
        c = b[i]
        if c == ord("&"):
            j = b.find(b"-", i + 1)
            if j == -1:
                raise ValueError("invalid modified UTF-7: missing '-'")
            if j == i + 1:
                result.append("&")
            else:
                encoded = b[i + 1:j].replace(b",", b"/")
                encoded += b"=" * ((-len(encoded)) % 4)
                result.append(base64.b64decode(encoded).decode("utf-16-be"))
            i = j + 1
        else:
            result.append(chr(c))
            i += 1
    return "".join(result)


def _sanitize_filename(name: str) -> str:
    safe = _FS_INVALID.sub("_", name).strip(" .")
    return safe or "_"


def _parse_list_response(lines) -> list[bytes]:
    folders: list[bytes] = []
    pat = re.compile(rb'^\([^)]*\)\s+(?:NIL|"[^"]*")\s+(?:"((?:[^"\\]|\\.)*)"|(\S.*))\s*$')
    for line in lines or []:
        if not line:
            continue
        if isinstance(line, tuple) and len(line) >= 2:
            head, literal = line[0], line[1]
            if isinstance(head, bytes) and isinstance(literal, bytes):
                escaped = literal.replace(b"\\", b"\\\\").replace(b'"', b'\\"')
                line = re.sub(rb"\{\d+\}\s*$", b'"' + escaped + b'"', head)
        if not isinstance(line, bytes):
            continue
        m = pat.match(line)
        if not m:
            continue
        name = m.group(1) if m.group(1) is not None else m.group(2)
        folders.append(name.replace(b'\\"', b'"').replace(b"\\\\", b"\\"))
    return folders


def _imap_quote(value: bytes) -> bytes:
    return b'"' + value.replace(b"\\", b"\\\\").replace(b'"', b'\\"') + b'"'


# ─── batching + resume helpers ───────────────────────────────────────

_UID_RE = re.compile(rb"\bUID\s+(\d+)", re.I)
_SIZE_RE = re.compile(rb"\bRFC822\.SIZE\s+(\d+)", re.I)
_MAILFILE_UID_RE = re.compile(r"^\d+\.\d+_(\d+)\.")


def _resume_dir(email_addr: str) -> Path:
    return RESUME_ROOT / _sanitize_filename(email_addr.lower())


def _purge_old_resume_dirs(keep: Path) -> None:
    """Drop abandoned partial downloads so they can't fill the disk."""
    if not RESUME_ROOT.exists():
        return
    now = time.time()
    for d in RESUME_ROOT.iterdir():
        if d == keep or not d.is_dir():
            continue
        marker = d / ".last_used"
        try:
            age = now - (marker.stat().st_mtime if marker.exists() else d.stat().st_mtime)
        except OSError:
            continue
        if age > RESUME_TTL_SEC:
            logger.info("[mbbackup] purging stale resume dir %s", d.name)
            shutil.rmtree(d, ignore_errors=True)


def _existing_uids(folder_path: Path) -> set[int]:
    """UIDs already written by an earlier attempt (the UID is embedded in each
    Maildir file name). Anything half-written lives in tmp/ and is discarded."""
    tmp = folder_path / "tmp"
    if tmp.exists():
        for f in tmp.iterdir():
            try:
                f.unlink()
            except OSError:
                pass
    found: set[int] = set()
    new = folder_path / "new"
    if new.exists():
        for f in new.iterdir():
            m = _MAILFILE_UID_RE.match(f.name)
            if m:
                found.add(int(m.group(1)))
    return found


def _fetch_sizes(imap: imaplib.IMAP4_SSL) -> dict[bytes, int]:
    """UID → size for the selected folder, in one cheap round trip."""
    typ, data = imap.uid("fetch", "1:*", "(RFC822.SIZE)")
    sizes: dict[bytes, int] = {}
    if typ != "OK":
        return sizes
    for item in data or []:
        if isinstance(item, tuple):
            item = item[0]
        if not isinstance(item, bytes):
            continue
        u, z = _UID_RE.search(item), _SIZE_RE.search(item)
        if u and z:
            sizes[u.group(1)] = int(z.group(1))
    return sizes


def _next_batch(uids: list[bytes], idx: int, max_count: int, sizes: dict[bytes, int]) -> list[bytes]:
    batch: list[bytes] = []
    total = 0
    while idx + len(batch) < len(uids) and len(batch) < max_count:
        u = uids[idx + len(batch)]
        sz = sizes.get(u, 0)
        if batch and total + sz > BATCH_MAX_BYTES:
            break
        batch.append(u)
        total += sz
    return batch


def _parse_fetch(fetched, batch: list[bytes]) -> list[tuple[bytes, bytes]]:
    """(uid, body) pairs from a UID FETCH (RFC822) response. The UID normally sits
    in the header part; some servers put it after the literal instead."""
    out: list[tuple[bytes, bytes]] = []
    tuples = [i for i, p in enumerate(fetched or []) if isinstance(p, tuple) and len(p) >= 2 and p[1]]
    for n, i in enumerate(tuples):
        m = _UID_RE.search(fetched[i][0])
        if not m and i + 1 < len(fetched) and isinstance(fetched[i + 1], bytes):
            m = _UID_RE.search(fetched[i + 1])
        if m:
            uid = m.group(1)
        elif len(tuples) == len(batch):
            uid = batch[n]
        else:
            raise RuntimeError("IMAP FETCH response carried no UID and the batch can't be matched by position")
        out.append((uid, fetched[i][1]))
    return out


# ─── blocking pipeline (runs in a worker thread) ─────────────────────

def _imap_pull(email_addr: str, maildir: Path, prog: JobProgress, cancel: threading.Event) -> int:
    """Fetch every message from every folder into a Maildir layout, signed in
    as the employee through the Yandex 360 service application."""
    from app.core.dynamic_settings import eff
    from app.services.yandex360 import EmployeeToken
    s = get_settings()
    imap_host = eff("MAILBOX_BACKUP_IMAP_HOST", s.MAILBOX_BACKUP_IMAP_HOST)
    token = EmployeeToken(email_addr)

    def _connect() -> imaplib.IMAP4_SSL:
        conn = imaplib.IMAP4_SSL(imap_host, 993, timeout=IMAP_TIMEOUT)
        try:
            conn.authenticate("XOAUTH2", lambda _: token.xoauth2())
        except imaplib.IMAP4.error as e:
            raise RuntimeError(f"IMAP login failed — is IMAP enabled for the mailbox and mail:imap_ro "
                               f"granted to the service application? ({e})") from e
        return conn

    def _connect_with_retry() -> imaplib.IMAP4_SSL:
        """The very first connect used to be a single unguarded attempt — if it
        hung or dropped, the whole job (and the serialized queue behind it)
        died silently with no retry. Give it the same bounded retry+backoff
        as mid-fetch reconnects."""
        last_err: Exception = RuntimeError("no attempt made")
        for attempt in range(1, MAX_DROPS_WITHOUT_PROGRESS + 2):
            _check_cancel(cancel)
            try:
                return _connect()
            except (imaplib.IMAP4.abort, OSError) as e:
                last_err = e
                logger.warning("[mbbackup] initial IMAP connect failed (%s) — retry %d/%d",
                               e, attempt, MAX_DROPS_WITHOUT_PROGRESS + 1)
                prog.touch()
                for _ in range(min(30, 5 * attempt)):
                    _check_cancel(cancel)
                    time.sleep(1)
        raise RuntimeError(f"could not establish an IMAP connection after "
                           f"{MAX_DROPS_WITHOUT_PROGRESS + 1} attempts (last error: {last_err})")

    prog.phase = "connecting"
    prog.touch()
    imap = _connect_with_retry()
    drops = 0  # consecutive connection drops with no progress in between
    try:
        prog.phase = "listing"
        prog.touch()
        typ, list_raw = imap.list()
        if typ != "OK":
            raise RuntimeError(f"IMAP LIST failed: {typ}")
        folders_encoded = _parse_list_response(list_raw)

        # First pass: count messages per folder so the progress bar has a total.
        folder_infos: list[tuple[bytes, str, int]] = []
        for folder_bytes in folders_encoded:
            _check_cancel(cancel)
            prog.touch()
            try:
                display = imap_utf7_decode(folder_bytes)
            except Exception:
                display = folder_bytes.decode("latin-1", errors="replace")
            sel_typ, sel_data = imap.select(_imap_quote(folder_bytes), readonly=True)
            if sel_typ != "OK":
                logger.warning("[mbbackup] SELECT failed for %r — skipping", display)
                continue
            try:
                count = int(sel_data[0])
            except (TypeError, ValueError, IndexError):
                count = 0
            folder_infos.append((folder_bytes, display, count))

        prog.folders_total = len(folder_infos)
        prog.messages_total = sum(c for _, _, c in folder_infos)
        prog.phase = "fetching"
        prog.touch()

        maildir.mkdir(parents=True, exist_ok=True)
        hostname = _sanitize_filename(socket.gethostname() or "host")
        total = 0

        # UIDVALIDITY per folder: if the server renumbered a folder since the
        # partial download, the UIDs on disk mean nothing and must be refetched.
        state_path = maildir.parent / "uidvalidity.json"
        try:
            validity: dict[str, str] = json.loads(state_path.read_text())
        except (OSError, ValueError):
            validity = {}

        for folder_bytes, display, count in folder_infos:
            _check_cancel(cancel)
            prog.current_folder = display
            prog.touch()

            folder_path = maildir / _sanitize_filename(display)
            uids: Optional[list[bytes]] = None
            sizes: dict[bytes, int] = {}
            next_idx = 0  # resume point within the folder after a reconnect
            batch_cap = BATCH_SIZE

            while True:  # retry loop: reconnect + resume on connection drops
                _check_cancel(cancel)
                try:
                    if imap is None:
                        # Reconnect lives inside the try so a failed attempt (e.g.
                        # [Errno 101] network unreachable) counts as another drop and
                        # is retried, instead of escaping and killing the whole job.
                        imap = _connect()
                        prog.phase = "fetching"
                        prog.touch()
                    sel_typ, _ = imap.select(_imap_quote(folder_bytes), readonly=True)
                    if sel_typ != "OK":
                        logger.warning("[mbbackup] SELECT failed for %r — skipping", display)
                        break
                    if uids is None:
                        search_typ, search_data = imap.uid("search", None, "ALL")
                        if search_typ != "OK" or not search_data or not search_data[0]:
                            break
                        all_uids = search_data[0].split()
                        _, vdata = imap.response("UIDVALIDITY")
                        vnow = vdata[-1].decode() if vdata and vdata[-1] else ""
                        if vnow and validity.get(display) not in (None, vnow):
                            logger.warning("[mbbackup] UIDVALIDITY changed for %r — discarding partial download", display)
                            shutil.rmtree(folder_path, ignore_errors=True)
                        for sub in ("new", "cur", "tmp"):
                            (folder_path / sub).mkdir(parents=True, exist_ok=True)
                        have = _existing_uids(folder_path)
                        folder_sizes = _fetch_sizes(imap)
                        todo = [u for u in all_uids if int(u) not in have]
                        already = len(all_uids) - len(todo)
                        if vnow:
                            validity[display] = vnow
                            state_path.write_text(json.dumps(validity))
                        # assign last: an abort above must redo the whole block
                        sizes, uids = folder_sizes, todo
                        if already:
                            logger.info("[mbbackup] %r: %d/%d messages already on disk from an earlier attempt",
                                        display, already, len(all_uids))
                            total += already
                            prog.messages_done += already
                            prog.touch()

                    while next_idx < len(uids):
                        _check_cancel(cancel)
                        batch = _next_batch(uids, next_idx, batch_cap, sizes)
                        fetch_typ, fetched = imap.uid("fetch", b",".join(batch), "(RFC822)")
                        if fetch_typ != "OK":
                            if len(batch) > 1:  # don't silently lose a whole batch — retry smaller
                                batch_cap = max(1, len(batch) // 2)
                                continue
                            next_idx += 1  # a single message the server refuses: skip it, as before
                            continue
                        for uid, body in _parse_fetch(fetched, batch):
                            ts_us = int(time.time() * 1_000_000)
                            uid_str = uid.decode("ascii", errors="replace")
                            name = f"{ts_us}.{next_idx + 1}_{uid_str}.{hostname}"
                            # Maildir delivery: write in tmp/, then rename into new/ — a
                            # kill mid-write can never leave a truncated message behind.
                            tmp_file = folder_path / "tmp" / name
                            tmp_file.write_bytes(body)
                            os.replace(tmp_file, folder_path / "new" / name)
                            total += 1
                            prog.messages_done += 1
                        next_idx += len(batch)
                        drops = 0  # fetched something since the last drop
                        batch_cap = min(BATCH_SIZE, batch_cap * 2)  # ramp back up after a drop
                        prog.touch()
                    try:
                        imap.close()
                    except (imaplib.IMAP4.error, OSError):
                        pass
                    break  # folder complete
                except (imaplib.IMAP4.abort, OSError) as e:
                    drops += 1
                    batch_cap = 1  # find the offender: one message at a time, then ramp up
                    if drops > MAX_DROPS_WITHOUT_PROGRESS:
                        nxt = uids[next_idx].decode("ascii", "replace") if uids and next_idx < len(uids) else "?"
                        raise RuntimeError(
                            f"IMAP connection dropped {drops} times in a row without progress "
                            f"in {display!r} near UID {nxt} (last error: {e}). "
                            f"Downloaded messages are kept — re-run this mailbox to resume.") from e
                    logger.warning(
                        "[mbbackup] IMAP connection lost (%s) — reconnect %d/%d, resuming %r at message %d/%d",
                        e, drops, MAX_DROPS_WITHOUT_PROGRESS, display, next_idx, len(uids or []))
                    try:
                        if imap is not None:
                            imap.logout()
                    except Exception:
                        pass
                    imap = None
                    prog.phase = "reconnecting"
                    prog.touch()
                    for _ in range(min(RECONNECT_BACKOFF_MAX, 10 * drops)):  # backoff, still cancellable
                        _check_cancel(cancel)
                        time.sleep(1)
                        if _ % 10 == 0:
                            prog.touch()

            prog.folders_done += 1
            prog.touch()
        return total
    finally:
        try:
            imap.logout()
        except Exception:
            pass


def _archive_maildir(maildir: Path, archive: Path, prog: JobProgress) -> None:
    import zstandard as zstd
    from app.core.dynamic_settings import eff
    s = get_settings()
    zstd_level = eff("MAILBOX_BACKUP_ZSTD_LEVEL", s.MAILBOX_BACKUP_ZSTD_LEVEL, cast=int)
    cctx = zstd.ZstdCompressor(level=zstd_level, threads=-1)

    def _touch_filter(tarinfo: tarfile.TarInfo) -> tarfile.TarInfo:
        # Compressing a large mailbox can take far longer than the fetch phase
        # ever did — without a heartbeat per file added, the stall watchdog
        # would (wrongly) kill a job that's working fine, just slowly.
        prog.bytes_done += max(tarinfo.size, 0)
        prog.touch()
        return tarinfo

    with open(archive, "wb") as fout:
        with cctx.stream_writer(fout, closefd=False) as compressor:
            with tarfile.open(fileobj=compressor, mode="w|") as tar:
                tar.add(str(maildir), arcname=maildir.name, filter=_touch_filter)


def _sha256_file(path: Path, prog: JobProgress) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
            prog.bytes_done += len(chunk)
            prog.touch()
    return h.hexdigest()


def _maildir_to_mboxset(maildir: Path, out_dir: Path, prog: JobProgress) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    produced: list[Path] = []
    for sub in sorted(maildir.iterdir()):
        if not sub.is_dir():
            continue
        mbox_path = out_dir / f"{sub.name}.mbox"
        src = mailbox.Maildir(str(sub), create=False)
        dst = mailbox.mbox(str(mbox_path), create=True)
        try:
            dst.lock()
            for _key, msg in src.iteritems():
                dst.add(msg)
                prog.touch()
            dst.flush()
        finally:
            dst.unlock()
            dst.close()
            src.close()
        produced.append(mbox_path)
    return produced


def _make_s3_client():
    import boto3
    from botocore.config import Config as BotoConfig
    from app.core.dynamic_settings import eff
    s = get_settings()
    return boto3.client(
        "s3",
        endpoint_url=s.S3_ENDPOINT_URL,
        region_name=eff("S3_REGION", s.S3_REGION),
        aws_access_key_id=eff("S3_ACCESS_KEY_ID", s.S3_ACCESS_KEY_ID),
        aws_secret_access_key=eff("S3_SECRET_ACCESS_KEY", s.S3_SECRET_ACCESS_KEY),
        config=BotoConfig(
            signature_version="s3v4",
            retries={"max_attempts": 5, "mode": "standard"},
            s3={"addressing_style": "virtual"},
        ),
    )


def _s3_upload(s3, local: Path, key: str, prog: JobProgress, metadata: Optional[dict] = None,
               track_bytes: bool = False) -> dict:
    from botocore.exceptions import BotoCoreError, ClientError
    from app.core.dynamic_settings import eff
    s = get_settings()
    extra: dict = {"StorageClass": eff("S3_STORAGE_CLASS", s.S3_STORAGE_CLASS).upper()}
    if metadata:
        extra["Metadata"] = {k: str(v) for k, v in metadata.items()}
    transferred = 0

    def _on_chunk(nbytes: int) -> None:
        nonlocal transferred
        transferred += nbytes
        # Callback fires per chunk sent — the heartbeat that keeps a large
        # (many-GB) upload from looking stalled to the watchdog. Only the
        # main archive upload (not the tiny sha256/mbox side files) drives
        # the job's displayed byte progress.
        if track_bytes:
            prog.bytes_done = transferred
        prog.touch()

    try:
        s3.upload_file(Filename=str(local), Bucket=s.S3_BUCKET, Key=key, ExtraArgs=extra,
                       Callback=_on_chunk)
    except (ClientError, BotoCoreError) as e:
        raise RuntimeError(f"S3 upload failed for {key}: {e}") from e
    try:
        return s3.head_object(Bucket=s.S3_BUCKET, Key=key)
    except (ClientError, BotoCoreError) as e:
        logger.warning("[mbbackup] HEAD after upload failed for %s: %s", key, e)
        return {}


def _run_pipeline(email_addr: str, prog: JobProgress,
                  cancel: threading.Event) -> dict:
    """Full blocking pipeline. Returns result fields for the DB row."""
    from app.core.dynamic_settings import eff
    s = get_settings()
    workdir = Path(tempfile.mkdtemp(prefix="mbbackup-"))
    # The Maildir lives outside workdir so a failed run keeps its download (see RESUME_ROOT).
    resume_dir = _resume_dir(email_addr)
    resume_dir.mkdir(parents=True, exist_ok=True)
    _purge_old_resume_dirs(keep=resume_dir)
    (resume_dir / ".last_used").touch()
    try:
        maildir = resume_dir / "Maildir"
        try:
            total = _imap_pull(email_addr, maildir, prog, cancel)
        finally:
            (resume_dir / ".last_used").touch()
        if total == 0:
            raise RuntimeError("mailbox produced 0 messages — nothing to back up "
                               "(is IMAP access enabled for this account?)")

        _check_cancel(cancel)
        prog.phase = "archiving"
        # Known upfront (just stat() calls) — gives the archiving phase a real
        # byte total to show progress and an ETA against, same as fetching
        # has a message total.
        prog.bytes_total = sum(f.stat().st_size for f in maildir.rglob("*") if f.is_file())
        prog.bytes_done = 0
        prog.touch()
        ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        archive_name = f"{_sanitize_filename(email_addr)}_{ts}.tar.zst"
        archive = workdir / archive_name
        _archive_maildir(maildir, archive, prog)

        _check_cancel(cancel)
        prog.phase = "hashing"
        prog.bytes_total = archive.stat().st_size
        prog.bytes_done = 0
        prog.touch()
        local_sha = _sha256_file(archive, prog)
        sha_file = workdir / f"{archive_name}.sha256"
        sha_file.write_text(f"{local_sha}  {archive_name}\n", encoding="utf-8")

        _check_cancel(cancel)
        prog.phase = "uploading"
        prog.bytes_total = archive.stat().st_size
        prog.bytes_done = 0
        prog.touch()
        s3 = _make_s3_client()
        from app.services.yandex360 import s3_subdir
        prefix = "/".join(p for p in (eff("S3_PREFIX", s.S3_PREFIX).strip("/"), s3_subdir(email_addr)) if p)
        backup_dirname = f"{_sanitize_filename(email_addr)}_{ts}"
        key_prefix = f"{prefix}/{backup_dirname}" if prefix else backup_dirname
        archive_key = f"{key_prefix}/{archive_name}"
        meta = {"sha256": local_sha, "email": email_addr, "backup-timestamp": ts}
        head = _s3_upload(s3, archive, archive_key, prog, metadata=meta, track_bytes=True)
        _s3_upload(s3, sha_file, f"{archive_key}.sha256", prog, metadata=meta)

        prog.phase = "verifying"
        prog.bytes_total = 0
        prog.bytes_done = 0
        prog.touch()
        local_size = archive.stat().st_size
        server_size = head.get("ContentLength") if head else None
        if head and server_size != local_size:
            raise RuntimeError(f"upload verification failed: size mismatch "
                               f"local={local_size} server={server_size}")

        prog.phase = "mbox"
        prog.touch()
        mbox_files = _maildir_to_mboxset(maildir, workdir / "mbox", prog)
        for mf in mbox_files:
            _s3_upload(s3, mf, f"{key_prefix}/mbox/{mf.name}", prog,
                       metadata={**meta, "mbox-folder": mf.stem})

        shutil.rmtree(resume_dir, ignore_errors=True)  # fully backed up — nothing left to resume
        return {
            "archive_size": local_size,
            "sha256": local_sha,
            "s3_url": f"s3://{s.S3_BUCKET}/{archive_key}",
            "mbox_count": len(mbox_files),
        }
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ─── async job wrapper ───────────────────────────────────────────────

def _swallow_late_result(fut: asyncio.Future) -> None:
    """Once we've given up on a stalled/canceled pipeline, its thread may still
    finish later (or never). Touch the result so asyncio doesn't log an
    'exception was never retrieved' warning for it."""
    if not fut.cancelled():
        fut.exception()


async def _run_pipeline_watched(pipeline, prog: JobProgress, cancel: threading.Event, *args) -> dict:
    """Run the blocking pipeline in a worker thread, but stop waiting on it if
    it goes silent for too long or gets canceled — a thread stuck inside a
    blocking syscall (e.g. a hung DNS lookup) can't be killed from here, so
    "giving up" means abandoning the thread and freeing the job queue rather
    than actually stopping it; it's left to finish or die on its own."""
    fut = asyncio.ensure_future(asyncio.to_thread(pipeline, *args, prog, cancel))
    while True:
        done, _pending = await asyncio.wait({fut}, timeout=2)
        if fut in done:
            return fut.result()
        if cancel.is_set():
            fut.add_done_callback(_swallow_late_result)
            raise BackupCancelled()
        if time.time() - prog.updated_at > STALL_TIMEOUT_SEC:
            fut.add_done_callback(_swallow_late_result)
            raise RuntimeError(
                f"backup stalled — no progress for over {STALL_TIMEOUT_SEC}s, likely a network "
                f"call hung below the connection timeout. Gave up so the rest of the queue could "
                f"continue — retry this backup.")


async def run_backup_job(job_id: int, email_addr: str, kind: str = "mail") -> None:
    """Execute one backup job; updates the DB row at start and finish."""
    busy_key = f"{kind}:{email_addr.lower()}"
    prog = JOBS.setdefault(job_id, JobProgress())
    cancel = _CANCELS.setdefault(job_id, threading.Event())
    _RUNNING.add(busy_key)
    ok = False
    try:
        # Serialize pipelines: batch submissions queue up and run one at a time.
        async with _GLOBAL_LOCK:
            # Canceled while still queued — the API already marked the DB row.
            if cancel.is_set():
                logger.info("[mbbackup] job %s for %s canceled while queued", job_id, email_addr)
                return

            async with AsyncSessionFactory() as db:
                job = await db.get(MailboxBackupJob, job_id)
                if not job:
                    return
                job.status = "running"
                job.started_at = utcnow()
                await db.commit()

            try:
                if kind == "disk":
                    from app.services import disk_backup_service
                    result = await _run_pipeline_watched(disk_backup_service.run_pipeline, prog, cancel, email_addr)
                else:
                    result = await _run_pipeline_watched(_run_pipeline, prog, cancel, email_addr)
                status, error = "success", None
            except BackupCancelled:
                result, status, error = {}, "canceled", None
            except Exception as e:  # noqa: BLE001
                logger.exception("[mbbackup] job %s for %s failed", job_id, email_addr)
                result, status, error = {}, "failed", str(e)[:2000]

        async with AsyncSessionFactory() as db:
            job = await db.get(MailboxBackupJob, job_id)
            if not job:
                return
            job.status = status
            job.error = error
            job.phase = "done" if status in ("success", "canceled") else prog.phase
            job.finished_at = utcnow()
            job.folders_total = prog.folders_total
            job.folders_done = prog.folders_done
            job.messages_total = prog.messages_total
            job.messages_done = prog.messages_done
            job.current_folder = None
            for k, v in result.items():
                setattr(job, k, v)
            await db.commit()
        ok = status == "success"
        logger.info("[mbbackup] job %s for %s finished: %s", job_id, email_addr, status)
    finally:
        _RUNNING.discard(busy_key)
        JOBS.pop(job_id, None)
        _CANCELS.pop(job_id, None)
        # Every exit (success, failure, cancel — also while still queued) counts,
        # so a person's account is never left unblocked by a job that never ran.
        try:
            await _settle_account(job_id, email_addr.lower(), ok)
        except Exception:  # noqa: BLE001
            logger.exception("[mbbackup] account handling for %s failed", email_addr)


async def fail_stale_jobs() -> None:
    """On startup: mark jobs left 'running'/'queued' by a previous process as failed."""
    from sqlalchemy import select
    async with AsyncSessionFactory() as db:
        res = await db.execute(
            select(MailboxBackupJob).where(MailboxBackupJob.status.in_(("queued", "running")))
        )
        stale = res.scalars().all()
        restore: dict[str, MailboxBackupJob] = {}
        for job in stale:
            job.status = "failed"
            job.error = "interrupted by a backend restart"
            job.finished_at = utcnow()
            if job.account_action == "restore":
                restore[job.email.lower()] = job
            elif job.account_action == "block":
                job.account_result = "left active — the backup did not succeed"
        if stale:
            await db.commit()
            logger.warning("[mbbackup] marked %d stale job(s) as failed", len(stale))
    # The restart lost the in-memory plans: accounts the backup had unblocked
    # go back to blocked, as they would have after a failed run.
    for email, job in restore.items():
        from app.services import yandex360
        try:
            u = await asyncio.to_thread(yandex360.find_user, email, True)
            await asyncio.to_thread(yandex360.set_enabled, u["id"], False, u["_org"])
            result = "blocked"
        except Exception as e:  # noqa: BLE001
            logger.exception("[mbbackup] could not re-block %s after restart", email)
            result = f"block failed: {e}"[:300]
        async with AsyncSessionFactory() as db:
            row = await db.get(MailboxBackupJob, job.id)
            if row:
                row.account_result = result
                await db.commit()
