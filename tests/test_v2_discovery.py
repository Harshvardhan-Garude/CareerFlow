import asyncio
import httpx
import pytest

from careerflow.v2_discovery import V2Discovery, DiscoveryError, canonical_url, normalize_job, deduplicate


def test_confirmed_watchlist_and_demo_companies_are_distinct(tmp_path):
    discovery = V2Discovery(tmp_path)
    rows = discovery.watchlist()
    assert len(rows) == 30
    assert len([row for row in rows if row['origin'] == 'recovered_starter']) == 25
    assert {row['name'] for row in rows if row['origin'] == 'recovered_sheet'} == {'Stripe','Databricks','Snowflake','Workday','Qualcomm'}
    assert {row['id'] for row in discovery.demo_companies()} == {'airbnb','anthropic','ramp','palantir'}
    assert 'anthropic' not in {row['id'] for row in rows}
    assert next(row for row in rows if row['id']=='google')['board_id'] is None


def test_canonical_url_dedupe_preserves_job_identity_and_source_provenance():
    one = normalize_job({'title':'Engineer','company':'Acme','requisition_id':'R1','url':'https://example.com/jobs/1?utm_source=mail&jobId=1'}, source='linkedin_alert')
    two = normalize_job({'title':'Engineer','company':'Acme','requisition_id':'R1','url':'https://example.com/jobs/1?jobId=1','description':'Complete description'}, source='greenhouse', verification_status='OPEN_VERIFIED')
    result = deduplicate([one,two])
    assert len(result)==1 and result[0]['open_verified']
    assert len(result[0]['provenance'])==2
    assert result[0]['description']=='Complete description'
    assert canonical_url('https://www.linkedin.com/comm/jobs/view/123?trk=email') == 'https://www.linkedin.com/jobs/view/123'


@pytest.mark.parametrize('url',['http://127.0.0.1/x','file:///etc/passwd','https://user:pass@example.com/a'])
def test_canonical_urls_reject_private_or_credential_destinations(url):
    with pytest.raises(DiscoveryError): canonical_url(url)


def test_mail_wrapper_query_credentials_never_reach_retrieval(tmp_path):
    from urllib.parse import quote
    destination='https://careers.example.com/jobs/42?jobId=42&email=candidate%40example.com&token=private&sessionId=secret'
    wrapped='https://www.linkedin.com/safety/go?url='+quote(destination,safe='')
    seen=[]
    class Fake:
        async def scrape(self,url):
            seen.append(url)
            return {'documents':[{'url':url,'markdown':'Public job description'}]}
    job=normalize_job({'title':'Engineer','url':wrapped},source='linkedin_alert',source_url=wrapped)
    asyncio.run(V2Discovery(tmp_path,retrieval=Fake()).retrieve_job(job))
    assert seen==['https://careers.example.com/jobs/42?jobId=42']
    assert job['source_url']==seen[0] and job['provenance'][0]['source_url']==seen[0]


def test_company_configuration_cannot_forge_verified_provenance(tmp_path):
    row=V2Discovery(tmp_path).configure_company({'name':'Example','careers_url':'https://careers.example.com','origin':'verified_demo',
                                                'verification_status':'VERIFIED','last_successful_at':'2026-12-11','secret':'private'})
    assert row['origin']=='user_configured' and row['verification_status']=='CONFIGURED'
    assert not row.get('last_successful_at') and 'secret' not in row


def test_manual_text_is_local_unverified_and_full_description_retained(tmp_path):
    full='Backend Engineer\nRequirements\nPython and SQL\n'+'Full description. '*1500
    job=asyncio.run(V2Discovery(tmp_path).manual(description=full,company='Example'))
    assert job['description']==full and job['mode']=='LOCAL'
    assert not job['open_verified'] and job['requirements_classified']
    assert job['requirements']==['Python','SQL']


