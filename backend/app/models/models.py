"""Database models — expanded with groups, shift config, telegram chats, user profiles."""
import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    Column, String, Boolean, DateTime, Integer, BigInteger, ForeignKey,
    Text, Enum as SAEnum, Date, Time, UniqueConstraint, Table, Float, Uuid, Index,
    func,
)
from sqlalchemy.orm import relationship
from app.core.database import Base
import enum


def utcnow():
    return datetime.now(timezone.utc)


def _enum(cls, **kw):
    return SAEnum(cls, values_callable=lambda obj: [e.value for e in obj], **kw)


# ─── Enums ───────────────────────────────────────────────

class UserRole(str, enum.Enum):
    ADMIN = "admin"
    MANAGER = "manager"
    ENGINEER = "engineer"
    HR = "hr"

class ShiftType(str, enum.Enum):
    DAY = "day"
    NIGHT = "night"
    OFFICE = "office"

class WorkLocation(str, enum.Enum):
    ONSITE = "onsite"
    REMOTE = "remote"

class RotationMode(str, enum.Enum):
    SEQUENCE = "sequence"  # one engineer per applicable day, cycling through user_ids in order
    TEAM = "team"          # every listed engineer assigned together on every applicable day

class TimeOffStatus(str, enum.Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"

class TimeOffType(str, enum.Enum):
    DAY_OFF = "day_off"
    VACATION = "vacation"
    SICK_LEAVE = "sick_leave"

class ReminderStatus(str, enum.Enum):
    ACTIVE = "active"
    FIRED = "fired"
    CANCELLED = "cancelled"

class TelegramChatType(str, enum.Enum):
    PERSONAL = "personal"
    GROUP = "group"
    CHANNEL = "channel"

# ─── Association Tables ──────────────────────────────────

user_groups = Table(
    "user_groups", Base.metadata,
    Column("user_id", Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("group_id", Uuid(as_uuid=True), ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True),
)


# ─── Groups ──────────────────────────────────────────────

class Group(Base):
    __tablename__ = "groups"

    id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(100), unique=True, nullable=False)
    description = Column(Text, nullable=True)
    color = Column(String(7), default="#6366f1")
    created_at = Column(DateTime(timezone=True), default=utcnow)

    members = relationship("User", secondary=user_groups, back_populates="groups")


# ─── Users ───────────────────────────────────────────────

class User(Base):
    __tablename__ = "users"

    id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    username = Column(String(50), unique=True, nullable=False, index=True)
    display_name = Column(String(100), nullable=False)
    email = Column(String(255), unique=True, nullable=True)
    hashed_password = Column(String(255), nullable=False)
    role = Column(_enum(UserRole), default=UserRole.ENGINEER, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)

    # Profile customization
    avatar_url = Column(String(500), nullable=True)
    name_color = Column(String(7), default="#2563eb")

    # OTP
    otp_secret = Column(String(32), nullable=True)
    otp_enabled = Column(Boolean, default=False, nullable=False)

    # Telegram — personal
    telegram_chat_id = Column(String(50), nullable=True)
    telegram_username = Column(String(100), nullable=True)
    telegram_link_code = Column(String(20), nullable=True)
    telegram_notify_shifts = Column(Boolean, default=True)
    telegram_notify_reminders = Column(Boolean, default=True)

    # Keycloak SSO
    sso_subject = Column(String(255), unique=True, nullable=True, index=True)  # Keycloak 'sub' claim
    sso_refresh_token_encrypted = Column(Text, nullable=True)  # Fernet-encrypted (app/core/encryption.py)

    # Timezone (IANA, e.g. "Europe/Moscow")
    timezone = Column(String(50), default="UTC", nullable=False)

    # Schedule rules
    min_shift_gap_days = Column(Integer, default=2)
    max_shifts_per_week = Column(Integer, default=3)

    # Availability pattern: JSON like {"cycle_days": 4, "work_days": [2,3,4], "blocked_weekdays": []}
    # cycle_days=4 means a repeating 4-day cycle
    # work_days=[2,3,4] means days 2,3,4 of the cycle are available (1-indexed)
    # So "works 24h then 3 days available" = cycle_days:4, work_days:[2,3,4]
    # blocked_weekdays: list of 0-6 (Mon=0) the person can NEVER work
    # If null, person is available every day (default)
    availability_pattern = Column(Text, nullable=True)  # JSON string
    availability_anchor_date = Column(Date, nullable=True)  # cycle starts from this date

    # Allowed shift types: JSON list like ["day", "night"] — null means all types allowed
    allowed_shift_types = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    groups = relationship("Group", secondary=user_groups, back_populates="members")
    shifts = relationship("Shift", back_populates="user", passive_deletes=True)
    time_off_requests = relationship("TimeOffRequest", back_populates="user", passive_deletes=True)
    blocked_dates = relationship("UserBlockedDate", back_populates="user", passive_deletes=True)
    reminders = relationship("Reminder", back_populates="user", passive_deletes=True)


# ─── Shift Configuration ────────────────────────────────

class ShiftConfig(Base):
    __tablename__ = "shift_configs"

    id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    shift_type = Column(_enum(ShiftType), unique=True, nullable=False)
    label = Column(String(50), nullable=False)
    duration_hours = Column(Float, nullable=False, default=12)
    default_start_time = Column(Time, nullable=True)
    default_end_time = Column(Time, nullable=True)
    color = Column(String(7), default="#3b82f6")
    emoji = Column(String(4), default="☀️")
    requires_location = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


# ─── Schedule ────────────────────────────────────────────

class Shift(Base):
    __tablename__ = "shifts"
    __table_args__ = (
        UniqueConstraint("user_id", "date", "shift_type", name="uq_user_date_type"),
        Index("ix_shifts_date", "date"),
        Index("ix_shifts_user_id", "user_id"),
    )

    id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    date = Column(Date, nullable=False)
    shift_type = Column(_enum(ShiftType), nullable=False)
    start_time = Column(Time, nullable=True)
    end_time = Column(Time, nullable=True)
    location = Column(_enum(WorkLocation), nullable=True)
    notes = Column(Text, nullable=True)
    is_published = Column(Boolean, default=False)
    pending_delete = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)

    user = relationship("User", back_populates="shifts")


