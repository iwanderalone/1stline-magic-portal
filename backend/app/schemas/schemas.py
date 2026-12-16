"""Pydantic schemas — expanded."""
import json as _json
from pydantic import BaseModel, ConfigDict, Field, model_validator, field_validator
from datetime import date, time, datetime
from typing import Annotated, Optional, Any, Literal
from uuid import UUID
from app.models.models import (
    UserRole, ShiftType, WorkLocation, TimeOffStatus,
    TimeOffType, ReminderStatus, TelegramChatType, RotationMode,
)



class BaseOrmModel(BaseModel):
    """Base class for all SQLAlchemy ORM response schemas."""
    model_config = ConfigDict(from_attributes=True)


# ─── Auth ────────────────────────────────────────────────

class LoginRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=50)
    password: str = Field(..., min_length=6)

class OTPVerifyRequest(BaseModel):
    temp_token: Optional[str] = None
    otp_code: str = Field(..., min_length=6, max_length=6)

class OTPSetupResponse(BaseModel):
    qr_svg_base64: str
    secret: str
    message: str = "Scan QR code with your authenticator app"

class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: "UserResponse"

class RefreshRequest(BaseModel):
    refresh_token: str

class SsoExchangeRequest(BaseModel):
    ticket: str


# ─── Groups ──────────────────────────────────────────────

class GroupCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    description: Optional[str] = None
    color: str = Field(default="#6366f1", pattern=r"^#[0-9a-fA-F]{6}$")

class GroupResponse(BaseOrmModel):
    id: UUID
    name: str
    description: Optional[str]
    color: str
    member_ids: list[UUID] = []
    created_at: datetime


# ─── Users ───────────────────────────────────────────────

class AvailabilityPattern(BaseModel):
    """Defines a repeating work/off cycle for users with external schedules."""
    cycle_days: int = Field(..., ge=2, le=30, description="Total days in one cycle")
    work_days: list[int] = Field(..., description="Which days of the cycle are available (1-indexed)")
    blocked_weekdays: list[int] = Field(default=[], description="Weekdays never available (0=Mon, 6=Sun)")

class UserCreate(BaseModel):
    username: str = Field(..., min_length=2, max_length=50)
    display_name: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., min_length=8)
    email: Optional[str] = None
    role: UserRole = UserRole.ENGINEER
    telegram_username: Optional[str] = None
    timezone: str = Field(default="UTC", max_length=50)
    min_shift_gap_days: int = Field(default=2, ge=0, le=7)
    max_shifts_per_week: int = Field(default=3, ge=1, le=7)
    group_ids: Optional[list[UUID]] = None
    availability_pattern: Optional[AvailabilityPattern] = None
    availability_anchor_date: Optional[date] = None
    allowed_shift_types: Optional[list[str]] = None  # None = all types allowed

class UserUpdate(BaseModel):
    display_name: Optional[str] = None
    email: Optional[str] = None
    telegram_username: Optional[str] = None
    timezone: Optional[str] = Field(default=None, max_length=50)
    min_shift_gap_days: Optional[int] = Field(default=None, ge=0, le=7)
    max_shifts_per_week: Optional[int] = Field(default=None, ge=1, le=7)
    is_active: Optional[bool] = None
    role: Optional[UserRole] = None
    group_ids: Optional[list[UUID]] = None
    availability_pattern: Optional[AvailabilityPattern] = None
    availability_anchor_date: Optional[date] = None
    allowed_shift_types: Optional[list[str]] = None

class AdminResetPassword(BaseModel):
    new_password: str = Field(..., min_length=8)

class ProfileUpdate(BaseModel):
    """User self-service profile update."""
    display_name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    name_color: Optional[str] = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    avatar_url: Optional[str] = None
    email: Optional[str] = Field(default=None, max_length=255)
    timezone: Optional[str] = Field(default=None, max_length=50)
    telegram_username: Optional[str] = None
    telegram_notify_shifts: Optional[bool] = None
    telegram_notify_reminders: Optional[bool] = None

class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str = Field(..., min_length=8)

class PublicUserResponse(BaseOrmModel):
    """Safe subset of user data returned to non-admin users (e.g. embedded in shifts)."""
    id: UUID
    display_name: str
    role: UserRole
    is_active: bool = True
    avatar_url: Optional[str] = None
    name_color: Optional[str] = None
    timezone: Optional[str] = None
    group_ids: list[UUID] = []
    created_at: datetime

    @model_validator(mode='after')
    def apply_defaults(self) -> 'PublicUserResponse':
        if self.name_color is None:
            self.name_color = "#2563eb"
        if self.timezone is None:
            self.timezone = "UTC"
        return self


class UserResponse(BaseOrmModel):
    id: UUID
    username: str
    display_name: str
    email: Optional[str] = None
    role: UserRole
    is_active: bool = True
    otp_enabled: bool = False
    avatar_url: Optional[str] = None
    name_color: Optional[str] = None
    timezone: Optional[str] = None
    telegram_username: Optional[str] = None
    telegram_chat_id: Optional[str] = None
    telegram_notify_shifts: Optional[bool] = None
    telegram_notify_reminders: Optional[bool] = None
    sso_subject: Optional[str] = None
    min_shift_gap_days: int = 2
    max_shifts_per_week: int = 3
    availability_pattern: Optional[AvailabilityPattern] = None
    availability_anchor_date: Optional[date] = None
    allowed_shift_types: Optional[list[str]] = None
    group_ids: list[UUID] = []
    created_at: datetime

    @field_validator('availability_pattern', 'allowed_shift_types', mode='before')
    @classmethod
    def _parse_json_text(cls, v: object) -> object:
        if isinstance(v, str):
            try:
                return _json.loads(v)
            except Exception:
                return None
        return v

    @model_validator(mode='after')
    def apply_defaults(self) -> 'UserResponse':
        if self.name_color is None:
            self.name_color = "#2563eb"
        if self.timezone is None:
            self.timezone = "UTC"
        if self.telegram_notify_shifts is None:
            self.telegram_notify_shifts = True
        if self.telegram_notify_reminders is None:
            self.telegram_notify_reminders = True
        return self


# ─── Shift Config ────────────────────────────────────────