@pytest.mark.parametrize('company,payload,host',[
    ('ramp',{'jobs':[{'id':'r1','title':'Backend Engineer','isListed':True,'descriptionPlain':'Requirements\nPython\nFull details','location':'NY','jobUrl':'https://jobs.ashbyhq.com/ramp/r1'},
                     {'id':'hidden','title':'Secret','isListed':False,'descriptionPlain':'hidden','jobUrl':'https://jobs.ashbyhq.com/ramp/hidden'}]},'api.ashbyhq.com'),
    ('palantir',[{'id':'p1','text':'Software Engineer','descriptionPlain':'Full description','lists':[{'text':'Requirements','content':'<li>Python</li>'}],
                 'additionalPlain':'Additional details','hostedUrl':'https://jobs.lever.co/palantir/p1','categories':{'location':'NY'}}],'api.lever.co'),
])
def test_public_ats_full_descriptions_and_verified_open(tmp_path,company,payload,host):
    def respond(request):
        assert request.method=='GET' and request.url.host==host
        return httpx.Response(200,json=payload)
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        discovery=V2Discovery(tmp_path,http_client=client)
        jobs=asyncio.run(discovery.discover_company(company,limit=2))
    assert len(jobs)==1 and jobs[0]['open_verified']
    assert 'Full' in jobs[0]['description'] and jobs[0]['requirements']==['Python']
    record=next(row for row in discovery.watchlist(True) if row['id']==company)
    assert record['last_successful_at'] and record['last_attempted_at']


def test_greenhouse_discovery_reuses_existing_provider(tmp_path):
    body={'jobs':[{'id':1,'title':'Backend Engineer','content':'<h2>Requirements</h2><p>Python</p>',
                   'absolute_url':'https://careers.airbnb.com/positions/1?gh_jid=1'}]}
    with httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(200,json=body))) as client:
        jobs=asyncio.run(V2Discovery(tmp_path,http_client=client).discover_company('airbnb',1))
    assert jobs[0]['company']=='Airbnb' and jobs[0]['provider']=='greenhouse'
    assert jobs[0]['open_verified']


def test_search_and_public_page_are_not_claimed_confirmed_open(tmp_path):
    class FakeRetrieval:
        async def search(self,query,limit):
            return {'documents':[{'url':'https://example.com/jobs/1','title':'Backend Engineer','description':'Search snippet'}]}
        async def scrape(self,url):
            return {'documents':[{'url':url,'markdown':'# Backend Engineer\nComplete public description'}]}
    discovery=V2Discovery(tmp_path,retrieval=FakeRetrieval())
    jobs=asyncio.run(discovery.startups(1))
    assert jobs[0]['verification_status']=='UNVERIFIED'
    fetched=asyncio.run(discovery.retrieve_job(jobs[0]))
    assert fetched['verification_status']=='SOURCE_RETRIEVED' and not fetched['open_verified']


def test_linkedin_posting_is_not_scraped(tmp_path):
    class NoScrape:
        async def scrape(self,url): pytest.fail('Never scrape authenticated LinkedIn')
    job=asyncio.run(V2Discovery(tmp_path,retrieval=NoScrape()).manual(url='https://www.linkedin.com/jobs/view/123'))
    assert job['verification_status']=='UNVERIFIED'


def test_missing_ats_posting_is_closed_and_api_error_does_not_fallback(tmp_path):
    with httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(404))) as client:
        result=asyncio.run(V2Discovery(tmp_path,http_client=client).manual(url='https://jobs.lever.co/palantir/abc'))
    assert result['verification_status']=='CLOSED'
    with httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(503))) as client:
        with pytest.raises(DiscoveryError) as error:
            asyncio.run(V2Discovery(tmp_path,http_client=client).discover_company('ramp'))
        assert error.value.retryable


def test_unknown_policy_keeps_numeric_restrictions_unknown(tmp_path):
    policy=asyncio.run(V2Discovery(tmp_path).research_policy({'company_id':'unreviewed','description':'Employees can provide referrals.'}))
    assert policy['status']=='UNKNOWN' and policy['limits']['application_limit'] is None
    assert policy['referral_before_apply'] is None and policy['research_excerpt']