class TimeOffRequest(Base):
    __tablename__ = "time_off_requests"

    id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    off_type = Column(_enum(TimeOffType), nullable=False)
    status = Column(_enum(TimeOffStatus), default=TimeOffStatus.PENDING, nullable=False)
    comment = Column(Text, nullable=True)
    admin_comment = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    user = relationship("User", back_populates="time_off_requests")


class UserBlockedDate(Base):
    """Admin-defined date ranges where an engineer cannot be assigned shifts (e.g. external commitments)."""
    __tablename__ = "user_blocked_dates"
    __table_args__ = (
        Index("ix_user_blocked_dates_user_id", "user_id"),
    )

    id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    reason = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)

    user = relationship("User", back_populates="blocked_dates")


class ShiftRotation(Base):
    """A recurring assignment pattern for a shift type — e.g. a fixed 4-person night
    cycle, or a static weekday-only team (like an office pair). `generate_schedule`
    consults active rotations before falling back to load-balanced random assignment,
    so a rotation once defined replaces the manual re-creation of the same cadence
    week after week."""
    __tablename__ = "shift_rotations"

    id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    shift_type = Column(_enum(ShiftType), nullable=False)
    label = Column(String(100), nullable=True)
    mode = Column(_enum(RotationMode), nullable=False, default=RotationMode.SEQUENCE)
    user_ids = Column(Text, nullable=False)  # JSON list of user UUID strings, in rotation order
    anchor_date = Column(Date, nullable=False)  # cycle position 0 for SEQUENCE mode
    weekdays = Column(Text, nullable=True)  # JSON list of ints 0=Mon..6=Sun; null = every day
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# ─── Reminders ───────────────────────────────────────────

class Reminder(Base):
    __tablename__ = "reminders"
    __table_args__ = (
        Index("ix_reminders_remind_at", "remind_at"),
        Index("ix_reminders_user_id", "user_id"),
    )

    id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    remind_at = Column(DateTime(timezone=True), nullable=False)
    status = Column(_enum(ReminderStatus), default=ReminderStatus.ACTIVE, nullable=False)
    is_recurring = Column(Boolean, default=False)
    recurrence_minutes = Column(Integer, nullable=True)
    notify_telegram = Column(Boolean, default=True)
    notify_in_app = Column(Boolean, default=True)
    telegram_target = Column(String(10), default="personal")  # none | personal | groups | both
    created_at = Column(DateTime(timezone=True), default=utcnow)
    fired_at = Column(DateTime(timezone=True), nullable=True)

    user = relationship("User", back_populates="reminders")


# ─── Notifications ───────────────────────────────────────

class Notification(Base):
    __tablename__ = "notifications"

    id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    title = Column(String(255), nullable=False)
    message = Column(Text, nullable=False)
    is_read = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)


# ─── Activity Log ────────────────────────────────────────

class ActivityLog(Base):
    __tablename__ = "activity_logs"

    id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    username = Column(String(50), nullable=True)   # denormalized — survives user deletion
    action = Column(String(100), nullable=False, index=True)
    details = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, index=True)


# ─── Telegram Chats ──────────────────────────────────────

class TelegramChat(Base):
    __tablename__ = "telegram_chats"

    id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    chat_id = Column(String(50), unique=True, nullable=False)
    name = Column(String(200), nullable=False)
    chat_type = Column(_enum(TelegramChatType), nullable=False, default=TelegramChatType.GROUP)
    topic_id = Column(String(50), nullable=True)  # Forum topic ID inside groups
    is_active = Column(Boolean, default=True)

    notify_day_shift_start = Column(Boolean, default=False)
    notify_night_shift_start = Column(Boolean, default=False)
    notify_office_roster = Column(Boolean, default=False)
    notify_reminders = Column(Boolean, default=False)
    notify_general = Column(Boolean, default=True)

    created_at = Column(DateTime(timezone=True), default=utcnow)


# ─── Mail Reporter ────────────────────────────────────────

class MailboxConfig(Base):
    __tablename__ = "mailbox_configs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    password = Column(String(500), nullable=False)
    subject_filter = Column(String(200), default="NONE", nullable=False)
    telegram_target = Column(String(200), default="", nullable=False)
    enabled = Column(Boolean, default=True, nullable=False)
    monitor_since = Column(Date, nullable=True)  # None = use today at first poll

    # Runtime status (updated after each poll)
    last_poll_at = Column(DateTime(timezone=True), nullable=True)
    last_error = Column(Text, nullable=True)
    consecutive_failures = Column(Integer, default=0, nullable=False)
    # IMAP UID cursor: polls fetch only messages above it (reset when the
    # server's UIDVALIDITY changes or monitor_since is edited)
    imap_uidvalidity = Column(BigInteger, nullable=True)
    imap_last_uid = Column(BigInteger, nullable=True)

    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    logs = relationship("EmailLog", back_populates="mailbox", cascade="all, delete-orphan")


