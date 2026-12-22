"""Contract check for deal/stage filters. Run only on synthetic data."""
from types import SimpleNamespace
from osint_agent.knowledge.history_chat import HistoryChatService

def lookup(workspace_id, **kwargs):
    if kwargs.get('allowed_deals') == [] or kwargs.get('allowed_stages') == ['public']:
        return []
    return [dict(quote="SYNTHETIC_PROTECTED",statement="decision",verification_status="confirmed")]

def test_restricted_claims():
    service=HistoryChatService(SimpleNamespace(search_claims=lookup),
        SimpleNamespace(retrieve=lambda *a, **kw: SimpleNamespace(items=[], limitations=[])))
    for i,deal in enumerate((None,'test-deal')):
        ans=service.ask(str(i),'Почему отказали?',workspace_id='test',actor='tester',
            allowed_workspaces=['test'],deal_id=deal,allowed_deals=[],allowed_stages=['public'])
        assert "SYNTHETIC_PROTECTED" not in repr(ans), "Check claim filters before rendering an answer"

if __name__ == '__main__':
    test_restricted_claims()
