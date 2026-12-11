"""Offline HTTP vertical slice; these tests make no Diagrid or model claims."""
from fastapi.testclient import TestClient
from careerflow.api import create_app
from careerflow.config import Settings

HEADERS = {"X-CareerFlow": "1"}


def client_for(path):
    return TestClient(create_app(Settings(path, "local", "local", True, 20, 60)))


def test_dashboard_and_explicit_modes(tmp_path, monkeypatch):
    from careerflow import integration_status
    # Offline modes must not depend on this developer machine's live reports.
    monkeypatch.setattr(integration_status, 'CHECKS', tmp_path / 'checks')
    with client_for(tmp_path) as client:
        assert client.get('/').status_code == 200
        modes = client.get('/api/integrations').json()
        assert modes['diagrid']['mode'] == 'LOCAL'
        assert modes['submission']['mode'] == 'SANDBOX'
        assert modes['nasiko']['mode'] == 'UNAVAILABLE'
        assert client.post('/api/seed').status_code == 403
        assert client.post('/api/seed', headers={**HEADERS,'Origin':'https://untrusted.example'}).status_code == 403


def test_complete_http_application_and_response(tmp_path):
    with client_for(tmp_path) as client:
        assert client.post('/api/discover',headers=HEADERS,json={'provider':'fixture'}).status_code == 200
        ranked = client.get('/api/opportunities').json()
        assert len(ranked) >= 6
        body = client.post('/api/jobs/seedling-api/start',headers=HEADERS).json()
        app_id = body['application']['id']
        application = client.get('/api/applications/'+app_id).json()
        assert application['state'] == 'AWAITING_APPROVAL'
        assert application['receipt'] is None
        response = client.post('/api/applications/'+app_id+'/events',headers=HEADERS,
            json={'name':'approval','payload':{'version':application['version'],'approved':True}})
        assert response.status_code == 200, response.text
        applied=client.get('/api/applications/'+app_id).json()
        assert applied['state']=='APPLIED'
        assert applied['receipt']
        client.post('/api/applications/'+app_id+'/events',headers=HEADERS,
            json={'name':'response','payload':{'status':'INTERVIEWING','message':'Synthetic interview invitation','source':'sandbox'}})
        updated=client.get('/api/applications/'+app_id).json()
        assert updated['state']=='INTERVIEWING'
        assert updated['followup_status']=='CANCELLED'
        assert client.get('/api/applications/'+app_id+'/resume').status_code==200


def test_profile_and_draft_updates_require_review(tmp_path):
    with client_for(tmp_path) as client:
        client.post('/api/discover',headers=HEADERS,json={'provider':'fixture'})
        a=client.post('/api/jobs/google-backend/start',headers=HEADERS).json()['application']
        app_id=a['id']
        changed=client.put('/api/applications/'+app_id+'/draft',headers=HEADERS,
                           json={'resume_text':a['resume_markdown']+'\nReviewed by candidate.'}).json()
        assert changed['version']>a['version']
        assert changed['approved_version'] is None
        profile=client.get('/api/profile').json()
        profile['name']='Alex Demo Updated'
        assert client.put('/api/profile',headers=HEADERS,json=profile).status_code==200
        regenerated=client.post('/api/applications/'+app_id+'/regenerate',headers=HEADERS).json()
        assert 'Alex Demo Updated' in regenerated['resume_markdown']
        assert client.post('/api/applications/'+app_id+'/events',headers=HEADERS,
            json={'name':'approval','payload':{'version':'2','approved':True}}).status_code==422
        denied=client.post('/api/applications/'+app_id+'/arm-crash',headers=HEADERS)
        assert denied.status_code==403


def test_repeated_start_reuses_application(tmp_path):
    with client_for(tmp_path) as client:
        client.post('/api/discover',headers=HEADERS,json={'provider':'fixture'})
        first=client.post('/api/jobs/google-backend/start',headers=HEADERS).json()
        second=client.post('/api/jobs/google-backend/start',headers=HEADERS).json()
        assert first['workflow_id']==second['workflow_id']
        assert first['application']['id']==second['application']['id']


def test_explicit_reconsideration_preserves_old_workflow(tmp_path):
    with client_for(tmp_path) as client:
        client.post('/api/discover',headers=HEADERS,json={'provider':'fixture'})
        first=client.post('/api/jobs/google-ml/start',headers=HEADERS).json()
        assert first['application']['state']=='HELD'
        response=client.post('/api/applications/'+first['application']['id']+'/reconsider',headers=HEADERS)
        assert response.status_code==200, response.text
        current=response.json()
        assert current['workflow_id']!=first['workflow_id']
        assert current['application']['id']==first['application']['id']
        assert first['workflow_id'] in current['application']['previous_workflow_ids']
