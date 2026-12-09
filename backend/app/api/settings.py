"""Admin-editable runtime settings — overrides for app/core/config.py env
defaults, stored in AppSetting and resolved live via dynamic_settings.eff().
Admin-only: these are infra-sensitive (integration tokens, session policy).
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import require_admin
from app.core.encryption import encrypt
from app.core.config import Settings, get_settings
from app.core.dynamic_settings import load_settings_cache, is_set
from app.core.scheduler import scheduler
from app.core.settings_registry import SETTINGS_REGISTRY, SETTINGS_BY_KEY
from app.models.models import User, AppSetting
from app.schemas.schemas import SettingFieldResponse, SettingsUpdate
from app.services.audit import log_action

router = APIRouter(prefix="/admin/settings", tags=["admin-settings"])


@router.get("", response_model=list[SettingFieldResponse])
async def list_settings(
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    settings = get_settings()
    result = await db.execute(select(AppSetting))
    overrides = {row.key: row for row in result.scalars().all()}

    out = []
    for field in SETTINGS_REGISTRY:
        key = field["key"]
        row = overrides.get(key)
        admin_set = bool(row and row.value not in (None, ""))
        env_value = getattr(settings, key, "")
        default = Settings.model_fields[key].default if key in Settings.model_fields else None
        # "env" = the server environment gives a value other than the code default
        env_set = env_value not in (None, "") and env_value != default
        common = dict(
            key=key, category=field["category"], label=field["label"], type=field["type"],
            requires_restart=field.get("requires_restart", False),
            section=field.get("section"), hint=field.get("hint"),
        )
        if field.get("is_secret"):
            source = "admin" if admin_set else ("env" if env_value else "unset")
            out.append(SettingFieldResponse(**common, is_secret=True, source=source,
                                            is_set=admin_set, env_set=bool(env_value)))
        else:
            source = "admin" if admin_set else ("env" if env_set else "default")
            effective = row.value if admin_set else ("" if env_value is None else str(env_value))
            out.append(SettingFieldResponse(**common, is_secret=False, source=source, value=effective))
    return out


def _clean(field: dict, value: str | None) -> str | None:
    """Trim what was pasted and refuse what can't be right: a secret or token
    with spaces, terminal borders or non-Latin letters in it (copied together
    with the text around it), or a number that isn't one."""
    if value is None:
        return None
    value = value.strip()
    if value == "":
        return value
    if field["type"] == "int":
        try:
            int(value)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"{field['label']}: must be a whole number")
    if field.get("is_secret") and not all(c.isascii() and c.isprintable() and not c.isspace() for c in value):
        raise HTTPException(status_code=400, detail=(
            f"{field.get('section') or field['category']} — {field['label']}: the value has spaces or "
            f"non-Latin characters — it was probably copied together with surrounding text"))
    return value


@router.patch("", response_model=list[SettingFieldResponse])
async def update_settings(
    body: SettingsUpdate,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    unknown = [k for k in body.values if k not in SETTINGS_BY_KEY]
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown setting(s): {', '.join(unknown)}")
    values = {k: _clean(SETTINGS_BY_KEY[k], v) for k, v in body.values.items()}

    result = await db.execute(select(AppSetting).where(AppSetting.key.in_(values.keys())))
    existing = {row.key: row for row in result.scalars().all()}

    changed = []
    for key, value in values.items():
        field = SETTINGS_BY_KEY[key]
        row = existing.get(key)
        if not row:
            row = AppSetting(key=key, is_secret=field.get("is_secret", False))
            db.add(row)

        # Empty string clears the override (falls back to env default).
        stored_value = None if value in (None, "") else value
        if field.get("is_secret") and stored_value is not None:
            stored_value = encrypt(stored_value)

        row.value = stored_value
        row.updated_by = admin.username
        changed.append(key)

    await db.flush()
    await log_action(db, admin, "settings_update", f"Updated: {', '.join(changed)}")
    await db.commit()

    await load_settings_cache(db)

    if "MAIL_POLL_INTERVAL" in changed:
        settings = get_settings()
        from app.core.dynamic_settings import eff
        interval = eff("MAIL_POLL_INTERVAL", settings.MAIL_POLL_INTERVAL, cast=int)
        try:
            scheduler.reschedule_job("mail_reporter_poll", trigger="interval", seconds=interval)
        except Exception:
            pass  # job may not exist yet in this process (e.g. fresh dev DB) — next restart picks it up

    return await list_settings(db=db, _admin=admin)
