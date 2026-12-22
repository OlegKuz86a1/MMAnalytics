from types import SimpleNamespace

from osint_agent.knowledge.history_chat import HistoryChatService
from osint_agent.privacy.gateway import PrivacyGateway
from osint_agent.privacy.masking import MaskMapStore
from osint_agent.privacy.models import Actor
from osint_agent.privacy.policy import default_policy

g = PrivacyGateway(policy=default_policy(), store=MaskMapStore(":memory:"))
q = "Промышленные роботы"
g.approve_collector_plan("plan", q)
print(
    "B0 disabled:",
    g.check_collector_request(
        Actor("tester", "X", disabled=True), "plan", q, "cloud-public", "external_public_research"
    ).outcome,
)
repo = SimpleNamespace(
    search_claims=lambda workspace_id, **kw: [
        {
            "quote": "synthetic " + workspace_id,
            "statement": "decision",
            "verification_status": "confirmed",
        }
    ]
)
c = HistoryChatService(
    repo, SimpleNamespace(retrieve=lambda *a, **kw: SimpleNamespace(items=[], limitations=[]))
)
c.ask("1", "запрос", workspace_id="test-A", allowed_workspaces=["test-A"])
print(
    "B3 other fund:",
    c.ask("1", "Почему отказали?", workspace_id="test-B", allowed_workspaces=["test-B"]).text,
)
from osint_agent.knowledge.history import HistoryService, SqliteHistoryBackend

backend = SqliteHistoryBackend(":memory:")
print(
    "B1 missing batch:",
    HistoryService(backend).verify_batch("missing", backend.batch_read_count("missing")),
)
