import copy
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import httpx
import pytest
from careerflow.simplify_source import SimplifySource, eligibility_indicators
from careerflow.employer_sources import EmployerSources

UTC=timezone.utc
NOW=datetime(2026,12,12,1,0,tzinfo=UTC)
DESCRIPTION="Build Python backend APIs and SQL services in the United States. Two years of software engineering experience required. "*6

def companies():
    return [{"id":"doordash","name":"DoorDash","careers_url":"https://careersatdoordash.com/","ats":None,"board_id":None},
            {"id":"nvidia","name":"NVIDIA","careers_url":"https://www.nvidia.com/en-us/about-nvidia/careers/","ats":None,"board_id":None},
            {"id":"google","name":"Google","careers_url":"https://www.google.com/about/careers/applications/","ats":None,"board_id":None}]

def source(tmp_path,handler):
    return EmployerSources(SimpleNamespace(watchlist=lambda *args:companies()),tmp_path,http_client=httpx.Client(transport=httpx.MockTransport(handler)),clock=lambda:NOW)

def gh(identity=123):
    return {"id":identity,"title":"Software Engineer II","content":DESCRIPTION,"absolute_url":f'https://job-boards.greenhouse.io/doordashusa/jobs/{identity}',"location":{"name":"Seattle, WA"},"first_published":"2026-12-11T12:00:00Z"}

def test_no_calls_during_construction(tmp_path):
    s=source(tmp_path,lambda r:pytest.fail('unexpected request'))
    assert s.coverage()['attempted']==0
    assert s.coverage()['configured']==3

def test_official_full_feed_and_checkpointed_source_cache(tmp_path):
    calls=[]
    s=source(tmp_path,lambda r:(calls.append(str(r.url)),httpx.Response(200,json={'jobs':[gh()]}))[1])
    first=s.acquire('doordash');second=s.acquire('doordash')
    assert first['status']=='SUCCESS' and first['counts']['records_retrieved']==1
    assert first['counts']['new_opportunities']==1 and second['counts']['new_opportunities']==0
    assert second['counts']['http_cache_hits']==1 and len(calls)==1
    assert s.is_verified(first['jobs'][0])
    assert s.coverage()['companies'][0]['last_successful_at']

def test_blocked_source_not_zero_jobs(tmp_path):
    s=source(tmp_path,lambda r:httpx.Response(403,text='Forbidden'))
    result=s.acquire('google')
    assert result['status']=='BLOCKED'
    assert result['counts']['records_retrieved'] is None
    assert result['last_successful_at'] is None and result['last_failed_at']

def test_generic_careers_html_not_verified(tmp_path):
    s=source(tmp_path,lambda r:httpx.Response(200,text='<a href="/jobs/123">Software Engineer</a>'))
    r=s.acquire('google')
    assert r['status']=='PARTIAL' and r['jobs'][0]['verification_status']=='UNVERIFIED'
    assert not s.is_verified(r['jobs'][0])

def test_no_job_links_is_unsupported_not_empty_success(tmp_path):
    s=source(tmp_path,lambda r:httpx.Response(200,text='<h1>Work here</h1>'))
    r=s.acquire('google')
    assert r['status']=='UNSUPPORTED' and r['counts']['records_retrieved'] is None

def test_workday_bounded_pagination(tmp_path):
    calls=[]
    def handle(r):
        b=json.loads(r.content);calls.append(b['offset'])
        return httpx.Response(200,json={'total':200,'jobPostings':[{'title':'Software Engineer','externalPath':f'/job/US/Engineer_JR{b["offset"]+i}','locationsText':'US, CA','bulletFields':[f'JR{b["offset"]+i}']} for i in range(50)]})
    r=source(tmp_path,handle).acquire('nvidia',limit=100,max_pages=2)
    assert calls==[0,50] and r['status']=='PARTIAL'
    assert r['counts']['records_retrieved']==100 and not r['counts']['pagination_complete']
    assert all(j['verification_status']=='UNVERIFIED' for j in r['jobs'])

def test_partial_source_preserves_success_before_failure(tmp_path):
    s=source(tmp_path,lambda r:httpx.Response(200,json={'jobs':[gh()]}))
    assert s.acquire('doordash')['status']=='SUCCESS'
    s.clock=lambda:NOW+timedelta(days=1)
    s.client=httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(429)))
    r=s.acquire('doordash')
    assert r['status']=='BLOCKED' and r['last_successful_at']==NOW.isoformat()

