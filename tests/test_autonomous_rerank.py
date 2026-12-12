"""Corrected local ranking reuses evidence without repeating provider calls."""
from test_autonomous_discovery import setup,job


def test_new_rerank_preserves_original_history_and_never_retrieves(tmp_path):
    service,engine,source=setup(tmp_path,{"a":[job('one'),job('two')]})
    original=service.create_batch(include_existing=False)
    engine.start(original)
    before=service.batch(original['id'])
    source.acquire=lambda *a,**k: (_ for _ in ()).throw(AssertionError('retrieval forbidden'))
    source.verify=source.acquire
    service.simplify.fetch=source.acquire
    revised=service.create_rerank(original['id'])
    engine.start(revised)
    after=service.batch(revised['id'])
    assert after['workflow_id']!=before['workflow_id']
    assert after['source_mode']=='SAVED_EVIDENCE_RERANK'
    assert after['counts']['automatically_shortlisted']==2
    assert after['counts']['verification_failed']==0
    assert service.batch(original['id'])==before
    assert all(row['new_provider_calls']==0 for row in after['sources'])
