"""Main application entry point."""
import logging
from datetime import datetime, timedelta, timezone, time as dtime
from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Send, Scope
from starlette.datastructures import MutableHeaders
from starlette.responses import Response

# Configure logging before any application modules are imported so that
# log messages emitted during module-level code (e.g. settings validation)
# are captured by the configured formatter.
from app.core.logging_config import configure_logging
configure_logging()

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.config import get_settings
from app.core.database import engine, Base, get_db
from app.core.security import hash_password
from app.core.scheduler import scheduler
from app.api import auth, users, groups, schedule, reminders, notifications, admin_config
from app.api import mail_reporter
from app.api import runbooks
from app.api import tools
from app.api import tickets
from app.api import alerts
from app.api import status as status_api
from app.api import assistant
from app.api import sso
from app.api import settings as settings_api
from app.api import purchases
from app.api import office_map
from app.api import disposals
from app.services import keycloak_service
from app.workers.reminder_worker import check_and_fire_reminders
from app.workers.shift_notification_scheduler import schedule_pending_notifications
from app.workers.shift_notification_worker import check_shift_notifications
from app.services.telegram_service import poll_telegram_updates
from app.services.mail_reporter_service import check_all_mailboxes
from app.services.zammad_sync_service import sync_active_zammad_tickets

logger = logging.getLogger(__name__)
settings = get_settings()


async def seed_defaults():
    """Create admin, demo users, and default shift configs."""
    from sqlalchemy import select
    from app.core.database import AsyncSessionFactory
    from app.models.models import User, UserRole, ShiftConfig, ShiftType, Group

    async with AsyncSessionFactory() as db:
        # Default admin
        result = await db.execute(select(User).where(User.role == UserRole.ADMIN).limit(1))
        if result.scalar_one_or_none() is None:
            admin = User(
                username="admin", display_name="Admin",
                hashed_password=hash_password("admin123"),
                role=UserRole.ADMIN,
            )
            db.add(admin)

            for name in ["Alice", "Bob", "Carol", "Dave", "Eve"]:
                db.add(User(
                    username=name.lower(), display_name=name,
                    hashed_password=hash_password("engineer123"),
                    role=UserRole.ENGINEER, min_shift_gap_days=2, max_shifts_per_week=3,
                ))

            # Default group
            g = Group(name="Team Alpha", description="Default support team", color="#6366f1")
            db.add(g)
            logger.info("Created default admin, engineers, and group")

        # Default shift configs
        result = await db.execute(select(ShiftConfig).limit(1))
        if result.scalar_one_or_none() is None:
            configs = [
                ShiftConfig(
                    shift_type=ShiftType.DAY, label="Day Shift",
                    duration_hours=12, default_start_time=dtime(8, 0),
                    default_end_time=dtime(20, 0), color="#f59e0b",
                    emoji="☀️", requires_location=False,
                ),
                ShiftConfig(
                    shift_type=ShiftType.NIGHT, label="Night Shift",
                    duration_hours=12, default_start_time=dtime(20, 0),
                    default_end_time=dtime(8, 0), color="#6366f1",
                    emoji="🌙", requires_location=False,
                ),
                ShiftConfig(
                    shift_type=ShiftType.OFFICE, label="Office Shift",
                    duration_hours=8, default_start_time=dtime(9, 0),
                    default_end_time=dtime(17, 0), color="#10b981",
                    emoji="🏢", requires_location=True,
                ),
            ]
            for c in configs:
                db.add(c)
            logger.info("Created default shift configs")

        await db.commit()