class ShiftConfigUpdate(BaseModel):
    label: Optional[str] = None
    duration_hours: Optional[float] = None
    default_start_time: Optional[time] = None
    default_end_time: Optional[time] = None
    color: Optional[str] = None
    emoji: Optional[str] = None
    requires_location: Optional[bool] = None
    is_active: Optional[bool] = None

class ShiftConfigResponse(BaseOrmModel):
    id: UUID
    shift_type: ShiftType
    label: str
    duration_hours: float
    default_start_time: Optional[time]
    default_end_time: Optional[time]
    color: str
    emoji: str
    requires_location: bool
    is_active: bool


# ─── Schedule ────────────────────────────────────────────

class ShiftCreate(BaseModel):
    user_id: UUID
    date: date
    shift_type: ShiftType
    start_time: Optional[time] = None
    end_time: Optional[time] = None
    location: Optional[WorkLocation] = None
    notes: Optional[str] = None

class ShiftResponse(BaseOrmModel):
    id: UUID
    user_id: UUID
    date: date
    shift_type: ShiftType
    start_time: Optional[time]
    end_time: Optional[time]
    location: Optional[WorkLocation]
    notes: Optional[str]
    is_published: bool
    pending_delete: bool = False
    user: Optional[PublicUserResponse] = None

class ShiftUpdate(BaseModel):
    shift_type: Optional[ShiftType] = None
    location: Optional[WorkLocation] = None
    start_time: Optional[time] = None
    end_time: Optional[time] = None
    notes: Optional[str] = None
    is_published: Optional[bool] = None
    pending_delete: Optional[bool] = None

class ScheduleGenerateRequest(BaseModel):
    start_date: date
    end_date: date
    shift_types: list[ShiftType] = [ShiftType.DAY, ShiftType.NIGHT]
    user_ids: Optional[list[UUID]] = None

class ScheduleCopyWeekRequest(BaseModel):
    """Clone published shifts from a source range into a target range as drafts,
    offsetting each shift's date by the same number of days. Used for shift types
    that repeat a known cadence week over week (e.g. a fixed office pair)."""
    source_start_date: date
    target_start_date: date
    days: int = Field(default=7, ge=1, le=31)
    shift_types: Optional[list[ShiftType]] = None  # None = all types

class TimeOffCreate(BaseModel):
    start_date: date
    end_date: date
    off_type: TimeOffType
    comment: Optional[str] = None

class TimeOffResponse(BaseOrmModel):
    id: UUID
    user_id: UUID
    start_date: date
    end_date: date
    off_type: TimeOffType
    status: TimeOffStatus
    comment: Optional[str]
    admin_comment: Optional[str]
    created_at: datetime
    user: Optional[UserResponse] = None

class TimeOffReviewRequest(BaseModel):
    status: TimeOffStatus
    admin_comment: Optional[str] = None


class UserBlockedDateCreate(BaseModel):
    user_id: UUID
    start_date: date
    end_date: date
    reason: Optional[str] = Field(default=None, max_length=255)


class UserBlockedDateResponse(BaseOrmModel):
    id: UUID
    user_id: UUID
    start_date: date
    end_date: date
    reason: Optional[str] = None
    created_at: datetime


class ShiftRotationCreate(BaseModel):
    shift_type: ShiftType
    label: Optional[str] = Field(default=None, max_length=100)
    mode: RotationMode = RotationMode.SEQUENCE
    user_ids: list[UUID] = Field(..., min_length=1, max_length=50)
    anchor_date: date
    weekdays: Optional[list[int]] = Field(default=None, max_length=7)  # 0=Mon..6=Sun
    is_active: bool = True

    @field_validator('weekdays')
    @classmethod
    def _validate_weekdays(cls, v):
        if v is not None and any(d < 0 or d > 6 for d in v):
            raise ValueError('weekdays must be 0 (Mon) through 6 (Sun)')
        return v

class ShiftRotationUpdate(BaseModel):
    label: Optional[str] = Field(default=None, max_length=100)
    mode: Optional[RotationMode] = None
    user_ids: Optional[list[UUID]] = Field(default=None, min_length=1, max_length=50)
    anchor_date: Optional[date] = None
    weekdays: Optional[list[int]] = Field(default=None, max_length=7)
    is_active: Optional[bool] = None

class ShiftRotationResponse(BaseOrmModel):
    id: UUID
    shift_type: ShiftType
    label: Optional[str] = None
    mode: RotationMode
    user_ids: list[UUID] = []
    anchor_date: date
    weekdays: Optional[list[int]] = None
    is_active: bool
    created_at: datetime
    updated_at: datetime

    @field_validator('user_ids', 'weekdays', mode='before')
    @classmethod
    def _parse_json_text(cls, v: object) -> object:
        if isinstance(v, str):
            try:
                return _json.loads(v)
            except Exception:
                return None
        return v


# ─── Reminders ───────────────────────────────────────────

class ReminderCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = None
    remind_at: datetime
    is_recurring: bool = False
    recurrence_minutes: Optional[int] = Field(default=None, ge=5)
    notify_telegram: bool = True
    notify_in_app: bool = True
    telegram_target: str = "personal"  # none | personal | groups | both

class ReminderUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    remind_at: Optional[datetime] = None
    status: Optional[ReminderStatus] = None

class ReminderResponse(BaseOrmModel):
    id: UUID
    user_id: UUID
    title: str
    description: Optional[str]
    remind_at: datetime
    status: ReminderStatus
    is_recurring: bool
    recurrence_minutes: Optional[int]
    notify_telegram: bool
    notify_in_app: bool
    telegram_target: str = "personal"
    created_at: datetime
    fired_at: Optional[datetime]


# ─── Notifications ───────────────────────────────────────

class NotificationResponse(BaseOrmModel):
    id: UUID
    title: str
    message: str
    is_read: bool
    created_at: datetime


# ─── Activity Logs ───────────────────────────────────────

class ActivityLogResponse(BaseOrmModel):
    id: UUID
    user_id: Optional[UUID]
    username: Optional[str]
    action: str
    details: Optional[str]
    created_at: datetime


# ─── Telegram Chats ──────────────────────────────────────

class TelegramChatCreate(BaseModel):
    chat_id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1, max_length=200)
    chat_type: TelegramChatType = TelegramChatType.GROUP
    topic_id: Optional[str] = None
    notify_day_shift_start: bool = False
    notify_night_shift_start: bool = False
    notify_office_roster: bool = False
    notify_reminders: bool = False
    notify_general: bool = True