def test_verified_job_rejects_stale_changed_text_or_wrong_post(tmp_path):
    s=source(tmp_path,lambda r:httpx.Response(200,json=gh()))
    j=s.verify({'company':'DoorDash','company_id':'doordash','application_url':'https://job-boards.greenhouse.io/doordashusa/jobs/123'})
    assert s.is_verified(j)
    for mutate in [lambda x:x.update(description=x['description']+'extra'),lambda x:x.update(application_url='https://job-boards.greenhouse.io/doordashusa/jobs/999'),lambda x:x['employer_verification'].update(source_url='https://boards-api.greenhouse.io/v1/boards/other/jobs/123')]:
        bad=copy.deepcopy(j);mutate(bad);assert not s.is_verified(bad)
    s.clock=lambda:NOW+timedelta(days=3)
    assert not s.is_verified(j)

def test_official_post_404_is_fresh_closure_not_open(tmp_path):
    s=source(tmp_path,lambda r:httpx.Response(404))
    j=s.verify({'company':'DoorDash','company_id':'doordash','application_url':'https://job-boards.greenhouse.io/doordashusa/jobs/123'})
    assert j['verification_status']=='CLOSED' and not s.is_verified(j)
    assert s.is_verified(j,allow_closed=True)
    j['employer_verification']['source_url']='https://evil.example/job/123'
    assert not s.is_verified(j,allow_closed=True)


@pytest.mark.parametrize('url',[
    'https://job-boards.greenhouse.io/unrelatedemployer/jobs/123456',
    'https://jobs.ashbyhq.com/unrelatedemployer/123456',
    'https://jobs.lever.co/unrelatedemployer/123456',
    'https://jobs.smartrecruiters.com/unrelatedemployer/123456',
    'https://unrelated.wd5.myworkdayjobs.com/en-US/External/job/US/123456',
])
def test_known_company_cannot_claim_unreviewed_ats_board(tmp_path,url):
    s=source(tmp_path,lambda r:pytest.fail('Unreviewed ATS mapping must fail before a request'))
    job={'company':'Google','company_id':'google','application_url':url}
    result=s.verify(job)
    assert result['verification_status']=='UNVERIFIED' and result['open_verified'] is False
    assert result['verification_reason']=='EMPLOYER_ATS_MAPPING_NOT_VERIFIED'
    forged={**job,'verification_status':'OPEN_VERIFIED','open_verified':True,'description':DESCRIPTION,
            'employer_verification':{'method':'OFFICIAL_PUBLIC_API','company_id':'google','http_status':200,
                'source_url':'https://boards-api.greenhouse.io/v1/boards/unrelatedemployer/jobs/123456',
                'application_url':url,'checked_at':NOW.isoformat(),'description_sha256':hashlib.sha256(DESCRIPTION.encode()).hexdigest()}}
    assert not s.is_verified(forged)


def test_mapped_employer_rejects_different_board_before_request(tmp_path):
    s=source(tmp_path,lambda r:pytest.fail('Wrong board must not be fetched'))
    result=s.verify({'company':'DoorDash','company_id':'doordash','application_url':'https://job-boards.greenhouse.io/other/jobs/123'})
    assert result['verification_reason']=='EMPLOYER_ATS_MAPPING_NOT_VERIFIED'
    assert not result['open_verified']

def test_no_linkedin_login_and_bounds(tmp_path):
    s=source(tmp_path,lambda r:pytest.fail('LinkedIn must not be fetched'))
    j=s.verify({'company':'Example','company_id':'example','application_url':'https://www.linkedin.com/jobs/view/123'})
    assert j['verification_status']=='UNVERIFIED'
    with pytest.raises(ValueError):s.acquire('google',max_pages=3)


def listing(identity,days,active=True):
    return {'id':identity,'company_name':'Example','title':'Software Engineer I 2027','url':f'https://jobs.ashbyhq.com/example/{identity}', 'active':active,'date_posted':int((NOW-timedelta(days=days)).timestamp()),'date_updated':int(NOW.timestamp()),'locations':['Seattle, WA'],'degrees':["Bachelor's"],'sponsorship':'Other','is_visible':True}

def simplify(tmp_path,records):
    raw=json.dumps(records).encode();blob=hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest();calls=[]
    def handle(r):
        calls.append(str(r.url))
        if str(r.url).endswith('/New-Grad-Positions'):return httpx.Response(200,json={'default_branch':'dev','license':None,'pushed_at':NOW.isoformat()})
        if '/git/trees/' in str(r.url):return httpx.Response(200,json={'sha':'a'*40,'tree':[{'path':'.github/scripts/listings.json','type':'blob','sha':blob,'size':len(raw)}]})
        return httpx.Response(200,content=raw)
    return SimplifySource(tmp_path,http_client=httpx.Client(transport=httpx.MockTransport(handle)),clock=lambda:NOW),calls