async def seed_routing_rules():
    """Upsert built-in routing rules. Safe to run on every startup."""
    from sqlalchemy import select
    from app.core.database import AsyncSessionFactory
    from app.models.models import MailRoutingRule
    from app.services.mail_reporter_service import BUILTIN_RULES

    async with AsyncSessionFactory() as db:
        # Remove deprecated combined category — merged into onboarding
        dep = await db.execute(
            select(MailRoutingRule).where(MailRoutingRule.builtin_key == "onboarding_offboarding")
        )
        dep_rule = dep.scalar_one_or_none()
        if dep_rule:
            await db.delete(dep_rule)
            await db.commit()

        for rule_data in BUILTIN_RULES:
            key = rule_data["builtin_key"]
            result = await db.execute(
                select(MailRoutingRule).where(MailRoutingRule.builtin_key == key)
            )
            existing = result.scalar_one_or_none()
            if existing is None:
                db.add(MailRoutingRule(
                    is_builtin=True,
                    builtin_key=key,
                    name=rule_data["name"],
                    label=rule_data["label"],
                    color=rule_data["color"],
                    hashtag=rule_data.get("hashtag"),
                    mention_users=rule_data.get("mention_users"),
                    include_body=rule_data.get("include_body", True),
                    priority=rule_data.get("priority", 100),
                    enabled=True,
                ))
        await db.commit()
    logger.info("Built-in routing rules seeded")


async def _migrate_avatar_urls() -> None:
    """Rewrite old /avatars/<uuid>.<ext> URLs to /api/users/avatar/<uuid> (one-time, idempotent)."""
    from app.core.database import AsyncSessionFactory
    from app.models.models import User
    from sqlalchemy import select
    import re

    async with AsyncSessionFactory() as db:
        result = await db.execute(select(User).where(User.avatar_url.like("/avatars/%")))
        migrated = 0
        for user in result.scalars().all():
            m = re.match(r"^/avatars/([^.]+)\.", user.avatar_url)
            if m:
                user.avatar_url = f"/api/users/avatar/{m.group(1)}"
                migrated += 1
        if migrated:
            await db.commit()
            logger.info("Migrated %d avatar URLs to /api/users/avatar/<id>", migrated)


async def _migrate_imap_passwords() -> None:
    """One-time migration: encrypt any remaining plaintext IMAP passwords."""
    from cryptography.fernet import InvalidToken
    from app.core.encryption import encrypt, decrypt
    from app.core.database import AsyncSessionFactory
    from app.models.models import MailboxConfig
    from sqlalchemy import select

    async with AsyncSessionFactory() as db:
        result = await db.execute(select(MailboxConfig))
        migrated = 0
        for mb in result.scalars().all():
            if not mb.password:
                continue
            try:
                decrypt(mb.password)  # Already encrypted — no-op
            except Exception:
                mb.password = encrypt(mb.password)  # Plaintext — encrypt it
                migrated += 1
        if migrated:
            await db.commit()
            logger.info("Encrypted %d IMAP passwords", migrated)