class TelegramChatUpdate(BaseModel):
    name: Optional[str] = None
    topic_id: Optional[str] = None
    is_active: Optional[bool] = None
    notify_day_shift_start: Optional[bool] = None
    notify_night_shift_start: Optional[bool] = None
    notify_office_roster: Optional[bool] = None
    notify_reminders: Optional[bool] = None
    notify_general: Optional[bool] = None

class TelegramChatResponse(BaseOrmModel):
    id: UUID
    chat_id: str
    name: str
    chat_type: TelegramChatType
    topic_id: Optional[str]
    is_active: bool
    notify_day_shift_start: bool
    notify_night_shift_start: bool
    notify_office_roster: bool
    notify_reminders: bool
    notify_general: bool
    created_at: datetime


# ─── Mail Reporter ────────────────────────────────────────

class MailboxConfigCreate(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=1, max_length=500)
    subject_filter: str = Field(default="NONE", max_length=200)
    telegram_target: str = Field(default="", max_length=200)
    enabled: bool = True
    monitor_since: Optional[date] = None

class MailboxConfigUpdate(BaseModel):
    email: Optional[str] = Field(default=None, max_length=255)
    password: Optional[str] = Field(default=None, max_length=500)
    subject_filter: Optional[str] = Field(default=None, max_length=200)
    telegram_target: Optional[str] = Field(default=None, max_length=200)
    enabled: Optional[bool] = None
    monitor_since: Optional[date] = None

class EmailLogUpdate(BaseModel):
    solver_comment: Optional[str] = Field(default=None, max_length=1000)
    status: Optional[str] = Field(default=None, pattern="^(unchecked|solved|on_pause|blocked)$")

class MailboxConfigResponse(BaseOrmModel):
    id: int
    email: str
    subject_filter: str
    telegram_target: str
    enabled: bool
    monitor_since: Optional[date]
    last_poll_at: Optional[datetime]
    last_error: Optional[str]
    consecutive_failures: int
    created_at: datetime

class EmailCommentCreate(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)

class EmailCommentResponse(BaseOrmModel):
    id: int
    email_id: int
    user_id: Optional[UUID] = None
    username: str
    text: str
    created_at: datetime
    updated_at: Optional[datetime] = None

class EmailReplyCreate(BaseModel):
    body: str = Field(..., min_length=1, max_length=20000)

class EmailReplyResponse(BaseOrmModel):
    id: int
    email_id: int
    username: Optional[str]
    to_addr: str
    subject: str
    body: str
    status: str
    error: Optional[str]
    created_at: datetime

class EmailLogResponse(BaseOrmModel):
    id: int
    mailbox_id: int
    mailbox_email: Optional[str] = None  # populated in router
    fingerprint: str
    subject: Optional[str]
    sender: Optional[str]
    category: str
    rule_id: Optional[int] = None
    telegram_sent: bool
    telegram_target_used: Optional[str]
    extracted_code: Optional[str]
    skip_reason: Optional[str]
    received_at: Optional[datetime]
    created_at: datetime
    status: str = "unchecked"
    solver_comment: Optional[str] = None
    solved_at: Optional[datetime] = None
    solved_by: Optional[str] = None
    comment_count: int = 0
    last_comment: Optional[str] = None   # "username: text" preview of the newest comment
    reply_count: int = 0                 # sent SMTP replies (replied marker)
    triage: Optional[str] = None         # urgent | digest | noise | code (AI triage)
    triage_topic: Optional[str] = None
    triage_summary: Optional[str] = None
    triage_action: Optional[str] = None
    triage_feedback: Optional[str] = None

class EmailTriageFeedback(BaseModel):
    feedback: Optional[Literal["urgent", "digest", "noise"]] = None

class EmailLogDetailResponse(EmailLogResponse):
    body: Optional[str] = None


# ─── Mail Routing Rules ───────────────────────────────────

class MailRuleCondition(BaseModel):
    """One clause of a routing rule: "subject contains счёт"."""
    field: Literal["subject", "body", "sender", "recipient", "any"] = "any"
    op: Literal["contains", "not_contains", "starts_with", "ends_with", "equals", "regex"] = "contains"
    value: str = Field(..., min_length=1, max_length=500)

    @field_validator("value")
    @classmethod
    def _valid_regex(cls, v: str, info) -> str:
        if (info.data or {}).get("op") == "regex":
            import re as _re
            try:
                _re.compile(v)
            except _re.error as exc:
                raise ValueError(f"invalid regular expression: {exc}")
        return v


class MailRoutingRuleCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    match_type: Optional[str] = Field(default=None, pattern="^(keyword|subject_keyword|sender|sender_domain)$")
    match_values: Optional[str] = Field(default=None, max_length=1000)
    conditions: Optional[list[MailRuleCondition]] = Field(default=None, max_length=20)
    match_mode: Literal["all", "any"] = "all"
    notify_user_ids: Optional[list[UUID]] = Field(default=None, max_length=50)
    label: str = Field(..., min_length=1, max_length=100)
    color: str = Field(default="#6b7280", pattern=r"^#[0-9a-fA-F]{6}$")
    hashtag: Optional[str] = Field(default=None, max_length=200)
    mention_users: Optional[str] = Field(default=None, max_length=200)
    include_body: bool = True
    telegram_target: Optional[str] = Field(default=None, max_length=200)
    priority: int = Field(default=10, ge=1, le=999)
    enabled: bool = True
    mailbox_id: Optional[int] = None  # None = applies to all mailboxes

    @model_validator(mode="after")
    def _needs_something_to_match_on(self) -> "MailRoutingRuleCreate":
        if not self.conditions and not (self.match_values or "").strip():
            raise ValueError("a rule needs either conditions or match_values")
        if self.match_values and not self.match_type:
            self.match_type = "keyword"
        return self


class MailRoutingRuleUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=100)
    match_type: Optional[str] = Field(default=None, pattern="^(keyword|subject_keyword|sender|sender_domain)$")
    match_values: Optional[str] = Field(default=None, max_length=1000)
    conditions: Optional[list[MailRuleCondition]] = Field(default=None, max_length=20)
    match_mode: Optional[Literal["all", "any"]] = None
    notify_user_ids: Optional[list[UUID]] = Field(default=None, max_length=50)
    label: Optional[str] = Field(default=None, max_length=100)
    color: Optional[str] = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    hashtag: Optional[str] = Field(default=None, max_length=200)
    mention_users: Optional[str] = Field(default=None, max_length=200)
    include_body: Optional[bool] = None
    telegram_target: Optional[str] = Field(default=None, max_length=200)
    priority: Optional[int] = Field(default=None, ge=1, le=999)
    enabled: Optional[bool] = None
    mailbox_id: Optional[int] = None  # None = applies to all mailboxes

