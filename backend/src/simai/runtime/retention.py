"""Daily retention and audit-chain check (PRIVACY.md "Retention").

Frequent purges (run events, jobs, notifications, feeds…) stay in the maintenance pass;
this daily task covers the long-lived tables and verifies the audit chain.
"""

import logging
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simai.audit import service as audit
from simai.auth import service as auth
from simai.core.clock import utcnow
from simai.core.config import Settings
from simai.harness import retention as runs
from simai.llm import usage
from simai.mfa import service as mfa
from simai.notify import service as notify
from simai.notify.service import Priority

logger = logging.getLogger(__name__)

# Every table and the PRIVACY.md retention row (first column) that covers it. A test
# fails when a table is missing here or its row is missing from PRIVACY.md.
TABLE_RETENTION: dict[str, str] = {
    "users": "Account and assistant settings",
    "assistant_profiles": "Account and assistant settings",
    "security_settings": "Account and assistant settings",
    "sessions": "Sign-in sessions",
    "setup_tokens": "Setup codes",
    "mfa_totp": "Second factors",
    "mfa_recovery_codes": "Second factors",
    "webauthn_credentials": "Second factors",
    "mfa_challenges": "Sign-in steps and passkey challenges",
    "secrets": "Encrypted secrets",
    "conversations": "Conversations",
    "messages": "Conversations",
    "notes": "Notes",
    "goals": "Goals",
    "memory_items": "Memory",
    "memory_versions": "Memory",
    "memory_embeddings": "Memory",
    "memory_suppressions": "Memory",
    "memory_settings": "Account and assistant settings",
    "runs": "Agent run records",
    "tool_calls": "Agent run records",
    "approvals": "Agent run records",
    "context_snapshots": "Agent run records",
    "run_events": "Live run events",
    "client_events": "Companion stream events",
    "usage_ledger": "Model usage ledger",
    "audit_log": "Audit log",
    "audit_checkpoints": "Audit log",
    "notifications": "Notifications",
    "jobs": "Background jobs",
    "events": "Events and rule firings",
    "rule_firings": "Events and rule firings",
    "rules": "Automations",
    "schedules": "Automations",
    "workflow_runs": "Daily briefings",
    "quote_followups": "Quote follow-ups",
    "push_subscriptions": "Web Push subscriptions",
    "push_keys": "Web Push server key",
    "feeds": "RSS feed subscriptions",
    "feed_items": "RSS feed items",
    "mcp_servers": "MCP servers",
    "mcp_tools": "MCP servers",
    "integrations": "Connections",
    "oauth_states": "Pending OAuth authorizations",
}


@dataclass(frozen=True, slots=True)
class RetentionResult:
    audit_purged: int
    runs_forgotten: int
    runs_deleted: int
    usage_deleted: int
    sessions_deleted: int
    challenges_deleted: int
    chain_ok: bool


async def run_retention(
    db: AsyncSession, settings: Settings, policy: auth.SessionPolicy
) -> RetentionResult:
    """One pass; commits in steps so a large backlog does not hold one long transaction."""
    now = utcnow()
    days = timedelta(days=1)
    audit_purged = await audit.purge_before(db, now - settings.audit_retention_days * days)
    await db.commit()
    forgotten = deleted = 0
    while n := await runs.forget_content(db, now - settings.run_content_retention_days * days):
        forgotten += n
        await db.commit()
    while n := await runs.delete_old(db, now - settings.run_retention_days * days):
        deleted += n
        await db.commit()
    usage_deleted = await usage.purge_before(db, now - settings.run_retention_days * days)
    sessions = await auth.purge(db, policy, keep=settings.session_retention_days * days)
    challenges = await mfa.purge_challenges(db)
    await db.commit()

    chain = await audit.verify_chain(db)
    if not chain.ok:
        logger.error("audit_chain_broken", extra={"first_bad_id": chain.first_bad_id})
        for owner_id in await auth.owner_ids(db):
            await notify.create(
                db,
                owner_id,
                kind="security",
                title="Audit log check failed",
                body=f"The audit chain breaks at entry {chain.first_bad_id}. "
                "Someone or something changed the database directly.",
                priority=Priority.HIGH,
                link="/activity",
                dedupe_key=f"audit-chain:{now.date().isoformat()}",
            )
        await db.commit()
    result = RetentionResult(
        audit_purged, forgotten, deleted, usage_deleted, sessions, challenges, chain.ok
    )
    logger.info("retention_done", extra={"result": str(result)})
    return result


async def retention_task(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, policy: auth.SessionPolicy
) -> RetentionResult:
    async with sessionmaker() as db:
        return await run_retention(db, settings, policy)