class ShiftNotificationLog(Base):
    """Tracks which (date, shift_type) notifications have already been sent."""
    __tablename__ = "shift_notification_logs"
    __table_args__ = (UniqueConstraint("date", "shift_type"),)

    id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    date = Column(Date, nullable=False)
    shift_type = Column(_enum(ShiftType), nullable=False)
    sent_at = Column(DateTime(timezone=True), default=utcnow)


class MailRoutingRule(Base):
    """Configurable routing rules for the mail reporter.

    Built-in rules (is_builtin=True) are seeded automatically and cannot be deleted.
    They control display config (label, color, hashtag, mentions) for hardcoded categories.
    User rules are checked first (by priority), then built-in classification runs as fallback.
    """
    __tablename__ = "mail_routing_rules"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False)
    is_builtin = Column(Boolean, default=False, nullable=False)
    builtin_key = Column(String(50), nullable=True, unique=True)  # matches classify_email() output

    # Match conditions — only used for non-builtin rules.
    # Legacy single-field form, still honoured when `conditions` is empty:
    match_type = Column(String(20), nullable=True)   # keyword | subject_keyword | sender | sender_domain
    match_values = Column(Text, nullable=True)        # comma-separated values to match
    # Condition-list form: JSON [{"field": "subject", "op": "contains", "value": "счёт"}, ...]
    # field: subject | body | sender | recipient | any    op: contains | not_contains
    #        | starts_with | ends_with | equals | regex
    conditions = Column(Text, nullable=True)
    match_mode = Column(String(4), default="all", nullable=False)   # all | any

    # Display config — editable for all rules including built-ins
    label = Column(String(100), nullable=False)        # e.g. "🔴 Adobe"
    color = Column(String(7), default="#6b7280")       # hex color for badge
    hashtag = Column(String(200), nullable=True)       # e.g. "#adobe"
    mention_users = Column(String(200), nullable=True) # e.g. "@alice @itsupport"
    include_body = Column(Boolean, default=True)
    # Portal users to DM when this rule matches — JSON list of user ids. Each
    # needs a linked Telegram account (User.telegram_chat_id) to receive one.
    notify_user_ids = Column(Text, nullable=True)

    # Optional Telegram target override (empty = use mailbox target)
    telegram_target = Column(String(200), nullable=True)

    # Optional mailbox scope — NULL means applies to ALL mailboxes
    mailbox_id = Column(Integer, ForeignKey("mailbox_configs.id", ondelete="SET NULL"), nullable=True)

    # Control
    priority = Column(Integer, default=10)  # lower = checked first (user rules only)
    enabled = Column(Boolean, default=True)

    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class EmailComment(Base):
    __tablename__ = "email_comments"

    id = Column(Integer, primary_key=True, autoincrement=True)
    email_id = Column(Integer, ForeignKey("email_logs.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    username = Column(String(100), nullable=False)  # denormalised — survives user deletion
    text = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), nullable=True)  # set only when edited

    email_log = relationship("EmailLog", back_populates="comments")