class MailRoutingRuleResponse(BaseOrmModel):
    """Conditions and notify list are JSON text in the DB, lists on the wire."""
    id: int
    name: str
    is_builtin: bool
    builtin_key: Optional[str]
    match_type: Optional[str]
    match_values: Optional[str]
    conditions: list[MailRuleCondition] = []
    match_mode: str = "all"
    notify_user_ids: list[UUID] = []
    label: str

    @field_validator("conditions", "notify_user_ids", mode="before")
    @classmethod
    def _parse_json_list(cls, v: object) -> object:
        if v in (None, ""):
            return []
        if isinstance(v, str):
            try:
                parsed = _json.loads(v)
            except ValueError:
                return []
            return parsed if isinstance(parsed, list) else []
        return v
    color: str
    hashtag: Optional[str]
    mention_users: Optional[str]
    include_body: bool
    telegram_target: Optional[str]
    priority: int
    enabled: bool
    mailbox_id: Optional[int]
    created_at: datetime


# ─── Telegram Templates ──────────────────────────────────

class TelegramTemplateCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    description: Optional[str] = None
    chat_id: str = Field(..., min_length=1, max_length=50)
    topic_id: Optional[int] = Field(default=None, ge=1)

class TelegramTemplateUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=100)
    description: Optional[str] = None
    chat_id: Optional[str] = Field(default=None, max_length=50)
    topic_id: Optional[int] = None

class TelegramTemplateResponse(BaseOrmModel):
    id: UUID
    name: str
    description: Optional[str]
    chat_id: str
    topic_id: Optional[int]
    created_at: datetime
    updated_at: datetime


# ─── Runbooks ────────────────────────────────────────────

class RunbookStepCreate(BaseModel):
    order: int = Field(..., ge=1)
    title: str = Field(..., min_length=1, max_length=200)
    description: Optional[str] = None
    code_block: Optional[str] = None
    code_language: Optional[str] = Field(default=None, max_length=20)

class RunbookStepResponse(BaseOrmModel):
    id: UUID
    order: int
    title: str
    description: Optional[str]
    code_block: Optional[str]
    code_language: Optional[str]

class RunbookCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    category: str = Field(default="general", max_length=50)
    tags: Optional[list[str]] = None
    when_to_use: Optional[str] = None
    owner_id: Optional[UUID] = None
    steps: list[RunbookStepCreate] = []

class RunbookUpdate(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)
    category: Optional[str] = Field(default=None, max_length=50)
    tags: Optional[list[str]] = None
    when_to_use: Optional[str] = None
    owner_id: Optional[UUID] = None
    steps: Optional[list[RunbookStepCreate]] = None

class RunbookOwnerResponse(BaseOrmModel):
    id: UUID
    display_name: str
    username: str

class RunbookResponse(BaseOrmModel):
    id: UUID
    slug: str
    title: str
    category: str
    tags: Optional[list[str]] = None
    when_to_use: Optional[str]
    owner: Optional[RunbookOwnerResponse]
    run_count: int
    steps: list[RunbookStepResponse] = []
    created_at: datetime
    updated_at: datetime

    @field_validator("tags", mode="before")
    @classmethod
    def parse_tags(cls, v):
        if isinstance(v, str):
            import json
            try:
                return json.loads(v)
            except Exception:
                return []
        return v




# ─── Zammad ──────────────────────────────────────────────

ZammadEventType = Literal[
    "ticket_opened",
    "ticket_assigned",
    "comment_added",
    "ticket_closed",
    "ticket_paused",
    "ticket_status_changed",
    "ticket_sync",
]

class ZammadWebhookPayload(BaseModel):
    """
    Zammad webhook body. Configure one webhook trigger per event in Zammad
    and pass the event name as a query parameter:
      POST /api/tickets/webhook?event=ticket_opened
      POST /api/tickets/webhook?event=ticket_assigned
      POST /api/tickets/webhook?event=comment_added
      POST /api/tickets/webhook?event=ticket_closed
      POST /api/tickets/webhook?event=ticket_paused
      POST /api/tickets/webhook?event=ticket_status_changed
      POST /api/tickets/webhook?event=ticket_sync

    The event parameter may also be omitted; the backend will infer one
    or more supported event types from the Zammad payload.

    Zammad sends the full ticket object on every trigger. The `article`
    field is populated only for comment events.
    """
    ticket: Optional[dict[str, Any]] = None
    article: Optional[dict[str, Any]] = None

    model_config = ConfigDict(extra="allow")


class ZammadEventResponse(BaseOrmModel):
    id: int
    event_type: str
    ticket_id: Optional[int]
    ticket_number: Optional[str]
    ticket_title: Optional[str]
    ticket_state: Optional[str]
    ticket_group: Optional[str]
    ticket_priority: Optional[str]
    assignee: Optional[str]
    customer: Optional[str]
    article_body: Optional[str]
    payload: str
    received_at: datetime


class ZammadCommentResponse(BaseOrmModel):
    id: int
    article_id: Optional[int]
    ticket_id: int
    author: Optional[str]
    sender: Optional[str]
    body: Optional[str]
    internal: Optional[bool]
    portal_only: bool = False
    user_id: Optional[UUID] = None
    zammad_created_at: Optional[datetime]
    created_at: datetime
    updated_at: Optional[datetime] = None


class ZammadTicketResponse(BaseModel):
    """Current-state ticket for the board view."""
    id: int
    number: Optional[str]
    title: Optional[str]
    state: Optional[str]
    bucket: str
    group_name: Optional[str]
    priority: Optional[str]
    assignee: Optional[str]
    customer: Optional[str]
    request_type: Optional[str] = None
    description: Optional[str] = None
    article_count: Optional[int]
    last_comment: Optional[str]
    last_event_type: Optional[str]
    last_event_at: Optional[datetime]
    state_changed_at: Optional[datetime]
    zammad_created_at: Optional[datetime]
    zammad_updated_at: Optional[datetime]
    url: Optional[str]


