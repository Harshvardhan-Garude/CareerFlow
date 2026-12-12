"""HTTP boundaries for private referrals and explicit synthetic verification."""
from types import SimpleNamespace
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from careerflow.autonomous_api import router


def client(demo=True):
    run={"id":"synthetic-run","workflow_id":"opaque-workflow","profile_id":"synthetic","synthetic":True,
         "status":"WAITING_FOR_REFERRAL","version":1,"stage_refs":{"hunter":"opaque-ref"},
         "contact_id":"PRIVATE-CONTACT-MARKER","email":"PRIVATE-ADDRESS-MARKER","draft_hash":"hash"}
    calls=[]
    class Referrals:
        def run(self,identity):
            return run if identity=="synthetic-run" else {**run,"profile_id":"private","synthetic":False}
        def detail(self,identity):
            return {"run":self.run(identity),"artifacts":{"hunter":{"result_id":"opaque-result","email":"PRIVATE-ADDRESS-MARKER","status":"ACCEPT_ALL"}},
                    "contact":{"name":"PRIVATE-NAME-MARKER"},"attempts":[],"event_counts":{"events_processed":1}}
        def runs(self,profile):
            assert profile=="private"
            return []
    app=FastAPI()
    app.state.cfg=SimpleNamespace(demo=demo)
    app.state.referrals=Referrals()
    app.state.referral_engine=SimpleNamespace(status=lambda identity:{"workflow_id":"opaque-workflow"},event=lambda *args:calls.append(args))
    app.include_router(router)
    return TestClient(app),calls


def test_demo_projection_never_includes_actual_contact_or_private_artifacts():
    api,_=client()
    response=api.get('/api/career/demo/referrals/synthetic-run')
    assert response.status_code==200
    assert 'PRIVATE-' not in response.text
    assert response.json()['hunter_committed'] is True
    assert response.json()['sending_enabled'] is False
    assert api.get('/api/career/demo/referrals/private-run').status_code==404
    assert api.get('/api/career/referrals/synthetic-run').status_code==404
    assert api.get('/api/career/referrals').json()==[]


def test_demo_mutations_require_enabled_synthetic_run_and_allowlist():
    api,calls=client()
    response=api.post('/api/career/demo/referrals/synthetic-run/events',json={"name":"response","payload":{"id":"event-1","confirmed":True,"outcome":"INTERVIEWING","email":"PRIVATE-ADDRESS-MARKER"}})
    assert response.status_code==200
    assert calls[0][2]=={"id":"event-1","confirmed":True,"outcome":"INTERVIEWING","simulated":True}
    assert api.post('/api/career/demo/referrals/private-run/events',json={"name":"close"}).status_code==404
    assert api.post('/api/career/demo/referrals/synthetic-run/events',json={"name":"send_email"}).status_code==422
    disabled,_=client(False)
    assert disabled.get('/api/career/demo/referrals/synthetic-run').status_code==403


def test_private_hunter_lookup_requires_exact_boolean():
    api,_=client()
    assert api.post('/api/career/contacts/opaque/email',json={"confirmed":"true"}).status_code==422


def test_incomplete_linkedin_rows_remain_local_without_blocking_later_sync(tmp_path):
    from careerflow.relationship_imports import RelationshipImports
    from careerflow.referrals import ReferralService
    class EmptyMail:
        calls=0
        def _message_get(self,url,params):
            self.calls+=1
            return {"messages":[]}
    mail=EmptyMail()
    source=RelationshipImports(tmp_path/"imports",mail=mail)
    target=ReferralService(SimpleNamespace(data_dir=tmp_path,profile=lambda _:{}),data_dir=tmp_path/"referrals",memory_mode="local")
    app=FastAPI();app.include_router(router)
    app.state.relationships,app.state.referrals=source,target
    api=TestClient(app)
    text="First Name,Last Name,Company,Position\nCasey,NoEmployer,,Engineer\nCasey,NoRole,Example,\nCasey,Complete,Example,Engineer\n"
    first=api.post('/api/career/relationships/linkedin',json={"csv_text":text})
    assert first.status_code==200
    assert first.json()['count']==3 and first.json()['projection']['contacts_skipped_incomplete']==2
    assert first.json()['projection']['contacts_projected']==1
    assert len(source.contacts())==3 and all(c['source_sha256'] and c['checked_at'] for c in source.contacts())
    assert len(target.contacts())==1
    assert not target.contacts()[0]['current_employer_verified'] and not target.contacts()[0]['relationship_confirmed']
    repeated=api.post('/api/career/relationships/linkedin',json={"csv_text":text})
    assert repeated.status_code==200 and repeated.json()['cache_hit']
    scope=source.scope('example','example.com',days=30,max_messages=5)
    following=api.post('/api/career/relationships/history',json={"scope":scope,"confirmed":True})
    assert following.status_code==200 and following.json()['professional_observations']==0
    assert following.json()['projection']['contacts_skipped_incomplete']==2 and mail.calls==1


def test_incomplete_contact_interaction_is_skipped_without_promoting_relationship(tmp_path):
    from careerflow.autonomous_api import sync_relationship_projection
    from careerflow.relationship_imports import RelationshipImports
    from careerflow.referrals import ReferralService
    source=RelationshipImports(tmp_path/"imports")
    result=source.import_linkedin_csv("First Name,Last Name,Company,Position\nCasey,Example,,Engineer\n")
    with source._db() as db:
        source._put(db,'interaction','observed-message',{'id':'observed-message','contact_id':result['contacts'][0]['id']})
    target=ReferralService(SimpleNamespace(data_dir=tmp_path,profile=lambda _:{}),data_dir=tmp_path/"referrals",memory_mode="local")
    request=SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(relationships=source,referrals=target)))
    counts=sync_relationship_projection(request)
    assert counts['contacts_skipped_incomplete']==1 and counts['interactions_skipped_unprojected_contact']==1
    assert not target.contacts() and len(source.contacts())==1 and len(source.interactions())==1
