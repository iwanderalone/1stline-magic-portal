"""Mail Reporter API — CRUD for mailbox configs + email log viewer."""
import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import select, delete, desc, func, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user, require_admin_or_manager, get_or_404
from app.models.models import MailboxConfig, EmailLog, EmailComment, EmailReply, MailRoutingRule, User
from app.schemas.schemas import (
    MailboxConfigCreate, MailboxConfigUpdate, MailboxConfigResponse, EmailLogResponse,
    EmailLogDetailResponse, EmailLogUpdate, EmailCommentCreate, EmailCommentResponse,
    EmailReplyCreate, EmailReplyResponse, EmailTriageFeedback,
    MailRoutingRuleCreate, MailRoutingRuleUpdate, MailRoutingRuleResponse,
    MailRuleTestRequest, MailRuleTestResponse,
)
from app.services.smtp_service import send_reply, extract_address, SmtpError
from app.services.mail_reporter_service import (
    _test_imap_connection, apply_rule_to_existing, check_all_mailboxes,
)
from app.core.encryption import encrypt, decrypt

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/mail-reporter", tags=["mail-reporter"])


# ─── Mailbox CRUD ─────────────────────────────────────────────────────

@router.get("/mailboxes", response_model=list[MailboxConfigResponse])
async def list_mailboxes(
    db: AsyncSession = Depends(get_db),
    _=Depends(require_admin_or_manager),
):
    result = await db.execute(select(MailboxConfig).order_by(MailboxConfig.id))
    return result.scalars().all()


@router.post("/mailboxes", response_model=MailboxConfigResponse, status_code=201)
async def create_mailbox(
    body: MailboxConfigCreate,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_admin_or_manager),
):
    # Check duplicate email
    existing = await db.execute(
        select(MailboxConfig).where(MailboxConfig.email == body.email)
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Mailbox with this email already exists")

    data = body.model_dump()
    if data.get("password"):
        data["password"] = encrypt(data["password"])
    mb = MailboxConfig(**data)
    db.add(mb)
    await db.commit()
    await db.refresh(mb)
    logger.info(f"[mail-reporter] Mailbox created: {mb.email}")
    return mb


@router.patch("/mailboxes/{mailbox_id}", response_model=MailboxConfigResponse)
async def update_mailbox(
    mailbox_id: int,
    body: MailboxConfigUpdate,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_admin_or_manager),
):
    mb = await get_or_404(db, MailboxConfig, mailbox_id)

    for field, value in body.model_dump(exclude_unset=True).items():
        if field == "password" and value:
            value = encrypt(value)
        if field == "monitor_since" and value != mb.monitor_since:
            mb.imap_last_uid = None   # re-read from the new date
        setattr(mb, field, value)
    mb.updated_at = datetime.now(timezone.utc)

    await db.commit()
    await db.refresh(mb)
    logger.info(f"[mail-reporter] Mailbox updated: {mb.email}")
    return mb


@router.delete("/mailboxes/{mailbox_id}")
async def delete_mailbox(
    mailbox_id: int,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_admin_or_manager),
):
    mb = await get_or_404(db, MailboxConfig, mailbox_id)
    email = mb.email
    await db.delete(mb)
    await db.commit()
    logger.info(f"[mail-reporter] Mailbox deleted: {email}")
    return {"ok": True}


# ─── Test Connection ──────────────────────────────────────────────────

@router.post("/mailboxes/{mailbox_id}/test")
async def test_mailbox_connection(
    mailbox_id: int,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_admin_or_manager),
):
    mb = await get_or_404(db, MailboxConfig, mailbox_id)
    result = await asyncio.to_thread(_test_imap_connection, mb.email, decrypt(mb.password))
    return result


# ─── Email Log ───────────────────────────────────────────────────────