class ZammadTicketDetail(ZammadTicketResponse):
    comments: list[ZammadCommentResponse] = []
    events: list[ZammadEventResponse] = []


class ZammadReplyCreate(BaseModel):
    """Portal-only internal note — stored on the website, never sent to Zammad."""
    body: str = Field(min_length=1, max_length=8000)


# ─── Grafana alerts ──────────────────────────────────────

class GrafanaAlertResponse(BaseOrmModel):
    id: int
    fingerprint: str
    status: str
    alertname: Optional[str]
    severity: Optional[str]
    summary: Optional[str]
    labels: Optional[str]
    generator_url: Optional[str]
    fire_count: int
    starts_at: Optional[datetime]
    ends_at: Optional[datetime]
    received_at: datetime
    updated_at: datetime



class MailRuleTestRequest(BaseModel):
    """Try a rule's conditions against a sample email before saving it."""
    conditions: list[MailRuleCondition] = Field(..., min_length=1, max_length=20)
    match_mode: Literal["all", "any"] = "all"
    subject: str = Field(default="", max_length=500)
    body: str = Field(default="", max_length=20000)
    sender: str = Field(default="", max_length=500)
    recipient: str = Field(default="", max_length=500)


class MailRuleTestResponse(BaseModel):
    matched: bool
    results: list[bool]   # per condition, in order



# ─── Tools: Mailbox Backup ───────────────────────────────

class MailboxBackupBatchStart(BaseModel):
    # Employee addresses (full, with the domain); resolved against the Yandex 360 directory.
    logins: list[str] = Field(..., min_length=1, max_length=50)
    mail: bool = True
    disk: bool = False
    block_after: bool = False   # block the Yandex 360 account once its backups succeed


class MailboxBackupJobResponse(BaseOrmModel):
    id: int
    email: str
    kind: str = "mail"
    org: str = "viory"          # Yandex 360 organisation, by the address's domain
    requested_by: str
    status: str
    phase: Optional[str] = None
    folders_total: Optional[int] = None
    folders_done: Optional[int] = None
    messages_total: Optional[int] = None
    messages_done: Optional[int] = None
    bytes_total: Optional[int] = None
    bytes_done: Optional[int] = None
    current_folder: Optional[str] = None
    archive_size: Optional[int] = None
    sha256: Optional[str] = None
    s3_url: Optional[str] = None
    mbox_count: Optional[int] = None
    skipped: Optional[int] = None
    account_action: Optional[str] = None
    account_result: Optional[str] = None
    error: Optional[str] = None
    created_at: datetime
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


class MailboxBackupJobsPage(BaseModel):
    items: list[MailboxBackupJobResponse]
    total: int
    failed: int = 0
    page: int
    page_size: int


# ─── Tools: Inventory (NetBox) ───────────────────────────
# Thin passthrough of NetBox device fields — not a full mirror of every
# NetBox attribute, only what the UI displays/edits.

class NetboxRef(BaseModel):
    # id is None for NetBox choice fields (e.g. status: {value, label} has no id),
    # populated for nested-serializer relations (device_type/role/site/etc).
    id: Optional[int] = None
    name: Optional[str] = None
    slug: Optional[str] = None
    display: Optional[str] = None


class NetboxAttachmentRef(BaseModel):
    id: Optional[int] = None
    name: Optional[str] = None
    file: Optional[str] = None


class NetboxProcurement(BaseModel):
    """The purchase record NetBox keeps on every device, in custom fields."""
    supplier: Optional[str] = None
    invoice_no: Optional[str] = None
    delivery_date: Optional[str] = None
    net_price: Optional[str] = None
    accounting: Optional[Any] = None
    invoice_attachment: Optional[NetboxAttachmentRef] = None
    kit_parent: Optional[NetboxRef] = None


class NetboxContact(BaseModel):
    id: int
    name: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    title: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    description: Optional[str] = None
    url: Optional[str] = None
    offboarded: bool = False  # AD sync marks leavers in comments


class NetboxContactsPage(BaseModel):
    items: list[NetboxContact]
    total: int
    page: int
    page_size: int


class NetboxAssignment(BaseModel):
    """How NetBox records possession: contact ← handover → object."""
    id: int
    contact: Optional[NetboxContact] = None
    role: Optional[NetboxRef] = None
    object_id: Optional[int] = None
    object_display: Optional[str] = None
    object_type: Optional[str] = None
    status: Optional[str] = None
    signed_by: Optional[NetboxRef] = None
    handover_attachment: Optional[NetboxAttachmentRef] = None


class NetboxDeviceSummary(BaseModel):
    id: int
    name: Optional[str] = None
    display: Optional[str] = None
    device_type: Optional[NetboxRef] = None
    role: Optional[NetboxRef] = None
    site: Optional[NetboxRef] = None
    status: Optional[NetboxRef] = None
    serial: Optional[str] = None
    asset_tag: Optional[str] = None
    primary_ip: Optional[dict] = None
    url: Optional[str] = None


class NetboxDeviceDetail(NetboxDeviceSummary):
    manufacturer: Optional[NetboxRef] = None
    platform: Optional[NetboxRef] = None
    location: Optional[NetboxRef] = None
    rack: Optional[NetboxRef] = None
    tenant: Optional[NetboxRef] = None
    comments: Optional[str] = None
    custom_fields: Optional[dict] = None
    procurement: Optional[NetboxProcurement] = None
    last_updated: Optional[str] = None


class NetboxDevicesPage(BaseModel):
    items: list[NetboxDeviceSummary]
    total: int
    page: int
    page_size: int


class NetboxDeviceCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    device_type: int
    role: int
    site: int
    status: str = "active"
    serial: Optional[str] = Field(None, max_length=50)
    asset_tag: Optional[str] = Field(None, max_length=50)
    comments: Optional[str] = None


class NetboxDeviceUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=64)
    device_type: Optional[int] = None
    role: Optional[int] = None
    site: Optional[int] = None
    status: Optional[str] = None
    serial: Optional[str] = Field(None, max_length=50)
    asset_tag: Optional[str] = Field(None, max_length=50)
    comments: Optional[str] = None


class NetboxLookupItem(BaseModel):
    id: int
    name: str
    slug: Optional[str] = None
    display: Optional[str] = None


# ─── Tools: Handover ──────────────────────────────────────