class EmailLog(Base):
    __tablename__ = "email_logs"
    __table_args__ = (
        Index("ix_email_logs_mailbox_id", "mailbox_id"),
        Index("ix_email_logs_created_at", "created_at"),
        Index("ix_email_logs_status", "status"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    mailbox_id = Column(Integer, ForeignKey("mailbox_configs.id", ondelete="CASCADE"), nullable=False)
    fingerprint = Column(String(24), unique=True, nullable=False, index=True)
    subject = Column(String(500), nullable=True)
    sender = Column(String(500), nullable=True)
    category = Column(String(50), nullable=False)   # builtin_key or user rule name
    rule_id = Column(Integer, ForeignKey("mail_routing_rules.id", ondelete="SET NULL"), nullable=True)
    body = Column(Text, nullable=True)
    telegram_sent = Column(Boolean, default=False, nullable=False)
    telegram_target_used = Column(String(200), nullable=True)
    extracted_code = Column(String(20), nullable=True)  # adobe codes only
    skip_reason = Column(String(100), nullable=True)    # None=processed, 'filter', 'no_target', 'error'
    received_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    status = Column(String(20), default="unchecked", nullable=False)  # unchecked | solved | on_pause | blocked
    solver_comment = Column(Text, nullable=True)
    solved_at = Column(DateTime(timezone=True), nullable=True)
    solved_by = Column(String(100), nullable=True)   # username that marked it solved — powers per-agent stats
    message_id = Column(String(500), nullable=True)  # RFC 5322 Message-ID — enables In-Reply-To threading
    # AI triage (services/mail_triage.py): urgent | digest | noise | code; NULL =
    # not triaged (triage off, or the model failed and the mail went out as before)
    triage = Column(String(10), nullable=True)
    triage_topic = Column(String(20), nullable=True)
    triage_summary = Column(Text, nullable=True)
    triage_action = Column(Text, nullable=True)
    triage_feedback = Column(String(10), nullable=True)   # what a person said it should have been
    digested_at = Column(DateTime(timezone=True), nullable=True)

    mailbox = relationship("MailboxConfig", back_populates="logs")
    comments = relationship("EmailComment", back_populates="email_log",
                            cascade="all, delete-orphan",
                            order_by="EmailComment.created_at")


class EmailReply(Base):
    """Outbound SMTP reply sent from the portal for an ingested email."""
    __tablename__ = "email_replies"
    __table_args__ = (Index("ix_email_replies_email_id", "email_id"),)

    id         = Column(Integer, primary_key=True, autoincrement=True)
    email_id   = Column(Integer, ForeignKey("email_logs.id", ondelete="CASCADE"), nullable=False)
    user_id    = Column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    username   = Column(String(100), nullable=True)
    to_addr    = Column(String(500), nullable=False)
    subject    = Column(String(500), nullable=False)
    body       = Column(Text, nullable=False)
    status     = Column(String(20), default="sent", nullable=False)  # sent | failed
    error      = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


# ─── Telegram Templates ───────────────────────────────────

class TelegramTemplate(Base):
    __tablename__ = "telegram_templates"

    id          = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name        = Column(String(100), unique=True, nullable=False)
    description = Column(Text, nullable=True)
    chat_id     = Column(String(50), nullable=False)
    topic_id    = Column(Integer, nullable=True)
    created_at  = Column(DateTime(timezone=True), default=utcnow)
    updated_at  = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# ─── Runbooks ─────────────────────────────────────────────

class Runbook(Base):
    __tablename__ = "runbooks"

    id          = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    slug        = Column(String(20), unique=True, nullable=False)   # rb-001
    title       = Column(String(200), nullable=False)
    category    = Column(String(50), nullable=False, default="general")
    tags        = Column(Text, nullable=True)                        # JSON list of strings
    when_to_use = Column(Text, nullable=True)
    owner_id    = Column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    run_count   = Column(Integer, default=0, nullable=False)
    created_at  = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_at  = Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())

    owner = relationship("User", foreign_keys=[owner_id])
    steps = relationship("RunbookStep", back_populates="runbook",
                         cascade="all, delete-orphan",
                         order_by="RunbookStep.order")


class RunbookStep(Base):
    __tablename__ = "runbook_steps"

    id            = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    runbook_id    = Column(Uuid(as_uuid=True), ForeignKey("runbooks.id", ondelete="CASCADE"), nullable=False)
    order         = Column(Integer, nullable=False)
    title         = Column(String(200), nullable=False)
    description   = Column(Text, nullable=True)
    code_block    = Column(Text, nullable=True)
    code_language = Column(String(20), nullable=True)   # shell, sql, python, ini, yaml, …

    runbook = relationship("Runbook", back_populates="steps")


# ─── Zammad Ticket Events ──────────────────────────────────

class ZammadEvent(Base):
    __tablename__ = "zammad_events"
    __table_args__ = (
        Index("ix_zammad_events_received_at", "received_at"),
        Index("ix_zammad_events_event_type", "event_type"),
        Index("ix_zammad_events_ticket_id", "ticket_id"),
    )

    id             = Column(Integer, primary_key=True, autoincrement=True)
    event_type     = Column(String(50), nullable=False)   # ticket_opened | ticket_assigned | comment_added | ticket_closed | ticket_paused | ticket_status_changed | ticket_sync
    ticket_id      = Column(Integer, nullable=True, index=True)
    ticket_number  = Column(String(20), nullable=True)
    ticket_title   = Column(String(500), nullable=True)
    ticket_state   = Column(String(50), nullable=True)
    ticket_group   = Column(String(100), nullable=True)
    ticket_priority= Column(String(50), nullable=True)
    assignee       = Column(String(150), nullable=True)
    customer       = Column(String(255), nullable=True)
    article_body   = Column(Text, nullable=True)          # populated for comment_added
    payload        = Column(Text, nullable=False)          # raw JSON from Zammad
    received_at    = Column(DateTime(timezone=True), default=utcnow, nullable=False)


# ─── Zammad Tickets (current state, derived from events + sync) ─────────────
# ZammadEvent is the append-only audit timeline; ZammadTicket is the current
# state of each ticket (one row per Zammad ticket id, upserted on every event
# and on every periodic sync). ZammadComment is the deduped comment thread.

class ZammadTicket(Base):
    __tablename__ = "zammad_tickets"
    __table_args__ = (
        Index("ix_zammad_tickets_state", "state"),
        Index("ix_zammad_tickets_last_event_at", "last_event_at"),
    )

    id                = Column(Integer, primary_key=True, autoincrement=False)  # Zammad ticket id
    number            = Column(String(20), nullable=True)
    title             = Column(String(500), nullable=True)
    state             = Column(String(50), nullable=True)
    group_name        = Column(String(100), nullable=True)
    priority          = Column(String(50), nullable=True)
    assignee          = Column(String(150), nullable=True)
    customer          = Column(String(255), nullable=True)
    request_type      = Column(String(150), nullable=True)  # cleaned custom field, e.g. "Email" from "IT::Request Type::Email"
    description       = Column(Text, nullable=True)          # Zammad custom 'description' field
    article_count     = Column(Integer, nullable=True)
    last_comment      = Column(Text, nullable=True)
    last_event_type   = Column(String(50), nullable=True)
    zammad_created_at = Column(DateTime(timezone=True), nullable=True)
    zammad_updated_at = Column(DateTime(timezone=True), nullable=True)
    state_changed_at  = Column(DateTime(timezone=True), nullable=True)  # when the ticket entered its current state (time-in-status)
    open_alert_level  = Column(Integer, default=0, nullable=False)       # Telegram open-overdue escalation steps sent (0/1/2/3)
    last_event_at     = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    created_at        = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at        = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class GrafanaAlert(Base):
    """Grafana alert state, one row per alert fingerprint (upserted on webhook)."""
    __tablename__ = "grafana_alerts"
    __table_args__ = (
        UniqueConstraint("fingerprint", name="uq_grafana_alerts_fingerprint"),
        Index("ix_grafana_alerts_status", "status"),
        Index("ix_grafana_alerts_updated_at", "updated_at"),
    )

    id            = Column(Integer, primary_key=True, autoincrement=True)
    fingerprint   = Column(String(64), nullable=False)
    status        = Column(String(20), nullable=False, default="firing")  # firing | resolved
    alertname     = Column(String(200), nullable=True)
    severity      = Column(String(50), nullable=True)
    summary       = Column(Text, nullable=True)
    labels        = Column(Text, nullable=True)          # raw labels JSON
    generator_url = Column(String(500), nullable=True)
    fire_count    = Column(Integer, default=1, nullable=False)
    starts_at     = Column(DateTime(timezone=True), nullable=True)
    ends_at       = Column(DateTime(timezone=True), nullable=True)
    received_at   = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at    = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class ServiceProbe(Base):
    """Current blackbox-exporter state for one probed target.

    Fed by Prometheus `remote_write` (see api/status.py) — one row per
    `instance` label, overwritten on every push. This is deliberately
    state-only: history stays in Prometheus, the portal just renders "now".
    """
    __tablename__ = "service_probes"
    __table_args__ = (
        UniqueConstraint("instance", name="uq_service_probes_instance"),
        Index("ix_service_probes_sample_at", "sample_at"),
    )

    id             = Column(Integer, primary_key=True, autoincrement=True)
    instance       = Column(String(500), nullable=False)   # probed URL/target
    job            = Column(String(200), nullable=True)
    labels         = Column(Text, nullable=True)           # identity labels JSON (grouping is derived from these)
    up             = Column(Boolean, nullable=True)        # probe_success
    http_status    = Column(Integer, nullable=True)        # probe_http_status_code
    ssl_ok         = Column(Boolean, nullable=True)        # probe_http_ssl
    tls_version    = Column(String(20), nullable=True)     # probe_tls_version_info{version=...}
    ssl_expiry_at  = Column(DateTime(timezone=True), nullable=True)  # probe_ssl_earliest_cert_expiry
    probe_duration = Column(Float, nullable=True)          # probe_duration_seconds
    dns_lookup     = Column(Float, nullable=True)          # probe_dns_lookup_time_seconds
    ip_protocol    = Column(String(10), nullable=True)     # probe_ip_protocol (4/6)
    sample_at      = Column(DateTime(timezone=True), nullable=True)  # newest sample timestamp seen
    state_changed_at = Column(DateTime(timezone=True), nullable=True)  # when up last flipped — drives "down for 20m"
    updated_at     = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class ZammadComment(Base):
    __tablename__ = "zammad_comments"
    __table_args__ = (
        UniqueConstraint("article_id", name="uq_zammad_comments_article_id"),
        Index("ix_zammad_comments_ticket_id", "ticket_id"),
    )

    id                = Column(Integer, primary_key=True, autoincrement=True)
    article_id        = Column(Integer, nullable=True)   # Zammad article id — dedup key
    ticket_id         = Column(Integer, nullable=False, index=True)
    author            = Column(String(255), nullable=True)
    sender            = Column(String(50), nullable=True)   # Customer | Agent | System
    body              = Column(Text, nullable=True)
    internal          = Column(Boolean, default=False)
    portal_only       = Column(Boolean, default=False, nullable=False)  # true = website-only note, never sent to Zammad
    user_id           = Column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)  # author of portal-only notes
    zammad_created_at = Column(DateTime(timezone=True), nullable=True)
    created_at        = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at        = Column(DateTime(timezone=True), nullable=True)  # set only when edited