@router.get("/emails", response_model=list[EmailLogResponse])
async def list_email_logs(
    limit: int = 100,
    mailbox_id: Optional[int] = None,
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    query = select(EmailLog).order_by(desc(EmailLog.created_at)).limit(limit)
    if mailbox_id is not None:
        query = query.where(EmailLog.mailbox_id == mailbox_id)

    result = await db.execute(query)
    logs = result.scalars().all()

    # Comment counts in one query
    counts_result = await db.execute(
        select(EmailComment.email_id, func.count(EmailComment.id).label("cnt"))
        .group_by(EmailComment.email_id)
    )
    comment_counts = {row.email_id: row.cnt for row in counts_result}

    # Latest comment per email (for list previews) — chronological scan keeps the newest
    latest_result = await db.execute(
        select(EmailComment.email_id, EmailComment.username, EmailComment.text)
        .order_by(EmailComment.created_at)
    )
    latest_comments = {row.email_id: f"{row.username}: {row.text}" for row in latest_result}

    # Sent-reply counts (replied marker)
    reply_counts_result = await db.execute(
        select(EmailReply.email_id, func.count(EmailReply.id).label("cnt"))
        .where(EmailReply.status == "sent")
        .group_by(EmailReply.email_id)
    )
    reply_counts = {row.email_id: row.cnt for row in reply_counts_result}

    # Attach mailbox_email for display
    mailbox_cache: dict[int, str] = {}
    out = []
    for log in logs:
        if log.mailbox_id not in mailbox_cache:
            mb = await db.get(MailboxConfig, log.mailbox_id)
            mailbox_cache[log.mailbox_id] = mb.email if mb else "deleted"
        data = EmailLogResponse.model_validate(log)
        data.mailbox_email = mailbox_cache[log.mailbox_id]
        data.comment_count = comment_counts.get(log.id, 0)
        data.last_comment = latest_comments.get(log.id)
        data.reply_count = reply_counts.get(log.id, 0)
        out.append(data)
    return out


@router.get(
    "/replies",
    response_model=list[EmailReplyResponse],
    summary="List recent outbound replies (Sent view)",
)
async def list_all_replies(
    limit: int = Query(default=100, ge=1, le=300),
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    result = await db.execute(
        select(EmailReply).order_by(desc(EmailReply.created_at)).limit(limit)
    )
    return result.scalars().all()


@router.get("/emails/{email_id}", response_model=EmailLogDetailResponse)
async def get_email_log(
    email_id: int,
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    log = await get_or_404(db, EmailLog, email_id)
    mb = await db.get(MailboxConfig, log.mailbox_id)
    count_result = await db.execute(
        select(func.count(EmailComment.id)).where(EmailComment.email_id == log.id)
    )
    data = EmailLogDetailResponse.model_validate(log)
    data.mailbox_email = mb.email if mb else "deleted"
    data.comment_count = count_result.scalar() or 0
    return data


@router.patch("/emails/{email_id}", response_model=EmailLogResponse)
async def update_email_log(
    email_id: int,
    body: EmailLogUpdate,
    db: AsyncSession = Depends(get_db),
    user=Depends(get_current_user),
):
    """Mark an email as solved / add a comment. Accessible to all authenticated users."""
    from datetime import datetime, timezone
    log = await get_or_404(db, EmailLog, email_id)

    updates = body.model_dump(exclude_unset=True)
    for field, value in updates.items():
        setattr(log, field, value)

    # Maintain solved_at based on status
    if "status" in updates:
        if updates["status"] == "solved":
            if not log.solved_at:
                log.solved_at = datetime.now(timezone.utc)
            # Credit whoever cleared it, for the per-agent home stats.
            log.solved_by = getattr(user, "username", None)
        else:
            log.solved_at = None
            log.solved_by = None

    await db.commit()
    await db.refresh(log)

    counts_result = await db.execute(
        select(func.count(EmailComment.id)).where(EmailComment.email_id == log.id)
    )
    comment_count = counts_result.scalar_one()

    mb = await db.get(MailboxConfig, log.mailbox_id)
    data = EmailLogResponse.model_validate(log)
    data.mailbox_email = mb.email if mb else "deleted"
    data.comment_count = comment_count
    return data


@router.patch("/emails/{email_id}/triage", response_model=EmailLogResponse)
async def set_triage_feedback(
    email_id: int,
    body: EmailTriageFeedback,
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    """Say what the AI triage should have decided. Stored as an example the
    model sees on later mail; null clears it."""
    log = await get_or_404(db, EmailLog, email_id)
    log.triage_feedback = body.feedback
    await db.commit()
    await db.refresh(log)
    mb = await db.get(MailboxConfig, log.mailbox_id)
    data = EmailLogResponse.model_validate(log)
    data.mailbox_email = mb.email if mb else "deleted"
    return data


@router.delete("/emails")
async def clear_email_logs(
    mailbox_id: Optional[int] = None,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_admin_or_manager),
):
    """Delete email logs (and dedup fingerprints). Emails will be re-processed on next poll."""
    if mailbox_id is not None:
        result = await db.execute(
            delete(EmailLog).where(EmailLog.mailbox_id == mailbox_id)
        )
    else:
        result = await db.execute(delete(EmailLog))
    await db.commit()
    deleted = result.rowcount
    logger.info(f"[mail-reporter] Cleared {deleted} email log entries")
    return {"deleted": deleted}


# ─── Manual Poll ─────────────────────────────────────────────────────

@router.post("/poll-now")
async def poll_now(background_tasks: BackgroundTasks, _=Depends(require_admin_or_manager)):
    """Trigger an immediate email check in the background."""
    background_tasks.add_task(check_all_mailboxes)
    return {"started": True, "message": "Poll triggered — check logs or refresh emails shortly"}


# ─── Routing Rules CRUD ───────────────────────────────────────────────

@router.get("/rules", response_model=list[MailRoutingRuleResponse])
async def list_rules(
    mailbox_id: Optional[int] = Query(None, description="Filter to rules for a specific mailbox (includes global rules)"),
    db: AsyncSession = Depends(get_db),
    _=Depends(require_admin_or_manager),
):
    """Return routing rules ordered by priority, then id.

    If mailbox_id is provided, returns built-in rules + rules scoped to that
    mailbox + global custom rules (mailbox_id IS NULL). Without mailbox_id,
    all rules are returned.
    """
    q = select(MailRoutingRule)
    if mailbox_id is not None:
        q = q.where(
            or_(
                MailRoutingRule.is_builtin == True,
                MailRoutingRule.mailbox_id == None,
                MailRoutingRule.mailbox_id == mailbox_id,
            )
        )
    q = q.order_by(MailRoutingRule.priority, MailRoutingRule.id)
    result = await db.execute(q)
    return result.scalars().all()


def _stored(updates: dict) -> dict:
    """Conditions and the notify list are lists on the wire, JSON text in the DB."""
    if "conditions" in updates:
        conditions = updates["conditions"]
        updates["conditions"] = json.dumps(conditions, ensure_ascii=False) if conditions else None
    if "notify_user_ids" in updates:
        ids = updates["notify_user_ids"]
        updates["notify_user_ids"] = json.dumps([str(i) for i in ids]) if ids else None
    return updates


@router.post("/rules", response_model=MailRoutingRuleResponse, status_code=201)
async def create_rule(
    body: MailRoutingRuleCreate,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_admin_or_manager),
):
    data = _stored(body.model_dump(mode="json"))
    # A second click on Save (or a resubmitted form) must not leave two copies
    # of the same rule — each shows up as its own category in the sidebar.
    same = (await db.execute(select(MailRoutingRule).where(
        MailRoutingRule.label == data.get("label"),
        MailRoutingRule.mailbox_id.is_(None) if data.get("mailbox_id") is None
        else MailRoutingRule.mailbox_id == data["mailbox_id"],
    ))).scalars().all()
    for r in same:
        if (r.name, r.conditions or [], r.match_type, r.match_values or "") == (
                data.get("name"), data.get("conditions") or [], data.get("match_type"), data.get("match_values") or ""):
            raise HTTPException(status_code=409, detail=f"This rule already exists: {r.name} → {r.label}")
    rule = MailRoutingRule(**data, is_builtin=False)
    db.add(rule)
    await db.commit()
    await db.refresh(rule)
    logger.info(f"[mail-reporter] Rule created: {rule.name}")
    return rule


@router.patch("/rules/{rule_id}", response_model=MailRoutingRuleResponse)
async def update_rule(
    rule_id: int,
    body: MailRoutingRuleUpdate,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_admin_or_manager),
):
    rule = await get_or_404(db, MailRoutingRule, rule_id)

    updates = _stored(body.model_dump(exclude_unset=True, mode="json"))

    # General built-in is a pure catch-all — match conditions don't apply to it.
    # All other built-in rules can have custom match_values to extend detection.
    if rule.is_builtin and rule.builtin_key == "general":
        forbidden = {"match_type", "match_values", "conditions", "match_mode", "priority"}
        blocked = forbidden & set(updates.keys())
        if blocked:
            raise HTTPException(
                status_code=400,
                detail=f"Cannot modify {', '.join(blocked)} on the General catch-all rule"
            )

    for field, value in updates.items():
        setattr(rule, field, value)
    rule.updated_at = datetime.now(timezone.utc)

    await db.commit()
    await db.refresh(rule)
    logger.info(f"[mail-reporter] Rule updated: {rule.name}")
    return rule


@router.post(
    "/rules/test",
    response_model=MailRuleTestResponse,
    summary="Try conditions against a sample email",
    description=(
        "Evaluates a rule's conditions without saving anything, returning the "
        "overall verdict plus the result of each condition in order — so a rule "
        "can be checked against a real subject/body before it goes live."
    ),
)
async def test_rule(
    body: MailRuleTestRequest,
    _=Depends(require_admin_or_manager),
):
    from app.services.mail_rules import evaluate

    conditions = [c.model_dump() for c in body.conditions]
    per_condition = [
        evaluate([c], "all", subject=body.subject, body=body.body,
                 sender=body.sender, recipient=body.recipient)
        for c in conditions
    ]
    return MailRuleTestResponse(
        matched=evaluate(conditions, body.match_mode, subject=body.subject, body=body.body,
                         sender=body.sender, recipient=body.recipient),
        results=per_condition,
    )


@router.post("/rules/{rule_id}/apply")
async def apply_rule(
    rule_id: int,
    dry_run: bool = Query(default=True),
    db: AsyncSession = Depends(get_db),
    _=Depends(require_admin_or_manager),
):
    """Put already-received mail under this rule (see apply_rule_to_existing).
    `dry_run=true` (the default) only counts; the form asks before applying."""
    rule = await get_or_404(db, MailRoutingRule, rule_id)
    return await apply_rule_to_existing(db, rule, dry_run=dry_run)


@router.delete("/rules/{rule_id}")
async def delete_rule(
    rule_id: int,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_admin_or_manager),
):
    rule = await get_or_404(db, MailRoutingRule, rule_id)
    if rule.is_builtin and rule.builtin_key == "general":
        raise HTTPException(status_code=400, detail="Cannot delete the General catch-all rule")

    name = rule.name
    await db.delete(rule)
    await db.commit()
    logger.info(f"[mail-reporter] Rule deleted: {name}")
    return {"ok": True}