class HandoverDeviceLine(BaseModel):
    description: str = Field(..., min_length=1, max_length=300)
    quantity: int = Field(1, ge=1, le=999)
    serial_no: Optional[str] = Field(None, max_length=100)
    inventory_no: Optional[str] = Field(None, max_length=100)
    additional_info: Optional[str] = Field(None, max_length=300)
    accessories: Optional[str] = Field(None, max_length=300)


class HandoverRecord(BaseModel):
    """Generate a handover *and* write it into NetBox.

    `devices` are NetBox device ids — the document lines are derived from them,
    so the paper and the inventory cannot disagree. Anything about the person may
    be left out and filled in later: until both the employee and the signer are
    known no NetBox assignment is made. `record_id` completes such a record.
    """
    record_id: Optional[int] = None
    employee_contact_id: Optional[int] = None
    signed_by_contact_id: Optional[int] = None
    device_ids: list[int] = Field(..., min_length=1, max_length=50)
    position: str = Field("", max_length=200)
    date: date
    assignment_period: Optional[str] = Field(None, max_length=200)
    purpose: Optional[str] = Field(None, max_length=500)
    comments: Optional[str] = Field(None, max_length=1000)
    accessories: Optional[str] = Field(None, max_length=300)


class HandoverRecordResult(BaseModel):
    record_id: Optional[int] = None   # portal-side HandoverRecord, pending signature
    filename: str
    attachment_id: Optional[int] = None
    attachment_url: Optional[str] = None   # the file in NetBox — the canonical copy
    assignments: list[NetboxAssignment] = []
    skipped: list[str] = []      # devices already held by someone, with the holder named


class HandoverGenerate(BaseModel):
    # Blank prints as an empty cell, to be filled in by hand.
    employee_name: str = Field("", max_length=200)
    position: str = Field("", max_length=200)
    assignment_period: Optional[str] = Field(None, max_length=200)
    purpose: Optional[str] = Field(None, max_length=500)
    date: date
    devices: list[HandoverDeviceLine] = Field(..., min_length=1, max_length=50)
    comments: Optional[str] = Field(None, max_length=1000)


# ─── Admin Settings ─────────────────────────────────────────

class SettingFieldResponse(BaseModel):
    key: str
    category: str
    label: str
    type: str
    is_secret: bool
    requires_restart: bool = False
    section: Optional[str] = None   # sub-heading inside the category
    hint: Optional[str] = None
    source: str = "default"         # admin | env | default (secret and unset: "unset")
    value: Optional[str] = None     # only populated for non-secret fields
    is_set: Optional[bool] = None   # only populated for secret fields
    env_set: Optional[bool] = None  # secret fields: a value comes from the server environment


class SettingsUpdate(BaseModel):
    values: dict[str, Optional[str]] = Field(..., min_length=1)


# ─── Subscriptions & Purchases ───────────────────────────

# A purchase_categories.key — the API checks it exists (the list is editable).
_Category = Annotated[str, Field(min_length=1, max_length=30)]
_PayMethod = Literal["card", "bank_transfer", "paypal", "other"]


def _currency(v: Optional[str]) -> Optional[str]:
    if v is None:
        return v
    v = v.strip().upper()
    if len(v) != 3 or not v.isalpha():
        raise ValueError("currency must be a 3-letter code")
    return v


class DepartmentIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    is_active: bool = True


class DepartmentOut(BaseOrmModel):
    id: int
    name: str
    is_active: bool


class PaymentCardIn(BaseModel):
    label: str = Field(min_length=1, max_length=100)
    last4: Optional[str] = Field(default=None, max_length=4)
    holder: Optional[str] = Field(default=None, max_length=100)
    notes: Optional[str] = None
    is_active: bool = True

    @field_validator("last4")
    @classmethod
    def _last4(cls, v):
        # Four digits and nothing more: this field must never become a place
        # where someone pastes a full card number.
        if v in (None, ""):
            return None
        if not (len(v) == 4 and v.isdigit()):
            raise ValueError("last4 must be exactly 4 digits")
        return v


class PaymentCardOut(BaseOrmModel):
    id: int
    label: str
    last4: Optional[str] = None
    holder: Optional[str] = None
    notes: Optional[str] = None
    is_active: bool


class SeatIn(BaseModel):
    netbox_contact_id: Optional[int] = None
    person_name: str = Field(min_length=1, max_length=200)
    person_email: Optional[str] = Field(default=None, max_length=320)
    person_department: Optional[str] = Field(default=None, max_length=100)
    login: Optional[str] = Field(default=None, max_length=320)
    assigned_on: Optional[date] = None
    notes: Optional[str] = None


class SeatOut(BaseOrmModel):
    id: int
    subscription_id: int
    netbox_contact_id: Optional[int] = None
    person_name: str
    person_email: Optional[str] = None
    person_department: Optional[str] = None
    login: Optional[str] = None
    assigned_on: Optional[date] = None
    notes: Optional[str] = None


class PurchaseCategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    name_ru: Optional[str] = Field(default=None, max_length=100)
    sort: Optional[int] = None
    is_active: bool = True


class PurchaseCategoryOut(BaseOrmModel):
    key: str
    name: str
    name_ru: Optional[str] = None
    sort: int
    is_active: bool


class VendorIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    aliases: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(default_factory=list, max_length=30)
    category: Optional[_Category] = None
    website: Optional[str] = Field(default=None, max_length=1000)
    notes: Optional[str] = None
    is_active: bool = True


class VendorOut(BaseModel):
    id: int
    name: str
    aliases: list[str] = []
    category: Optional[str] = None
    website: Optional[str] = None
    notes: Optional[str] = None
    is_active: bool
    subscriptions: int = 0              # active ones
    payments: int = 0
    monthly_aed: float = 0              # run-rate of its active subscriptions
    monthly_usd: Optional[float] = None
    last_paid_on: Optional[date] = None


class VendorMergeIn(BaseModel):
    into_id: int