async def _migrate_encryption_key() -> None:
    """One-time cleanup: once DATA_ENCRYPTION_KEY is set, re-encrypt any
    values still under the legacy SECRET_KEY-derived key onto the new one.
    Not required for correctness — decrypt() already falls back to the old
    key via MultiFernet — this just consolidates onto the new key over time.
    """
    if not settings.DATA_ENCRYPTION_KEY:
        return

    from app.core.encryption import encrypt, decrypt, _derive_key
    from app.core.database import AsyncSessionFactory
    from app.models.models import MailboxConfig, User, AppSetting
    from cryptography.fernet import Fernet
    from sqlalchemy import select

    new_fernet = Fernet(_derive_key(settings.DATA_ENCRYPTION_KEY))

    def _under_new_key(ciphertext: str) -> bool:
        try:
            new_fernet.decrypt(ciphertext.encode())
            return True
        except Exception:
            return False

    async with AsyncSessionFactory() as db:
        migrated = 0

        result = await db.execute(select(MailboxConfig))
        for mb in result.scalars().all():
            if mb.password and not _under_new_key(mb.password):
                mb.password = encrypt(decrypt(mb.password))
                migrated += 1

        result = await db.execute(select(User).where(User.sso_refresh_token_encrypted.isnot(None)))
        for user in result.scalars().all():
            if user.sso_refresh_token_encrypted and not _under_new_key(user.sso_refresh_token_encrypted):
                user.sso_refresh_token_encrypted = encrypt(decrypt(user.sso_refresh_token_encrypted))
                migrated += 1

        result = await db.execute(select(AppSetting).where(AppSetting.is_secret == True))
        for row in result.scalars().all():
            if row.value and not _under_new_key(row.value):
                row.value = encrypt(decrypt(row.value))
                migrated += 1

        if migrated:
            await db.commit()
            logger.info("Re-encrypted %d values onto DATA_ENCRYPTION_KEY", migrated)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Idempotent safety net for local dev where Alembic isn't run.
    # In Docker, `alembic upgrade head` runs before uvicorn (see docker-compose.yml),
    # so this is effectively a no-op there.
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await seed_defaults()
    await seed_routing_rules()
    await _migrate_imap_passwords()
    await _migrate_avatar_urls()
    await _migrate_encryption_key()

    from app.core.database import AsyncSessionFactory
    from app.core.dynamic_settings import load_settings_cache, eff
    async with AsyncSessionFactory() as _settings_db:
        await load_settings_cache(_settings_db)

    await sync_active_zammad_tickets()

    # Mailbox backup jobs don't survive restarts — mark orphans as failed.
    from app.services.mailbox_backup_service import fail_stale_jobs
    await fail_stale_jobs()

    # Reminder worker
    scheduler.add_job(check_and_fire_reminders, "interval", seconds=30)

    # Shift notifications: schedule one-time jobs for each future published shift.
    # Re-runs on every startup so jobs survive server restarts.
    await schedule_pending_notifications(scheduler)

    if settings.TELEGRAM_BOT_TOKEN:
        scheduler.add_job(
            poll_telegram_updates, "interval", seconds=20,
            id="telegram_poll", max_instances=1, coalesce=True,
        )

    # Mail reporter — check all enabled mailboxes on a configurable interval
    # (admin-overridable live via Admin > Settings, see app/api/settings.py)
    scheduler.add_job(
        check_all_mailboxes, "interval",
        seconds=eff("MAIL_POLL_INTERVAL", settings.MAIL_POLL_INTERVAL, cast=int),
        id="mail_reporter_poll", max_instances=1, coalesce=True,
    )

    # Mail triage digest: what the AI held back from Telegram, in one post at
    # the configured local hours.
    from app.services.mail_triage import send_digest
    scheduler.add_job(
        send_digest, "cron",
        hour=eff("MAIL_DIGEST_HOURS", settings.MAIL_DIGEST_HOURS) or "10,18", minute=0,
        timezone=eff("MAIL_DIGEST_TZ", settings.MAIL_DIGEST_TZ) or "UTC",
        id="mail_digest", max_instances=1, coalesce=True,
    )

    # Shift notification safety-net: fires if a precise 'date' job was missed
    # (e.g. server was down at exact start time). Dedup via ShiftNotificationLog.
    scheduler.add_job(
        check_shift_notifications, "interval", seconds=60,
        id="shift_notification_fallback", max_instances=1, coalesce=True,
    )

    # Zammad ticket board: periodic re-sync so the board stays fresh even if a
    # webhook is missed or the server was down. Idempotent upsert.
    if settings.ZAMMAD_URL and settings.ZAMMAD_API_TOKEN:
        scheduler.add_job(
            sync_active_zammad_tickets, "interval", minutes=5,
            kwargs={"force": True},
            id="zammad_sync", max_instances=1, coalesce=True,
        )

    # Ticket open-overdue Telegram escalation (15/30/60 min). Off unless a chat is set.
    if settings.ZAMMAD_TELEGRAM_CHAT_ID:
        from app.services.ticket_notifications import check_open_ticket_escalations
        scheduler.add_job(
            check_open_ticket_escalations, "interval", minutes=1,
            id="zammad_open_escalation", max_instances=1, coalesce=True,
        )

    # Subscriptions & Purchases: log passed renewals + renewal reminders. Hourly
    # and idempotent; the first run comes a minute after boot, not at import.
    from app.services.purchases_service import run_renewals
    scheduler.add_job(
        run_renewals, "interval", hours=1,
        next_run_time=datetime.now(timezone.utc) + timedelta(minutes=1),
        id="purchases_renewals", max_instances=1, coalesce=True,
    )

    scheduler.start()
    logger.info("Scheduler started: reminders (30s), shift notifications (pre-scheduled + 60s fallback), mail reporter (%ds)", settings.MAIL_POLL_INTERVAL)

    yield
    scheduler.shutdown()
    await engine.dispose()