class MailboxBackupJob(Base):
    """One run of the backup tool: an employee's mailbox (IMAP → tar.zst → S3)
    or personal Yandex Disk (→ its own tar.zst), per `kind`.

    A mailbox password, if given, is used in memory for the duration of the job
    and is NEVER stored. Progress fields are updated live while the job runs;
    for disk jobs messages_* count files.
    """
    __tablename__ = "mailbox_backup_jobs"

    id             = Column(Integer, primary_key=True, autoincrement=True)
    email          = Column(String(320), nullable=False, index=True)
    kind           = Column(String(10), nullable=False, default="mail", server_default="mail")  # mail|disk
    requested_by   = Column(String(100), nullable=False)  # denormalised username
    status         = Column(String(20), nullable=False, default="queued")  # queued|running|success|failed|canceled
    phase          = Column(String(30), nullable=True)    # connecting|listing|fetching|archiving|uploading|verifying|mbox
    folders_total  = Column(Integer, nullable=True)
    folders_done   = Column(Integer, nullable=True)
    messages_total = Column(Integer, nullable=True)
    messages_done  = Column(Integer, nullable=True)
    current_folder = Column(String(255), nullable=True)
    archive_size   = Column(BigInteger, nullable=True)
    sha256         = Column(String(64), nullable=True)
    s3_url         = Column(String(1000), nullable=True)
    mbox_count     = Column(Integer, nullable=True)
    skipped        = Column(Integer, nullable=True)   # disk: files Yandex could not serve (list in S3)
    # Yandex 360 account handling once all of this employee's jobs in the batch end:
    # "block" = block only if every job succeeded; "restore" = it was blocked before
    # the backup unblocked it — block again whatever happens. account_result says what was done.
    account_action = Column(String(10), nullable=True)
    account_result = Column(String(300), nullable=True)
    error          = Column(Text, nullable=True)
    created_at     = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    started_at     = Column(DateTime(timezone=True), nullable=True)
    finished_at    = Column(DateTime(timezone=True), nullable=True)