class SubscriptionIn(BaseModel):
    vendor: str = Field(min_length=1, max_length=200)
    product: Optional[str] = Field(default=None, max_length=300)
    category: _Category = "saas"
    seller: Optional[str] = Field(default=None, max_length=200)
    owner_user_ids: list[UUID] = []
    budget_id: Optional[int] = None
    account_email: Optional[str] = Field(default=None, max_length=320)
    billing_url: Optional[str] = Field(default=None, max_length=1000)
    reference: Optional[str] = Field(default=None, max_length=300)
    payment_method: _PayMethod = "card"
    card_id: Optional[int] = None
    cycle_months: int = Field(default=1, ge=1, le=60)
    price: float = Field(default=0, ge=0)
    currency: str = "AED"
    seats_total: Optional[int] = Field(default=None, ge=0)
    next_renewal: Optional[date] = None
    auto_renew: bool = True
    status: Literal["active", "cancelled"] = "active"
    cancelled_on: Optional[date] = None
    notify_days_before: Optional[int] = Field(default=None, ge=0, le=365)
    notes: Optional[str] = None

    @field_validator("currency")
    @classmethod
    def _cur(cls, v):
        return _currency(v)


class SubscriptionPatch(SubscriptionIn):
    """Every field optional — PATCH applies only what was sent (exclude_unset)."""
    vendor: Optional[str] = Field(default=None, min_length=1, max_length=200)
    category: Optional[_Category] = None
    payment_method: Optional[_PayMethod] = None
    cycle_months: Optional[int] = Field(default=None, ge=1, le=60)
    price: Optional[float] = Field(default=None, ge=0)
    currency: Optional[str] = None
    owner_user_ids: Optional[list[UUID]] = None
    auto_renew: Optional[bool] = None
    status: Optional[Literal["active", "cancelled"]] = None


class OwnerRef(BaseModel):
    id: UUID
    display_name: str


class SubscriptionOut(BaseModel):
    id: int
    vendor: str
    vendor_id: Optional[int] = None
    product: Optional[str] = None
    category: str
    seller: Optional[str] = None
    owners: list[OwnerRef] = []
    budget: Optional[DepartmentOut] = None
    account_email: Optional[str] = None
    billing_url: Optional[str] = None
    reference: Optional[str] = None
    payment_method: str
    card: Optional[PaymentCardOut] = None
    cycle_months: int
    price: float
    currency: str
    price_aed: Optional[float] = None
    price_usd: Optional[float] = None
    monthly_aed: Optional[float] = None
    monthly_usd: Optional[float] = None
    seats_total: Optional[int] = None
    seats_used: int = 0
    next_renewal: Optional[date] = None
    days_to_renewal: Optional[int] = None
    auto_renew: bool
    lapsed: bool = False
    status: str
    cancelled_on: Optional[date] = None
    notify_days_before: Optional[int] = None
    notes: Optional[str] = None
    updated_at: Optional[datetime] = None


class PaymentIn(BaseModel):
    subscription_id: Optional[int] = None
    paid_on: date
    vendor: Optional[str] = Field(default=None, max_length=200)  # defaults from the subscription
    description: Optional[str] = Field(default=None, max_length=500)
    category: Optional[_Category] = None
    budget_id: Optional[int] = None
    payment_method: Optional[_PayMethod] = None
    card_id: Optional[int] = None
    amount: float = Field(ge=0)
    currency: str = "AED"
    amount_aed: Optional[float] = Field(default=None, ge=0)  # None = convert with the FX table
    period_start: Optional[date] = None
    period_end: Optional[date] = None
    invoice_no: Optional[str] = Field(default=None, max_length=100)
    status: Literal["confirmed", "unconfirmed"] = "confirmed"
    notes: Optional[str] = None

    @field_validator("currency")
    @classmethod
    def _cur(cls, v):
        return _currency(v)


class PaymentPatch(PaymentIn):
    paid_on: Optional[date] = None
    amount: Optional[float] = Field(default=None, ge=0)
    currency: Optional[str] = None
    status: Optional[Literal["confirmed", "unconfirmed"]] = None


class PaymentOut(BaseOrmModel):
    id: int
    subscription_id: Optional[int] = None
    paid_on: date
    vendor: str
    vendor_id: Optional[int] = None
    description: Optional[str] = None
    category: str
    budget: Optional[DepartmentOut] = None
    payment_method: str
    card: Optional[PaymentCardOut] = None
    amount: float
    currency: str
    amount_aed: float
    amount_usd: Optional[float] = None
    period_start: Optional[date] = None
    period_end: Optional[date] = None
    invoice_no: Optional[str] = None
    has_invoice: bool = False
    netbox_device_ids: list[int] = []
    status: str
    notes: Optional[str] = None
    created_by: Optional[str] = None

    @field_validator("netbox_device_ids", mode="before")
    @classmethod
    def _device_ids(cls, v):
        if isinstance(v, str):
            try:
                return [int(x) for x in _json.loads(v) or []]
            except (ValueError, TypeError):
                return []
        return v or []


class PaymentLinkIn(BaseModel):
    payment_ids: list[int] = Field(..., min_length=1, max_length=500)
    subscription_id: int


class PaymentsPage(BaseModel):
    items: list[PaymentOut]
    total: int
    total_aed: float
    total_usd: float


class SeatHolder(BaseModel):
    """One person and every seat they hold — the offboarding view."""
    netbox_contact_id: Optional[int] = None
    person_name: str
    person_email: Optional[str] = None
    person_department: Optional[str] = None
    offboarded: Optional[bool] = None  # None = not checked / not a NetBox contact
    seats: list[dict]


# ─── Tools: Handover records ────────────────────────────────

class HandoverForm(BaseModel):
    """The typed part of a handover, kept so the form can be refilled."""
    signed_by_contact_id: Optional[int] = None
    position: str = ""
    assignment_period: Optional[str] = None
    purpose: Optional[str] = None
    comments: Optional[str] = None


class HandoverUndone(BaseModel):
    """What a cancelled handover was — enough to refill the form and record it again."""
    employee_contact_id: Optional[int] = None
    signed_by_contact_id: Optional[int] = None
    device_ids: list[int]
    handover_date: Optional[date] = None
    form: Optional[HandoverForm] = None   # None on records made before it was kept


