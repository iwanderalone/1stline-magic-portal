"""Applying a new rule to mail already received: it takes what the poll would
have given it, and leaves mail held by a stronger user rule alone."""
import json
from types import SimpleNamespace as NS

import pytest

from app.services import mail_reporter_service as svc


def rule(id, name, priority=10, builtin=False, enabled=True, mailbox_id=None, value=None):
    conds = json.dumps([{"field": "subject", "op": "contains", "value": value}]) if value else None
    return NS(id=id, name=name, label=name, priority=priority, is_builtin=builtin, enabled=enabled,
              mailbox_id=mailbox_id, conditions=conds, match_mode="all", match_type="keyword", match_values="")


class FakeDB:
    def __init__(self, rules, emails):
        self.rules, self.emails, self.updated, self.committed = rules, emails, [], False

    async def execute(self, stmt):
        sql = str(stmt)
        if sql.lstrip().upper().startswith("UPDATE"):
            self.updated.append(stmt.compile().params)
            return None
        if "mail_routing_rules" in sql:
            return NS(scalars=lambda: NS(all=lambda: self.rules))
        return NS(all=lambda: self.emails)

    async def commit(self):
        self.committed = True


def mail(id, subject, rule_id=None):
    return NS(id=id, sender="x@y", subject=subject, body="", rule_id=rule_id)


@pytest.mark.asyncio
async def test_moves_only_what_the_poll_would_have_given_it():
    new = rule(20, "OpenAI", priority=10, value="openai")
    strong = rule(5, "Strong", priority=1)
    weak = rule(6, "Weak", priority=50)
    builtin = rule(1, "general", builtin=True)
    emails = [
        mail(1, "OpenAI code", None),        # unrouted → moves
        mail(2, "OpenAI code", 1),           # built-in → moves
        mail(3, "OpenAI code", 6),           # weaker user rule → moves
        mail(4, "OpenAI code", 5),           # stronger user rule → stays
        mail(5, "OpenAI code", 20),          # already there → counted, not moved
        mail(6, "Something else", None),     # no match
    ]
    db = FakeDB([new, strong, weak, builtin], emails)
    assert await svc.apply_rule_to_existing(db, new, dry_run=True) == {"matched": 5, "moved": 3}
    assert not db.committed and not db.updated
    assert await svc.apply_rule_to_existing(db, new, dry_run=False) == {"matched": 5, "moved": 3}
    assert db.committed and len(db.updated) == 1


@pytest.mark.asyncio
async def test_disabled_or_builtin_rule_moves_nothing():
    db = FakeDB([], [mail(1, "OpenAI")])
    assert await svc.apply_rule_to_existing(db, rule(1, "x", enabled=False, value="openai")) == {"matched": 0, "moved": 0}
    assert await svc.apply_rule_to_existing(db, rule(2, "y", builtin=True, value="openai")) == {"matched": 0, "moved": 0}