# ─── Email Comments ───────────────────────────────────────────────────

@router.get("/emails/{email_id}/comments", response_model=list[EmailCommentResponse])
async def list_comments(
    email_id: int,
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    result = await db.execute(
        select(EmailComment)
        .where(EmailComment.email_id == email_id)
        .order_by(EmailComment.created_at)
    )
    return result.scalars().all()


@router.post("/emails/{email_id}/comments", response_model=EmailCommentResponse, status_code=201)
async def add_comment(
    email_id: int,
    body: EmailCommentCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    log = await get_or_404(db, EmailLog, email_id)
    comment = EmailComment(
        email_id=email_id,
        user_id=current_user.id,
        username=current_user.display_name or current_user.username,
        text=body.text,
    )
    db.add(comment)
    await db.commit()
    await db.refresh(comment)
    return comment


@router.patch("/emails/{email_id}/comments/{comment_id}", response_model=EmailCommentResponse)
async def edit_comment(
    email_id: int,
    comment_id: int,
    body: EmailCommentCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Edit a comment — only its author may edit."""
    comment = await get_or_404(db, EmailComment, comment_id)
    if comment.email_id != email_id:
        raise HTTPException(status_code=404, detail="Comment not found")
    if comment.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Only the author can edit this comment")
    comment.text = body.text
    comment.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(comment)
    return comment


@router.delete("/emails/{email_id}/comments/{comment_id}", status_code=204)
async def delete_comment(
    email_id: int,
    comment_id: int,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin_or_manager),
):
    """Delete a comment — admins only."""
    comment = await get_or_404(db, EmailComment, comment_id)
    if comment.email_id != email_id:
        raise HTTPException(status_code=404, detail="Comment not found")
    await db.delete(comment)
    await db.commit()
    logger.info("[mail] admin %s deleted comment %s on email %s", admin.username, comment_id, email_id)


# ─── Outbound replies (SMTP) ─────────────────────────────────────────

@router.get("/emails/{email_id}/replies", response_model=list[EmailReplyResponse])
async def list_replies(
    email_id: int,
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    result = await db.execute(
        select(EmailReply).where(EmailReply.email_id == email_id).order_by(EmailReply.created_at)
    )
    return result.scalars().all()


@router.post(
    "/emails/{email_id}/reply",
    response_model=EmailReplyResponse,
    status_code=201,
    summary="Send an SMTP reply to the original sender",
    description=(
        "Sends 'Re: <subject>' back to the email's sender, from the mailbox that received it "
        "(reusing its stored credentials via the configured SMTP server). The sent reply is "
        "logged and shown in the email's activity thread."
    ),
)
async def reply_to_email(
    email_id: int,
    payload: EmailReplyCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    log = await get_or_404(db, EmailLog, email_id)
    mailbox = await db.get(MailboxConfig, log.mailbox_id)
    if not mailbox:
        raise HTTPException(status_code=409, detail="The mailbox for this email no longer exists")

    to_addr = extract_address(log.sender)
    if not to_addr:
        raise HTTPException(status_code=422, detail=f"Cannot parse a recipient address from sender {log.sender!r}")

    subject = log.subject or ""
    if not subject.lower().startswith("re:"):
        subject = f"Re: {subject}".strip()

    reply = EmailReply(
        email_id=email_id,
        user_id=current_user.id,
        username=current_user.display_name or current_user.username,
        to_addr=to_addr,
        subject=subject[:500],
        body=payload.body,
    )
    try:
        await send_reply(mailbox, to_addr, subject, payload.body, in_reply_to=log.message_id)
        reply.status = "sent"
    except SmtpError as exc:
        reply.status = "failed"
        reply.error = str(exc)[:1000]
        db.add(reply)
        await db.commit()
        raise HTTPException(status_code=502, detail=str(exc))

    db.add(reply)
    await db.commit()
    await db.refresh(reply)
    return reply