class AppSetting(Base):
    """Admin-configurable runtime settings that override the env-var defaults
    in app/core/config.py. Key-value so new settings never need a migration —
    see app/core/settings_registry.py for the list of recognized keys and
    app/core/dynamic_settings.py for how the effective value is resolved.
    """
    __tablename__ = "app_settings"

    key        = Column(String(100), primary_key=True)   # e.g. "MAIL_POLL_INTERVAL"
    value      = Column(Text, nullable=True)              # plaintext, or Fernet ciphertext if is_secret
    is_secret  = Column(Boolean, default=False, nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())
    updated_by = Column(String(100), nullable=True)        # username


# ─── Subscriptions & Purchases ───────────────────────────
# What the IT office pays for: recurring subscriptions/licenses, who sits on
# their seats, and the payment log. Replaces Wallos + the purchase spreadsheet.
# Money is stored as the vendor's amount + currency AND the AED actually
# charged (the bank converts at its own rate); USD is derived from AED via the
# fixed peg, see services/purchases_service.py.

class Department(Base):
    """A budget — who pays. Seeded from the AD OUs; editable in the portal."""
    __tablename__ = "purchase_departments"

    id         = Column(Integer, primary_key=True, autoincrement=True)
    name       = Column(String(100), nullable=False, unique=True)
    is_active  = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class PaymentCard(Base):
    """A card the office pays with. Label + last 4 digits only — never a full PAN."""
    __tablename__ = "payment_cards"

    id         = Column(Integer, primary_key=True, autoincrement=True)
    label      = Column(String(100), nullable=False)
    last4      = Column(String(4), nullable=True)
    holder     = Column(String(100), nullable=True)
    notes      = Column(Text, nullable=True)
    is_active  = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class PurchaseCategory(Base):
    """What a payment is for (internet, work software, hardware…). Editable in
    Finances → Settings; `key` is what subscriptions and payments store."""
    __tablename__ = "purchase_categories"

    key       = Column(String(30), primary_key=True)
    name      = Column(String(100), nullable=False)
    name_ru   = Column(String(100), nullable=True)
    sort      = Column(Integer, nullable=False, default=0)
    is_active = Column(Boolean, default=True, nullable=False)


class Vendor(Base):
    """Who we pay: one Etisalat with five lines, one Proxmox with thirteen keys.
    `aliases` (JSON list) = other spellings and the legal names printed on
    invoices ("RealtimeBoard Inc. dba Miro") — invoice matching reads them."""
    __tablename__ = "purchase_vendors"

    id         = Column(Integer, primary_key=True, autoincrement=True)
    name       = Column(String(200), nullable=False, unique=True)
    aliases    = Column(Text, nullable=True)
    category   = Column(String(30), nullable=True)      # default for its new subscriptions/payments
    website    = Column(String(1000), nullable=True)
    notes      = Column(Text, nullable=True)
    is_active  = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class Subscription(Base):
    """One recurring thing we pay for (a license, a plan, a phone line)."""
    __tablename__ = "subscriptions"

    id                 = Column(Integer, primary_key=True, autoincrement=True)
    vendor             = Column(String(200), nullable=False)   # display name, kept in sync with vendor_id
    vendor_id          = Column(Integer, ForeignKey("purchase_vendors.id", ondelete="SET NULL"), nullable=True, index=True)
    product            = Column(String(300), nullable=True)
    category           = Column(String(30), nullable=False, default="saas")  # purchase_categories.key
    seller             = Column(String(200), nullable=True)   # legal entity on the invoice (reseller)
    owner_user_ids     = Column(Text, nullable=True)          # JSON list of portal user UUIDs — who administers it
    budget_id          = Column(Integer, ForeignKey("purchase_departments.id", ondelete="SET NULL"), nullable=True)
    account_email      = Column(String(320), nullable=True)
    billing_url        = Column(String(1000), nullable=True)
    reference          = Column(String(300), nullable=True)   # contract / account no. / serial
    payment_method     = Column(String(20), nullable=False, default="card")  # card|bank_transfer|paypal|other
    card_id            = Column(Integer, ForeignKey("payment_cards.id", ondelete="SET NULL"), nullable=True)
    cycle_months       = Column(Integer, nullable=False, default=1)
    price              = Column(Float, nullable=False, default=0)
    currency           = Column(String(3), nullable=False, default="AED")
    seats_total        = Column(Integer, nullable=True)
    next_renewal       = Column(Date, nullable=True, index=True)
    auto_renew         = Column(Boolean, nullable=False, default=True)
    status             = Column(String(20), nullable=False, default="active")  # active|cancelled
    cancelled_on       = Column(Date, nullable=True)
    notify_days_before = Column(Integer, nullable=True)       # NULL = default by cycle
    reminded_for       = Column(Date, nullable=True)          # renewal date the last reminder was sent for
    notes              = Column(Text, nullable=True)
    import_ref         = Column(String(50), nullable=True, unique=True)  # e.g. "wallos:16" — idempotent import
    created_at         = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at         = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    budget = relationship("Department", lazy="joined")
    card   = relationship("PaymentCard", lazy="joined")
    seats  = relationship("SubscriptionSeat", back_populates="subscription",
                          cascade="all, delete-orphan", lazy="selectin",
                          order_by="SubscriptionSeat.person_name")