app = FastAPI(title=settings.APP_NAME, version=settings.APP_VERSION, lifespan=lifespan)

# Middleware is applied in reverse registration order (last added = outermost = runs first).
# SecurityHeadersMiddleware is added after CORSMiddleware so it runs outermost,
# ensuring headers are set on every response including CORS preflights.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class LimitBodySizeMiddleware:
    """Reject requests whose Content-Length exceeds MAX_BODY_BYTES.

    Checks Content-Length header only (not streaming bodies). Clients sending
    chunked transfer-encoding without Content-Length are not caught here — that
    is an acceptable trade-off for an internal portal with trusted clients.
    """
    MAX_BODY_BYTES = 3 * 1024 * 1024  # 3 MB (accommodates 2 MB avatar uploads)

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = dict(scope.get("headers", []))
            content_length_raw = headers.get(b"content-length")
            if content_length_raw is not None:
                try:
                    content_length = int(content_length_raw)
                except (ValueError, TypeError):
                    content_length = None
                if content_length is not None and content_length > self.MAX_BODY_BYTES:
                    response = Response(
                        content='{"detail": "Request body too large"}',
                        status_code=413,
                        media_type="application/json",
                    )
                    await response(scope, receive, send)
                    return
        await self.app(scope, receive, send)


class SecurityHeadersMiddleware:
    """Pure-ASGI security headers middleware.

    Injects security headers by wrapping the ASGI send callable rather than
    subclassing BaseHTTPMiddleware. This avoids the known Starlette issue where
    BaseHTTPMiddleware intercepts unhandled exceptions before FastAPI's exception
    handlers can log them.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
                headers["X-XSS-Protection"] = "0"
                headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
            await send(message)

        await self.app(scope, receive, send_with_headers)

app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(LimitBodySizeMiddleware)

app.include_router(auth.router, prefix="/api")
app.include_router(sso.router, prefix="/api")
app.include_router(users.router, prefix="/api")
app.include_router(groups.router, prefix="/api")
app.include_router(schedule.router, prefix="/api")
app.include_router(reminders.router, prefix="/api")
app.include_router(notifications.router, prefix="/api")
app.include_router(admin_config.router, prefix="/api")
app.include_router(mail_reporter.router, prefix="/api")
app.include_router(runbooks.router, prefix="/api")
app.include_router(tickets.router, prefix="/api")
app.include_router(alerts.router, prefix="/api")
app.include_router(status_api.router, prefix="/api")
app.include_router(assistant.router, prefix="/api")
app.include_router(tools.router, prefix="/api")
app.include_router(office_map.router, prefix="/api")
app.include_router(disposals.router, prefix="/api")
app.include_router(purchases.router, prefix="/api")
app.include_router(settings_api.router, prefix="/api")


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request: Request, exc: Exception):
    logger.error("Unhandled exception on %s %s", request.method, request.url, exc_info=exc)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


@app.get("/api/health")
async def health(db: AsyncSession = Depends(get_db)):
    db_status = "ok"
    try:
        await db.execute(text("SELECT 1"))
    except Exception as e:
        logger.error("Health check: DB unreachable: %s", e)
        db_status = "error"
    status_code = 200 if db_status == "ok" else 503
    return JSONResponse(
        status_code=status_code,
        content={"status": "ok" if db_status == "ok" else "degraded",
                 "db": db_status,
                 "version": settings.APP_VERSION},
    )


@app.get("/api/config")
async def public_config():
    """Public config exposed to the frontend (no secrets)."""
    from app.core.dynamic_settings import eff
    return {
        "telegram_bot_username": settings.TELEGRAM_BOT_USERNAME,
        "app_name": eff("APP_NAME", settings.APP_NAME),
        "ticket_bot_url": eff("ZAMMAD_CUSTOMER_BOT_URL", settings.ZAMMAD_CUSTOMER_BOT_URL),
        "portal_timezone": eff("PORTAL_TIMEZONE", settings.PORTAL_TIMEZONE),
        "sso_enabled": keycloak_service.enabled(),
        "environment": settings.ENVIRONMENT,
    }