class HandoverRecordOut(BaseOrmModel):
    """A recorded handover; `pending` until the signed scan is uploaded."""
    id: int
    employee_contact_id: Optional[int] = None
    employee_name: str
    handover_date: date
    devices: list[dict] = []
    assignment_ids: list[int] = []   # empty = incomplete, not assigned in NetBox yet
    form: Optional[HandoverForm] = None
    draft_url: Optional[str] = None
    signed_url: Optional[str] = None
    status: str
    created_by: Optional[str] = None
    created_at: datetime
    signed_at: Optional[datetime] = None
    signed_uploaded_by: Optional[str] = None

    @field_validator("form", mode="before")
    @classmethod
    def _json_form(cls, v):
        return _json.loads(v) if isinstance(v, str) else v

    @field_validator("devices", "assignment_ids", mode="before")
    @classmethod
    def _json_list(cls, v):
        if isinstance(v, str):
            try:
                return _json.loads(v) or []
            except ValueError:
                return []
        return v or []


# ─── Tools: Intake (invoice → NetBox devices → payment) ─────

class IntakeNewType(BaseModel):
    manufacturer: str = Field(..., min_length=1, max_length=100)
    model: str = Field(..., min_length=1, max_length=100)


class IntakeItem(BaseModel):
    """One invoice line: `quantity` identical devices of one type."""
    device_type_id: Optional[int] = None
    new_type: Optional[IntakeNewType] = None   # created in NetBox when no type fits
    role_id: int
    tenant_id: int                             # decides the asset-tag range
    site_id: int
    location_id: Optional[int] = None
    quantity: int = Field(1, ge=1, le=50)
    serials: list[str] = Field(default_factory=list, max_length=50)
    unit_price_net: Optional[float] = Field(None, ge=0)   # AED without VAT, as NetBox keeps it
    comments: Optional[str] = Field(None, max_length=1000)

    @field_validator("serials")
    @classmethod
    def _clean_serials(cls, v):
        return [x.strip() for x in v if x and x.strip()]

    @model_validator(mode="after")
    def _check(self):
        if not self.device_type_id and not self.new_type:
            raise ValueError("Pick a device type or describe a new one")
        if len(self.serials) > self.quantity:
            raise ValueError(f"{len(self.serials)} serials for {self.quantity} unit(s)")
        if len(set(s.casefold() for s in self.serials)) != len(self.serials):
            raise ValueError("Duplicate serial numbers in one line")
        return self


class IntakeSplit(BaseModel):
    """Part of the invoice total that pays one subscription for one period."""
    subscription_id: int
    amount: float = Field(..., ge=0)            # in the invoice currency, VAT included
    period_start: Optional[date] = None
    period_end: Optional[date] = None
    # A charge on top of the subscription (added seats, upgrade, pro-rated
    # days): logged against it, but settles no period and moves no renewal.
    one_time: Optional[bool] = False
    description: Optional[str] = Field(None, max_length=500)

    @model_validator(mode="after")
    def _period(self):
        if self.period_start and self.period_end and self.period_end < self.period_start:
            raise ValueError("Period ends before it starts")
        return self


class IntakePayment(BaseModel):
    paid_on: date
    amount: float = Field(..., ge=0)            # invoice total, VAT included
    currency: str = "AED"
    amount_aed: Optional[float] = Field(None, ge=0)
    budget_id: Optional[int] = None
    category: Optional[_Category] = None        # None = hardware when devices were created
    payment_method: Optional[_PayMethod] = None
    card_id: Optional[int] = None
    description: Optional[str] = Field(None, max_length=500)
    # Lines that pay subscriptions. Whatever part of `amount` they do not
    # cover is logged as one payment without a subscription.
    splits: list[IntakeSplit] = Field(default_factory=list, max_length=40)

    @field_validator("currency")
    @classmethod
    def _cur(cls, v):
        return _currency(v)

    @model_validator(mode="after")
    def _splits_fit(self):
        if sum(s.amount for s in self.splits) > self.amount + 0.05:
            raise ValueError("Subscription amounts add up to more than the invoice total")
        return self


class IntakeRequest(BaseModel):
    """One invoice: always a payment; NetBox devices only for the lines marked so."""
    supplier: str = Field(..., min_length=1, max_length=100)
    add_supplier: bool = False                  # explicit OK to extend NetBox's supplier list
    invoice_no: str = Field(..., min_length=1, max_length=100)
    delivery_date: date
    items: list[IntakeItem] = Field(default_factory=list, max_length=20)
    payment: Optional[IntakePayment] = None

    @model_validator(mode="after")
    def _unique_serials(self):
        seen = [s.casefold() for item in self.items for s in item.serials]
        if len(seen) != len(set(seen)):
            raise ValueError("The same serial number appears on two lines")
        if sum(i.quantity for i in self.items) > 100:
            raise ValueError("At most 100 devices per intake")
        if not self.items and not self.payment:
            raise ValueError("Nothing to record: no devices and no payment")
        return self


class IntakeDevice(BaseModel):
    id: int
    label: str
    serial: Optional[str] = None
    asset_tag: Optional[str] = None
    url: Optional[str] = None
    reused: bool = False      # already in NetBox from an earlier, interrupted run


class IntakeResult(BaseModel):
    devices: list[IntakeDevice] = []
    invoice_url: Optional[str] = None
    payment_id: Optional[int] = None
    payment_ids: list[int] = []   # one per subscription paid, plus the unlinked rest
    confirmed_expected: int = 0   # expected (unconfirmed) payments this invoice turned into real ones
    supplier: str
    warnings: list[str] = []
    error: Optional[str] = None   # set when NetBox failed part-way; `devices` lists what exists


class ParsedInvoiceItem(BaseModel):
    description: Optional[str] = None
    is_device: bool = True          # a physical, trackable item — goes to NetBox by default
    manufacturer: Optional[str] = None
    model: Optional[str] = None
    quantity: int = 1
    unit_price_net: Optional[float] = None
    serials: list[str] = []
    device_type: Optional[NetboxLookupItem] = None   # best NetBox match, if any
    period_start: Optional[date] = None              # service period printed for the line
    period_end: Optional[date] = None
    reference: Optional[str] = None                  # licence key / account no. printed for the line
    subscription_ids: list[int] = []                 # subscriptions this line pays for, when confident


class ParsedInvoice(BaseModel):
    supplier_raw: Optional[str] = None
    supplier: Optional[str] = None                   # matched to NetBox's choice set, None = not there
    invoice_no: Optional[str] = None
    invoice_date: Optional[date] = None
    currency: Optional[str] = None
    total: Optional[float] = None
    vat: Optional[float] = None
    items: list[ParsedInvoiceItem] = []
    logged_payment_ids: list[int] = []               # this invoice number is already in the payment log