class SubscriptionSeat(Base):
    """A person sitting on one seat of a subscription. The person is a NetBox
    contact when possible (so offboarding finds it); contractors outside NetBox
    are a free-text name. Name/email/department are cached from NetBox at
    assignment time so lists don't need a NetBox round trip."""
    __tablename__ = "subscription_seats"

    id                = Column(Integer, primary_key=True, autoincrement=True)
    subscription_id   = Column(Integer, ForeignKey("subscriptions.id", ondelete="CASCADE"), nullable=False, index=True)
    netbox_contact_id = Column(Integer, nullable=True, index=True)
    person_name       = Column(String(200), nullable=False)
    person_email      = Column(String(320), nullable=True)
    person_department = Column(String(100), nullable=True)
    login             = Column(String(320), nullable=True)    # account the seat is issued to, when not the email
    assigned_on       = Column(Date, nullable=True)
    notes             = Column(Text, nullable=True)
    created_at        = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    subscription = relationship("Subscription", back_populates="seats")


class PurchasePayment(Base):
    """One money-out event. Recurring ones are generated from a Subscription as
    `unconfirmed` when the renewal date passes and confirmed by a human with the
    real AED amount; one-off purchases are entered by hand."""
    __tablename__ = "purchase_payments"

    id              = Column(Integer, primary_key=True, autoincrement=True)
    subscription_id = Column(Integer, ForeignKey("subscriptions.id", ondelete="SET NULL"), nullable=True, index=True)
    paid_on         = Column(Date, nullable=False, index=True)
    vendor          = Column(String(200), nullable=False)
    vendor_id       = Column(Integer, ForeignKey("purchase_vendors.id", ondelete="SET NULL"), nullable=True, index=True)
    description     = Column(String(500), nullable=True)
    category        = Column(String(30), nullable=False, default="other")   # purchase_categories.key
    budget_id       = Column(Integer, ForeignKey("purchase_departments.id", ondelete="SET NULL"), nullable=True)
    payment_method  = Column(String(20), nullable=False, default="card")
    card_id         = Column(Integer, ForeignKey("payment_cards.id", ondelete="SET NULL"), nullable=True)
    amount          = Column(Float, nullable=False)
    currency        = Column(String(3), nullable=False, default="AED")
    amount_aed      = Column(Float, nullable=False)
    period_start    = Column(Date, nullable=True)
    period_end      = Column(Date, nullable=True)
    invoice_no      = Column(String(100), nullable=True)
    invoice_file    = Column(String(300), nullable=True)      # filename under data/invoices/
    netbox_device_ids = Column(Text, nullable=True)           # JSON list — devices this invoice bought (intake)
    status          = Column(String(20), nullable=False, default="confirmed")  # confirmed|unconfirmed
    notes           = Column(Text, nullable=True)
    import_ref      = Column(String(50), nullable=True, unique=True)
    created_by      = Column(String(100), nullable=True)
    created_at      = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at      = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    budget = relationship("Department", lazy="joined")
    card   = relationship("PaymentCard", lazy="joined")


class HandoverRecord(Base):
    """A handover recorded in NetBox, tracked until the signed copy comes back.

    NetBox holds the truth (the contact assignments and both documents); this
    row only remembers which assignments belong to one piece of paper, so the
    signed scan can replace the generated draft on all of them at once.

    Incomplete = `assignment_ids` is empty: the employee or the signer was not
    known yet. NetBox requires both on an assignment, so nobody holds the
    devices there until the details are filled in."""
    __tablename__ = "handover_records"

    id                  = Column(Integer, primary_key=True, autoincrement=True)
    employee_contact_id = Column(Integer, nullable=True, index=True)
    employee_name       = Column(String(200), nullable=False)   # '' = not known yet
    handover_date       = Column(Date, nullable=False)
    devices             = Column(Text, nullable=False)       # JSON [{id, label, asset_tag, serial}]
    assignment_ids      = Column(Text, nullable=False)       # JSON list of NetBox contact-assignment ids
    form                = Column(Text, nullable=True)        # JSON HandoverForm — what was typed, to refill the form
    draft_attachment_id = Column(Integer, nullable=True)
    draft_url           = Column(String(1000), nullable=True)
    signed_attachment_id = Column(Integer, nullable=True)
    signed_url          = Column(String(1000), nullable=True)
    status              = Column(String(20), nullable=False, default="pending")  # pending|signed
    created_by          = Column(String(100), nullable=True)
    signed_uploaded_by  = Column(String(100), nullable=True)
    created_at          = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    signed_at           = Column(DateTime(timezone=True), nullable=True)


