import base64
import json
import pytest

from careerflow.gmail_readonly import GmailReadOnly, OAuthSetupError, MESSAGES_URL
from careerflow.v2_mail import V2Mail, parse_linkedin_alert, normalize_response


def message(id='abc123',subject='Application received',body='Thank you for applying to Acme for Backend Engineer.',html=False,sender='recruiting@acme.test',thread='t1'):
    return {'id':id,'threadId':thread,'internalDate':'1797030000000','payload':{'mimeType':'text/html' if html else 'text/plain',
        'headers':[{'name':'Subject','value':subject},{'name':'From','value':sender}],
        'body':{'data':base64.urlsafe_b64encode(body.encode()).decode().rstrip('=')}}}


def app(identity='app1',title='Backend Engineer',thread=None):
    return {'id':identity,'run_id':'run-'+identity,'company':'Acme','company_id':'acme','title':title,'thread_id':thread,'requisition_id':'REQ-123'}


def test_multi_job_linkedin_alert_is_local_unverified_and_tracking_removed():
    html='<div><a href="https://www.linkedin.com/comm/jobs/view/123?trk=email">Backend Engineer</a><p>Acme</p><p>Austin, TX</p></div>'
    html+='<div><a href="https://www.linkedin.com/jobs/view/456?trk=email">ML Engineer</a><p>Example AI</p><p>Remote</p></div>'
    rows=parse_linkedin_alert(message(subject='Your job alert',body=html,html=True,sender='jobs-noreply@linkedin.com'))
    assert len(rows)==2 and rows[0]['company']=='Acme' and rows[0]['location']=='Austin, TX'
    assert rows[1]['title']=='ML Engineer' and rows[1]['company']=='Example AI'
    assert rows[0]['canonical_url']=='https://www.linkedin.com/jobs/view/123'
    assert all(not row['open_verified'] and row['source_message_id']=='abc123' for row in rows)


def test_unrelated_or_spoofed_sender_not_parsed_as_linkedin():
    assert parse_linkedin_alert(message(body='<a href="https://linkedin.com/jobs/view/123">Job</a>',html=True,sender='linkedin.com@evil.test'))==[]


@pytest.mark.parametrize('subject,body,expected',[
    ('Thank you for applying','Your application has been received','APPLICATION_CONFIRMATION'),
    ('Referral confirmed','An employee referred you.','REFERRAL_RESPONSE'),
    ('Interview invitation','We would like to interview you.','INTERVIEW'),
    ('Application update','We are not moving forward with your application.','REJECTION'),
    ('Offer of employment','Congratulations.','OFFER'),
    ('Next steps for your application','A recruiter has an update.','RECRUITER_RESPONSE'),
])
def test_response_classification_matches_known_thread(subject,body,expected):
    event=normalize_response(message(subject=subject,body=body),[app(thread='t1')])
    assert event['type']==expected and event['application_id']=='app1'
    assert event['run_id']=='run-app1' and event['match_status']=='MATCHED'
    assert 'subject' not in event and 'body' not in event and 'sender' not in event


def test_ambiguous_same_company_title_routes_to_review():
    event=normalize_response(message(),[app('one'),app('two')])
    assert event['application_id'] is None and event['match_status']=='NEEDS_REVIEW'
    assert set(event['candidate_application_ids'])=={'one','two'}


def test_company_only_match_cannot_modify_application():
    event=normalize_response(message(body='Acme received your application.'),[app()])
    assert event['match_status']=='NEEDS_REVIEW'


def test_requisition_without_company_thread_or_contact_requires_review():
    application={**app(), 'requisition_id':'1234'}
    event=normalize_response(message(body='Your application 1234 was received by another organization.'),[application])
    assert event['match_status']=='NEEDS_REVIEW' and event['application_id'] is None
    verified=normalize_response(message(body='Acme received your application for requisition 1234.'),[application])
    assert verified['match_status']=='MATCHED'


def test_duplicate_message_stable_event_and_unknown_content_review():
    first=normalize_response(message(),[app()])
    second=normalize_response(message(),[app()])
    assert first['id']==second['id'] and first['application_id']=='app1'
    unknown=normalize_response(message(subject='Monthly news',body='Offers on a new product.'),[app(thread='t1')])
    assert unknown['type']=='UNKNOWN' and unknown['match_status']=='NEEDS_REVIEW'


def test_scoped_gmail_search_get_only_and_limits(monkeypatch,tmp_path):
    client=GmailReadOnly(tmp_path/'client.json',private_dir=tmp_path)
    calls=[]
    def get(url,params):
        calls.append((url,params))
        return {'messages':[{'id':'abc123','threadId':'t1'}],'nextPageToken':'more'} if url==MESSAGES_URL else message()
    monkeypatch.setattr(client,'_message_get',get)
    with pytest.raises(OAuthSetupError,match='SCOPED_MAIL_PURPOSE'): client.search_messages(purpose='all')
    with pytest.raises(OAuthSetupError,match='SAMPLE_LIMIT'): client.search_messages(purpose='linkedin_alerts',max_messages=11)
    with pytest.raises(OAuthSetupError,match='SCOPED_SEARCH'): client.get_message('abc123',purpose='linkedin_alerts')
    result=client.search_messages(purpose='linkedin_alerts')
    assert result['has_more'] and 'newer_than:7d' in calls[0][1]['q'] and 'from:(linkedin.com)' in calls[0][1]['q']
    assert client.get_message('abc123',purpose='linkedin_alerts')['id']=='abc123'
    assert calls[1][1]['format']=='full'
    with pytest.raises(OAuthSetupError,match='SCOPED_SEARCH'): client.get_message('different',purpose='linkedin_alerts')
    with pytest.raises(OAuthSetupError,match='SCOPED_SEARCH'): client.get_message('abc123',purpose='application_responses')


def test_mail_cache_reuses_raw_message_and_returns_metadata_without_contents(tmp_path):
    class FakeGmail:
        reads=0
        def search_messages(self,**kwargs):
            return {'messages':[{'id':'abc123','threadId':'t1'}],'has_more':False}
        def get_message(self,id,**kwargs):
            self.reads+=1
            return message(body='Acme received your application for Backend Engineer. private@example.test')
    gmail=FakeGmail()
    first=V2Mail(tmp_path,gmail).sync_responses([app()])
    second=V2Mail(tmp_path,gmail).sync_responses([app()])
    assert gmail.reads==1 and second['metadata']['cache_hits']==1
    assert first['events'][0]['id']==second['events'][0]['id']
    assert 'private@example.test' not in json.dumps(first)
    assert first['metadata']['mailbox_mutations']==0 and first['metadata']['model_calls']==0
    assert list((tmp_path/'v2-mail').glob('*.json'))