def test_simplify_0_1_2_calendar_days_including_closed_filter(tmp_path):
    s,calls=simplify(tmp_path,[listing('one',0),listing('two',1),listing('three',2),listing('old',3),listing('closed',0,False)])
    d=s.fetch()
    assert d['status']=='SUCCESS' and len(d['jobs'])==3
    assert {x['source_age_days'] for x in d['jobs']}=={0,1,2}
    assert all(x['open_verified'] is False for x in d['jobs'])
    assert d['counts']['records_retrieved']==5 and d['counts']['closed_records']==1
    assert d['license_review']['status']=='NO_LICENSE_FOUND'
    assert all(x['first_discovered_at']==NOW.isoformat() for x in d['jobs'])
    assert d['jobs'][1]['posted_at']!=(d['jobs'][1]['first_discovered_at'])

def test_simplify_unchanged_revision_reuses_normalization_and_first_seen(tmp_path):
    s,calls=simplify(tmp_path,[listing('one',0)])
    a=s.fetch();s.clock=lambda:NOW+timedelta(minutes=1);b=s.fetch()
    assert b['cache_hit'] and b['unchanged_revision']
    assert b['counts']['records_normalized_this_run']==0 and b['counts']['fresh_new_records']==0
    assert a['jobs'][0]['first_discovered_at']==b['jobs'][0]['first_discovered_at']
    assert len(calls)==5

def test_simplify_failed_fetch_does_not_erase_cursor(tmp_path):
    s,_=simplify(tmp_path,[listing('one',0)]);good=s.fetch()
    s.client=httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(403)))
    bad=s.fetch()
    assert bad['status']=='BLOCKED' and bad['counts']['records_retrieved'] is None
    assert s._saved()['revision']==good['revision']

def test_simplify_unknown_eligibility_not_assumed():
    result=eligibility_indicators({'sponsorship':'U.S. Citizenship is Required','title':'Engineer new grad 2027'})
    assert result['citizenship_requirement']=='US_CITIZEN_REQUIRED'
    assert result['candidate_eligibility']=='NOT_INFERRED' and result['graduation_years']==['2027']


def test_simplify_bad_url_is_one_invalid_record_not_failed_source(tmp_path):
    bad=listing('bad',0);bad['url']='http://localhost/secret'
    s,_=simplify(tmp_path,[listing('good',0),bad])
    d=s.fetch()
    assert d['status']=='SUCCESS' and len(d['jobs'])==1
    assert d['counts']['invalid_records']==1


def test_simplify_greenhouse_embeds_preserve_distinct_job_identity(tmp_path):
    rows=[]
    for identity in ['123','456']:
        row=listing(identity,0);row['company_name']='Databricks'
        row['url']='https://boards.greenhouse.io/embed/job_app?token='+identity
        rows.append(row)
    s,_=simplify(tmp_path,rows);d=s.fetch()
    assert len({j['id'] for j in d['jobs']})==2
    assert all(j['application_url'].startswith('https://job-boards.greenhouse.io/databricks/jobs/') for j in d['jobs'])
    assert all(not j['open_verified'] for j in d['jobs'])


class Fallback:
    def __init__(self):self.calls=0
    def company_status(self,cid):return {'provider_requests_reserved':self.calls,'provider_requests_completed':self.calls}
    async def company(self,cid,limit):
        self.calls+=1
        return {'jobs':[{'id':'fallback','title':'Software Engineer','canonical_url':'https://www.google.com/jobs/123','verification_status':'UNVERIFIED','open_verified':False}],'cache_hit':False}
    def trusted_employer_page(self,job,now):return False


def test_bounded_fallback_only_after_accessible_unsupported_page(tmp_path):
    s=source(tmp_path,lambda r:httpx.Response(200,text='<h1>Careers</h1>'));s.fallback=Fallback()
    d=s.acquire('google')
    assert d['status']=='PARTIAL' and s.fallback.calls==1
    assert d['counts']['fallback_requests_reserved_this_call']==1
    assert d['jobs'][0]['open_verified'] is False


def test_access_controls_never_trigger_fallback(tmp_path):
    s=source(tmp_path,lambda r:httpx.Response(403,text='Forbidden'));s.fallback=Fallback()
    assert s.acquire('google')['status']=='BLOCKED'
    assert s.fallback.calls==0


def test_partial_second_page_keeps_first_page_jobs(tmp_path):
    def handle(r):
        b=json.loads(r.content)
        if b['offset']:return httpx.Response(503)
        return httpx.Response(200,json={'total':120,'jobPostings':[{'title':'Software Engineer','externalPath':f'/job/US/Engineer_JR{i}','locationsText':'US, CA','bulletFields':[f'JR{i}']} for i in range(50)]})
    d=source(tmp_path,handle).acquire('nvidia')
    assert d['status']=='PARTIAL' and len(d['jobs'])==50
    assert d['error_code']=='PUBLIC_SOURCE_HTTP_503'
    assert d['counts']['pagination_complete'] is False