class DisposalRecord(Base):
    """One Asset Disposal Form (Accounting's PDF) for one NetBox device.

    The number is Department_Year_NNNN, sequential per department, restarting
    every year. Writing the form sets the device's NetBox status to `failed`
    (fixed assets are never deleted from NetBox); `prev_status` lets a form
    cancelled before signing put it back. The PDF is rebuilt from `form` on
    every download; the signed scan goes to NetBox, bound to the device."""
    __tablename__ = "disposal_records"
    __table_args__ = (UniqueConstraint("dept", "year", "seq", name="uq_disposal_number"),)

    id                   = Column(Integer, primary_key=True, autoincrement=True)
    ref_no               = Column(String(30), nullable=False, unique=True)
    dept                 = Column(String(4), nullable=False)
    year                 = Column(Integer, nullable=False)
    seq                  = Column(Integer, nullable=False)
    netbox_device_id     = Column(Integer, nullable=False, index=True)
    device               = Column(Text, nullable=False)       # JSON {id, label, asset_tag, serial}
    form                 = Column(Text, nullable=False)       # JSON DisposalForm — what the PDF is filled with
    prev_status          = Column(String(30), nullable=True)
    status               = Column(String(20), nullable=False, default="pending")  # pending|signed
    signed_attachment_id = Column(Integer, nullable=True)
    signed_url           = Column(String(1000), nullable=True)
    signed_uploaded_by   = Column(String(100), nullable=True)
    signed_at            = Column(DateTime(timezone=True), nullable=True)
    created_by           = Column(String(100), nullable=True)
    created_at           = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class OfficeMapArea(Base):
    """One floor plan on the Inventory → Map tab (e.g. the main office, the new wing).

    Geometry only: walls, zone outlines and zone captions are drawing, not
    inventory, so they live here. What sits where is NetBox's business — map
    items point at NetBox locations/racks and the devices are read live."""
    __tablename__ = "office_map_areas"

    id         = Column(Integer, primary_key=True, autoincrement=True)
    slug       = Column(String(50), nullable=False, unique=True)
    name       = Column(String(100), nullable=False)
    sort       = Column(Integer, nullable=False, default=0)
    width      = Column(Integer, nullable=False)              # plan units (Miro board units)
    height     = Column(Integer, nullable=False)
    walls      = Column(Text, nullable=False, default="[]")  # JSON [[x, y, w, h], ...]
    labels     = Column(Text, nullable=False, default="[]")  # JSON [{text, x, y}]  (x, y = centre)
    zones      = Column(Text, nullable=False, default="[]")  # JSON [{x, y, w, h}]  rounded outlines
    zone_titles = Column(Text, nullable=False, default="{}")  # JSON {zone: title shown} — renamed on the map
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    items = relationship("OfficeMapItem", back_populates="area", cascade="all, delete-orphan")


class OfficeMapItem(Base):
    """A clickable thing on a plan: a desk, room or rack, normally bound to a NetBox
    location (and, for a rack, the NetBox rack too). Unbound = drawn on the plan
    but not matched to NetBox yet."""
    __tablename__ = "office_map_items"

    id                 = Column(Integer, primary_key=True, autoincrement=True)
    area_id            = Column(Integer, ForeignKey("office_map_areas.id", ondelete="CASCADE"), nullable=False, index=True)
    kind               = Column(String(20), nullable=False)        # desk | room | rack
    label              = Column(String(100), nullable=True)        # shown when unbound; NetBox name wins otherwise
    zone               = Column(String(100), nullable=True)        # desk group ("Legal", "MCR") — one card in the Seats view
    netbox_location_id = Column(Integer, nullable=True, unique=True)
    netbox_rack_id     = Column(Integer, nullable=True)
    x                  = Column(Float, nullable=False)
    y                  = Column(Float, nullable=False)
    w                  = Column(Float, nullable=False)
    h                  = Column(Float, nullable=False)
    note               = Column(String(300), nullable=True)
    # Place in its group's grid on the map, once someone has moved it there;
    # NULL = worked out from x/y (the board's rows and columns).
    grid_row           = Column(Integer, nullable=True)
    grid_col           = Column(Integer, nullable=True)
    updated_at         = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    area = relationship("OfficeMapArea", back_populates="items")


class OfficeMapChange(Base):
    """A change made on the map: proposed first, applied only once an admin or
    manager approves it — then it is the change log. Kinds:
      layout       — desks placed in a group's grid (portal only);
      device_move  — a device's NetBox location;
      bind         — a map item tied to an existing NetBox location (portal only);
      create_location — a new NetBox location, then the item tied to it;
      rename_zone  — the title a group shows on the map (portal only);
      rename_location — a NetBox location's name.
    `payload` holds both sides ({before, after, ...}) so a change can be undone."""
    __tablename__ = "office_map_changes"

    id          = Column(Integer, primary_key=True, autoincrement=True)
    kind        = Column(String(30), nullable=False)
    area_id     = Column(Integer, ForeignKey("office_map_areas.id", ondelete="SET NULL"), nullable=True)
    payload     = Column(Text, nullable=False)
    status      = Column(String(20), nullable=False, default="pending", index=True)   # pending|applied|rejected|failed
    error       = Column(String(500), nullable=True)
    revert_of   = Column(Integer, nullable=True)
    proposed_by = Column(String(100), nullable=False)
    proposed_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    decided_by  = Column(String(100), nullable=True)
    decided_at  = Column(DateTime(timezone=True), nullable=True)
