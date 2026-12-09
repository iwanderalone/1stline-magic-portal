"""Registry of admin-editable settings that override app/core/config.py env
defaults at runtime. Drives both the Admin > Settings API and frontend form.

Each entry:
  key              — matches a Settings field name in config.py
  category         — groups fields in the admin UI (one page per category)
  section          — optional sub-heading inside a category (e.g. one per organisation)
  hint             — optional one-line explanation under the field
  label            — human-readable field label
  type             — "str" | "int" | "bool"
  is_secret        — encrypted at rest, never echoed back to the client
  requires_restart — the running process only picks this up on next boot
                      (e.g. CORS middleware is configured once at app startup)
"""

SETTINGS_REGISTRY = [
    # ── App & Branding ──────────────────────────────────────────────
    {"key": "APP_NAME", "category": "App & Branding", "label": "App name", "type": "str", "requires_restart": True},
    {"key": "OTP_ISSUER", "category": "App & Branding", "label": "OTP issuer (shown in authenticator apps)", "type": "str"},
    {"key": "PORTAL_TIMEZONE", "category": "App & Branding", "label": "Portal timezone (IANA name)", "type": "str"},
    {"key": "PORTAL_PUBLIC_URL", "category": "App & Branding", "label": "Public frontend URL (SSO redirect fallback)", "type": "str"},
    {"key": "CORS_ORIGINS", "category": "App & Branding", "label": "CORS allowed origins (comma-separated)", "type": "str", "requires_restart": True},

    # ── Security & Sessions ─────────────────────────────────────────
    {"key": "JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "category": "Security & Sessions", "label": "Access token lifetime (minutes)", "type": "int"},
    {"key": "JWT_REFRESH_TOKEN_EXPIRE_DAYS", "category": "Security & Sessions", "label": "Refresh token lifetime (days)", "type": "int"},

    # ── Mail Reporter ───────────────────────────────────────────────
    {"key": "MAIL_POLL_INTERVAL", "category": "Mail Reporter", "label": "IMAP poll interval (seconds)", "type": "int"},
    {"key": "MAIL_FROM_NAME", "category": "Mail Reporter", "label": "Outbound reply From name", "type": "str"},
    {"key": "MAIL_SIGNATURE_TEAM", "category": "Mail Reporter", "label": "Reply signature: team name", "type": "str"},
    {"key": "MAIL_SIGNATURE_WEBSITE", "category": "Mail Reporter", "label": "Reply signature: website URL (empty = omit)", "type": "str"},
    {"key": "MAIL_SIGNATURE_TELEGRAM", "category": "Mail Reporter", "label": "Reply signature: Telegram handle, no @ (empty = omit)", "type": "str"},
    {"key": "MAIL_DEFAULT_CHAT_ID", "category": "Mail Reporter", "label": "Default Telegram chat ID", "type": "str"},
    {"key": "MAIL_DEFAULT_THREAD_ID", "category": "Mail Reporter", "label": "Default Telegram thread/topic ID", "type": "str"},
    {"key": "MAIL_TRIAGE_ENABLED", "category": "Mail Reporter", "label": "AI triage: only mail that needs action goes to Telegram at once (uses the OpenAI-compatible model)", "type": "bool"},
    {"key": "MAIL_TRIAGE_MODEL", "category": "Mail Reporter", "label": "AI triage model (empty = the AI Assistant's OpenAI-compatible model)", "type": "str"},
    {"key": "MAIL_TRIAGE_REPEAT_HOURS", "category": "Mail Reporter", "label": "AI triage: no repeat alert for the same sender + subject within (hours)", "type": "int"},
    {"key": "MAIL_DIGEST_HOURS", "category": "Mail Reporter", "label": "Digest hours, comma-separated", "type": "str", "requires_restart": True},
    {"key": "MAIL_DIGEST_TZ", "category": "Mail Reporter", "label": "Digest timezone (IANA name)", "type": "str", "requires_restart": True},
    {"key": "MAIL_DIGEST_TARGET", "category": "Mail Reporter", "label": "Digest Telegram target chat:thread (empty = the mailboxes' target)", "type": "str"},

    # ── Telegram Bot ────────────────────────────────────────────────
    {"key": "TELEGRAM_BOT_TOKEN", "category": "Telegram Bot", "label": "Bot token", "type": "str", "is_secret": True},

    # ── Zammad ──────────────────────────────────────────────────────
    {"key": "ZAMMAD_API_TOKEN", "category": "Zammad", "label": "API token", "type": "str", "is_secret": True},
    {"key": "ZAMMAD_WEBHOOK_SECRET", "category": "Zammad", "label": "Webhook HMAC secret", "type": "str", "is_secret": True},
    {"key": "ZAMMAD_SYNC_ON_STARTUP", "category": "Zammad", "label": "Sync tickets on startup", "type": "bool", "requires_restart": True},
    {"key": "ZAMMAD_TELEGRAM_CHAT_ID", "category": "Zammad", "label": "Escalation Telegram chat ID", "type": "str"},
    {"key": "ZAMMAD_CUSTOMER_BOT_URL", "category": "Zammad", "label": "Customer bot / mini-app link shown in the ticket modal (empty = hidden)", "type": "str"},
    {"key": "ZAMMAD_TELEGRAM_THREAD_ID", "category": "Zammad", "label": "Escalation Telegram thread/topic ID", "type": "str"},

    # ── Grafana ─────────────────────────────────────────────────────
    {"key": "GRAFANA_WEBHOOK_TOKEN", "category": "Grafana", "label": "Webhook bearer token", "type": "str", "is_secret": True},

    # ── Service Status ──────────────────────────────────────────────
    {"key": "PROMETHEUS_REMOTE_WRITE_TOKEN", "category": "Service Status", "label": "Prometheus remote_write bearer token", "type": "str", "is_secret": True},
    {"key": "STATUS_STALE_AFTER_SECONDS", "category": "Service Status", "label": "Mark a probe stale after (seconds)", "type": "int"},
    {"key": "STATUS_PRUNE_AFTER_HOURS", "category": "Service Status", "label": "Drop targets not pushed for (hours)", "type": "int"},
    {"key": "STATUS_GROUP_LABEL", "category": "Service Status", "label": "Label used to group targets into sections", "type": "str"},
    {"key": "STATUS_GROUP_ORDER", "category": "Service Status", "label": "Section order, comma-separated (unlisted groups follow alphabetically)", "type": "str"},

    # ── AI Assistant ────────────────────────────────────────────────
    {"key": "AI_PROVIDER", "category": "AI Assistant", "label": "Provider: gemini, or openai (OpenAI-compatible endpoint below)", "type": "str"},
    {"key": "GEMINI_API_KEY", "category": "AI Assistant", "label": "Gemini API key", "type": "str", "is_secret": True},
    {"key": "GEMINI_MODEL", "category": "AI Assistant", "label": "Gemini model", "type": "str"},
    {"key": "AI_BASE_URL", "category": "AI Assistant", "label": "OpenAI-compatible base URL (Open WebUI: https://host/ollama/v1)", "type": "str"},
    {"key": "AI_API_KEY", "category": "AI Assistant", "label": "OpenAI-compatible API key", "type": "str", "is_secret": True},
    {"key": "AI_MODEL", "category": "AI Assistant", "label": "OpenAI-compatible model (e.g. gemma4:26b)", "type": "str"},
    {"key": "AI_REASONING", "category": "AI Assistant", "label": "Thinking effort: none / low / medium / high (empty = model default)", "type": "str"},

    # ── Mailbox Backup ──────────────────────────────────────────────
    {"key": "S3_ACCESS_KEY_ID", "category": "Mailbox Backup", "section": "S3 storage", "label": "S3 access key ID", "type": "str", "is_secret": True},
    {"key": "S3_SECRET_ACCESS_KEY", "category": "Mailbox Backup", "section": "S3 storage", "label": "S3 secret access key", "type": "str", "is_secret": True},
    {"key": "S3_REGION", "category": "Mailbox Backup", "section": "S3 storage", "label": "S3 region", "type": "str"},
    {"key": "S3_STORAGE_CLASS", "category": "Mailbox Backup", "section": "S3 storage", "label": "S3 storage class", "type": "str"},
    {"key": "S3_PREFIX", "category": "Mailbox Backup", "section": "S3 storage", "label": "Folder for mail archives", "type": "str",
     "hint": "Ruptly archives go to a Ruptly/ subfolder of it"},
    {"key": "S3_DISK_PREFIX", "category": "Mailbox Backup", "section": "S3 storage", "label": "Folder for Disk archives", "type": "str",
     "hint": "Ruptly archives go to a Ruptly/ subfolder of it"},

    {"key": "YANDEX_ORG_ID", "category": "Mailbox Backup", "section": "Viory — Yandex 360", "label": "Organisation ID", "type": "str"},
    {"key": "YANDEX_DIRECTORY_TOKEN", "category": "Mailbox Backup", "section": "Viory — Yandex 360", "label": "Directory token", "type": "str", "is_secret": True,
     "hint": "An org admin's OAuth token with directory:read_users + directory:write_users"},
    {"key": "YANDEX_CLIENT_ID", "category": "Mailbox Backup", "section": "Viory — Yandex 360", "label": "Service application ClientID", "type": "str",
     "hint": "Scopes cloud_api:disk.read + mail:imap_ro"},
    {"key": "YANDEX_CLIENT_SECRET", "category": "Mailbox Backup", "section": "Viory — Yandex 360", "label": "Service application Client secret", "type": "str", "is_secret": True},
    {"key": "YANDEX_DOMAINS", "category": "Mailbox Backup", "section": "Viory — Yandex 360", "label": "Email domains", "type": "str",
     "hint": "Comma-separated; offered as address hints in the backup form"},

    {"key": "YANDEX_RUPTLY_ORG_ID", "category": "Mailbox Backup", "section": "Ruptly — Yandex 360", "label": "Organisation ID", "type": "str"},
    {"key": "YANDEX_RUPTLY_DIRECTORY_TOKEN", "category": "Mailbox Backup", "section": "Ruptly — Yandex 360", "label": "Directory token", "type": "str", "is_secret": True,
     "hint": "A Ruptly admin's OAuth token with directory:read_users + directory:write_users"},
    {"key": "YANDEX_RUPTLY_CLIENT_ID", "category": "Mailbox Backup", "section": "Ruptly — Yandex 360", "label": "Service application ClientID", "type": "str",
     "hint": "Empty = Viory's service application (only if it is enabled in Ruptly too)"},
    {"key": "YANDEX_RUPTLY_CLIENT_SECRET", "category": "Mailbox Backup", "section": "Ruptly — Yandex 360", "label": "Service application Client secret", "type": "str", "is_secret": True},
    {"key": "YANDEX_RUPTLY_DOMAINS", "category": "Mailbox Backup", "section": "Ruptly — Yandex 360", "label": "Email domains", "type": "str",
     "hint": "Comma-separated; addresses on these domains are backed up through Ruptly"},

    {"key": "MAILBOX_BACKUP_IMAP_HOST", "category": "Mailbox Backup", "section": "Options", "label": "IMAP host to back up from", "type": "str"},
    {"key": "MAILBOX_BACKUP_ZSTD_LEVEL", "category": "Mailbox Backup", "section": "Options", "label": "zstd compression level", "type": "int"},

    # ── Inventory (NetBox) ──────────────────────────────────────────
    {"key": "NETBOX_API_TOKEN", "category": "Inventory", "label": "NetBox API token", "type": "str", "is_secret": True},
    {"key": "HANDOVER_ASSIGNOR_NAME", "category": "Inventory", "label": "Handover assignor name (legal entity)", "type": "str"},
    {"key": "HANDOVER_COMPANY_NAME", "category": "Inventory", "label": "Handover company short name (liability clauses)", "type": "str"},

    # ── Subscriptions & Purchases ───────────────────────────────────
    {"key": "PURCHASES_FX_TO_AED", "category": "Subscriptions & Purchases", "label": "Rates to AED, e.g. EUR=4.12,RUB=0.044 (USD is the fixed 3.6725 peg)", "type": "str"},
    {"key": "PURCHASES_REMIND_DAYS_MONTHLY", "category": "Subscriptions & Purchases", "label": "Renewal reminder lead time, monthly/quarterly (days)", "type": "int"},
    {"key": "PURCHASES_REMIND_DAYS_YEARLY", "category": "Subscriptions & Purchases", "label": "Renewal reminder lead time, yearly+ (days)", "type": "int"},

    # ── Keycloak SSO ────────────────────────────────────────────────
    {"key": "KEYCLOAK_SERVER_URL", "category": "Keycloak SSO", "label": "Server URL", "type": "str"},
    {"key": "KEYCLOAK_REALM", "category": "Keycloak SSO", "label": "Realm", "type": "str"},
    {"key": "KEYCLOAK_CLIENT_ID", "category": "Keycloak SSO", "label": "Client ID", "type": "str"},
    {"key": "KEYCLOAK_CLIENT_SECRET", "category": "Keycloak SSO", "label": "Client secret", "type": "str", "is_secret": True},
    {"key": "KEYCLOAK_REDIRECT_URI", "category": "Keycloak SSO", "label": "Redirect URI", "type": "str"},
    {"key": "KEYCLOAK_ADMIN_GROUP", "category": "Keycloak SSO", "label": "Admin group name", "type": "str"},
    {"key": "KEYCLOAK_MANAGER_GROUP", "category": "Keycloak SSO", "label": "Manager group name", "type": "str"},
    {"key": "KEYCLOAK_ENGINEER_GROUP", "category": "Keycloak SSO", "label": "Engineer group name", "type": "str"},
    {"key": "KEYCLOAK_HR_GROUP", "category": "Keycloak SSO", "label": "HR group name (read-only schedule)", "type": "str"},
    {"key": "KEYCLOAK_GROUPS_CLAIM", "category": "Keycloak SSO", "label": "Groups claim name", "type": "str"},
]

SETTINGS_BY_KEY = {s["key"]: s for s in SETTINGS_REGISTRY}
