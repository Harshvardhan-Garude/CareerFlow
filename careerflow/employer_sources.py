"""Bounded official employer acquisition with persisted source coverage.

This adapter overlays reviewed source mappings on the existing company registry;
it never creates a duplicate watchlist. All network operations are synchronous
activities, never orchestrator code. A blocked landing page is not a zero-job
result. Source records and descriptions stay local.
"""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit, parse_qsl
import asyncio
import copy
import hashlib
import json
import re
import sqlite3
import threading
import httpx
from .providers import html_text
from .retrieval import _public_url
from .v2_discovery import normalize_job, canonical_url, ats_identity, company_key, DiscoveryError

UTC=timezone.utc
ROLE=re.compile(r"engineer|developer|machine.learning|applied.ai|data.scien|customer.engineer",re.I)
SENIOR=re.compile(r"\b(?:staff|principal|director|manager|intern|internship|senior|lead|distinguished)\b",re.I)
RESTRICTED=re.compile(r"captcha|verify (?:that )?you are human|access denied|sign in to (?:view|continue)",re.I)
MAX_BYTES=15_000_000
# Source mappings reviewed against current employer-branded ATS pages and the
# observed public postings linked by Simplify. These are retrieval configuration,
# not claims that the corresponding current request succeeds.
MAPPINGS={
 "airbnb":{"kind":"greenhouse","board":"airbnb","evidence":"https://careers.airbnb.com/positions/"},
 "doordash":{"kind":"greenhouse","board":"doordashusa","evidence":"https://job-boards.greenhouse.io/doordashusa"},
 "stripe":{"kind":"greenhouse","board":"stripe","evidence":"https://stripe.com/jobs/search"},
 "databricks":{"kind":"greenhouse","board":"databricks","evidence":"https://www.databricks.com/company/careers/open-positions"},
 "pinterest":{"kind":"greenhouse","board":"pinterest","evidence":"https://www.pinterestcareers.com/jobs/"},
 "snowflake":{"kind":"ashby","board":"snowflake","evidence":"https://jobs.ashbyhq.com/snowflake"},
 "nvidia":{"kind":"workday","host":"nvidia.wd5.myworkdayjobs.com","tenant":"nvidia","site":"NVIDIAExternalCareerSite"},
 "adobe":{"kind":"workday","host":"adobe.wd5.myworkdayjobs.com","tenant":"adobe","site":"external_experienced"},
 "salesforce":{"kind":"workday","host":"salesforce.wd12.myworkdayjobs.com","tenant":"salesforce","site":"External_Career_Site"},
 "palo-alto-networks":{"kind":"workday","host":"paloaltonetworks.wd5.myworkdayjobs.com","tenant":"paloaltonetworks","site":"panwexternalcareers"},
 "visa":{"kind":"workday","host":"visa.wd5.myworkdayjobs.com","tenant":"visa","site":"Visa"},
 "capital-one":{"kind":"workday","host":"capitalone.wd12.myworkdayjobs.com","tenant":"capitalone","site":"Capital_One"},
 "workday":{"kind":"workday","host":"workday.wd5.myworkdayjobs.com","tenant":"workday","site":"Workday"},
 "servicenow":{"kind":"smartrecruiters","board":"ServiceNow","evidence":"https://jobs.smartrecruiters.com/ServiceNow"},
 "linkedin":{"kind":"smartrecruiters","board":"LinkedIn3","evidence":"https://jobs.smartrecruiters.com/LinkedIn3"},
}


def _date(value):
    try:
        parsed=datetime.fromisoformat(str(value).replace("Z","+00:00"))
        return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
    except (ValueError,TypeError):
        return None


class PublicSourceError(ValueError):
    def __init__(self,code,status=None):
        self.code,self.status=code,status
        super().__init__(code)


class Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True);self.links=[];self.current=None;self.scripts=[];self.script=None
    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if tag=='a' and attrs.get('href'):self.current=[attrs['href'],[]]
        if tag=='script' and attrs.get('type')=='application/ld+json':self.script=[]
    def handle_data(self,data):
        if self.current:self.current[1].append(data)
        if self.script is not None:self.script.append(data)
    def handle_endtag(self,tag):
        if tag=='a' and self.current:
            self.links.append((self.current[0],''.join(self.current[1]).strip()));self.current=None
        if tag=='script' and self.script is not None:
            try:self.scripts.append(json.loads(''.join(self.script)))
            except (ValueError,TypeError):pass
            self.script=None


class EmployerSources:
    def __init__(self,v2_discovery,directory,http_client=None,fallback=None,clock=None):
        self.source=v2_discovery;self.directory=Path(directory);self.directory.mkdir(parents=True,exist_ok=True)
        self.path=self.directory/'employers.sqlite3';self.client=http_client;self.fallback=fallback
        self.clock=clock or (lambda:datetime.now(UTC));self._lock=threading.RLock()
        with sqlite3.connect(self.path) as db:
            db.executescript("CREATE TABLE IF NOT EXISTS coverage(company_id TEXT PRIMARY KEY,data TEXT); CREATE TABLE IF NOT EXISTS requests(key TEXT PRIMARY KEY,data TEXT); CREATE TABLE IF NOT EXISTS seen(company_id TEXT,identity TEXT,first_seen TEXT,PRIMARY KEY(company_id,identity));")

    def watchlist(self,include_demo=False):
        return self.source.watchlist(include_demo)

    def _company(self,cid):
        company=next((c for c in self.watchlist(True) if c['id']==company_key(cid)),None)
        if not company:raise PublicSourceError('COMPANY_NOT_CONFIGURED')
        return company

    def _spec(self,company):
        if company['id'] in MAPPINGS:return dict(MAPPINGS[company['id']])
        if company.get('ats') in {'greenhouse','ashby','lever','lever-eu'}:
            return {'kind':company['ats'],'board':company['board_id'],'evidence':company['careers_url']}
        return {'kind':'public_html','url':company['careers_url'],'evidence':company['careers_url']}

    def _request(self,url,body=None,cache_seconds=21600):
        _public_url(url)  # Validate destinations, retaining explicit adapter query parameters.
        key=hashlib.sha256(json.dumps([url,body],sort_keys=True).encode()).hexdigest()
        with sqlite3.connect(self.path) as db:
            row=db.execute('SELECT data FROM requests WHERE key=?',(key,)).fetchone()
        if row:
            value=json.loads(row[0]);when=_date(value.get('checked_at'))
            if when and when+timedelta(seconds=cache_seconds)>self.clock():
                return {**value,'cache_hit':True}
        own=self.client is None;client=self.client or httpx.Client(timeout=12,follow_redirects=False,trust_env=False)
        try:
            r=client.post(url,json=body,timeout=12,follow_redirects=False) if body is not None else client.get(url,timeout=12,follow_redirects=False)
            # Follow only ordinary public redirects, without credentials or bypass.
            for _ in range(3):
                if not r.is_redirect:break
                url=_public_url(urljoin(url,r.headers.get('location','')))
                r=client.get(url,timeout=12,follow_redirects=False)
            if len(r.content)>MAX_BYTES:raise PublicSourceError('SOURCE_RESPONSE_TOO_LARGE')
            text=r.text
            if r.status_code in {401,403,429} or (r.status_code==200 and RESTRICTED.search(text[:12000])):
                raise PublicSourceError('ACCESS_RESTRICTED' if r.status_code!=429 else 'RATE_LIMITED',r.status_code)
            if r.status_code in {404,410}:raise PublicSourceError('SOURCE_NOT_FOUND',r.status_code)
            if r.status_code!=200:raise PublicSourceError('PUBLIC_SOURCE_HTTP_'+str(r.status_code),r.status_code)
            value={'url':url,'text':text,'http_status':200,'checked_at':self.clock().isoformat(),'cache_hit':False}
            with sqlite3.connect(self.path) as db:db.execute('INSERT INTO requests VALUES(?,?) ON CONFLICT(key) DO UPDATE SET data=excluded.data',(key,json.dumps(value)))
            return value
        except httpx.HTTPError:
            raise PublicSourceError('PUBLIC_SOURCE_UNAVAILABLE') from None
        finally:
            if own:client.close()

    def _json(self,url,body=None):
        reply=self._request(url,body)
        try: data=json.loads(reply['text'])
        except ValueError:raise PublicSourceError('PUBLIC_SOURCE_SCHEMA_CHANGED') from None
        return data,reply

    def _endpoint(self,spec):
        kind=spec['kind'];board=spec.get('board')
        if kind=='greenhouse':return f'https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true'
        if kind=='ashby':return f'https://api.ashbyhq.com/posting-api/job-board/{board}'
        if kind in {'lever','lever-eu'}:return f"https://api.{'eu.' if kind=='lever-eu' else ''}lever.co/v0/postings/{board}?mode=json"
        if kind=='workday':return f"https://{spec['host']}/wday/cxs/{spec['tenant']}/{spec['site']}/jobs"
        if kind=='smartrecruiters':return f'https://api.smartrecruiters.com/v1/companies/{board}/postings'
        return spec['url']

    def _normal(self,record,company,kind,source,reply,full=False):
        result=normalize_job(record,source=kind,source_url=source,company=company['name'],company_id=company['id'],
                             verification_status='OPEN_VERIFIED' if full else 'UNVERIFIED')
        result.update(retrieved_at=reply['checked_at'],last_seen_at=reply['checked_at'],active=True)
        if full:
            result['employer_verification']={'method':'OFFICIAL_PUBLIC_API','http_status':200,'source_url':source,
                                             'checked_at':reply['checked_at'],'company_id':company['id'],
                                             'application_url':result['application_url'],
                                             'description_sha256':hashlib.sha256(result['description'].encode()).hexdigest()}
        return result

    def _acquire_api(self,company,spec,max_pages):
        kind=spec['kind'];url=self._endpoint(spec);jobs=[];pages=0;total=None;cache_hits=0;partial_error=None
        if kind in {'greenhouse','ashby','lever','lever-eu'}:
            data,reply=self._json(url);pages=1;cache_hits=int(reply['cache_hit'])
            records=data.get('jobs') if isinstance(data,dict) else data
            if not isinstance(records,list):raise PublicSourceError('PUBLIC_SOURCE_SCHEMA_CHANGED')
            total=len(records)
            for r in records:
                if kind=='greenhouse':
                    record={'title':r.get('title'),'description':html_text(r.get('content','')),'source_post_id':str(r.get('id')),'requisition_id':str(r.get('requisition_id') or r.get('internal_job_id') or r.get('id')),'url':r.get('absolute_url'),'location':(r.get('location') or {}).get('name'),'posted_at':r.get('first_published'),'source_updated_at':r.get('updated_at')}
                elif kind=='ashby':
                    if r.get('isListed') is False:continue
                    record={'title':r.get('title'),'description':r.get('descriptionPlain') or html_text(r.get('descriptionHtml','')),'source_post_id':r.get('id'),'requisition_id':r.get('id'),'url':r.get('jobUrl') or r.get('applyUrl'),'location':r.get('location'),'posted_at':r.get('publishedAt'),'workplace_type':r.get('workplaceType')}
                else:
                    record={'title':r.get('text'),'description':r.get('descriptionPlain','')+'\n'+'\n'.join(html_text(x.get('content','')) for x in r.get('lists',[])),'source_post_id':r.get('id'),'requisition_id':r.get('id'),'url':r.get('hostedUrl'),'location':(r.get('categories') or {}).get('location'),'posted_at':datetime.fromtimestamp(r['createdAt']/1000,UTC).isoformat() if r.get('createdAt') else None}
                if record.get('title') and record.get('url'):
                    jobs.append(self._normal(record,company,kind,url,reply,len(record.get('description',''))>=300))
        elif kind in {'workday','smartrecruiters'}:
            for page in range(max_pages):
                offset=page*50
                try:
                    if kind=='workday':data,reply=self._json(url,{'appliedFacets':{},'limit':50,'offset':offset,'searchText':'engineer'})
                    else:data,reply=self._json(url+f'?limit=50&offset={offset}&q=engineer')
                except PublicSourceError as exc:
                    if not jobs:raise
                    partial_error=exc.code;break
                pages+=1;cache_hits+=int(reply['cache_hit']);records=data.get('jobPostings') if kind=='workday' else data.get('content')
                if not isinstance(records,list):raise PublicSourceError('PUBLIC_SOURCE_SCHEMA_CHANGED')
                total=data.get('total') if kind=='workday' else data.get('totalFound')
                for r in records:
                    if kind=='workday':
                        path=r.get('externalPath','');record={'title':r.get('title'),'url':f"https://{spec['host']}/en-US/{spec['site']}"+path,'location':r.get('locationsText'),'source_post_id':path,'requisition_id':next(iter(r.get('bulletFields',[])),None),'posted_at':None,'source_relative_posted':r.get('postedOn')}
                    else:
                        record={'title':r.get('name'),'url':r.get('ref') or f"https://jobs.smartrecruiters.com/{spec['board']}/{r.get('id')}",'location':', '.join(str((r.get('location') or {}).get(k,'')) for k in ['city','region','country']),'source_post_id':r.get('id'),'requisition_id':r.get('id'),'posted_at':r.get('releasedDate')}
                        record['url']=f"https://jobs.smartrecruiters.com/{spec['board']}/{r.get('id')}"
                    if record.get('title') and r.get('externalPath',True):jobs.append(self._normal(record,company,kind,url,reply))
                if len(records)<50 or type(total) is int and offset+len(records)>=total:break
        return jobs,{'pages_requested':pages,'records_retrieved':len(jobs),'source_total':total,'pagination_complete':type(total) is int and len(jobs)>=total,'http_cache_hits':cache_hits,'partial_error_code':partial_error}

    def acquire(self,company_id,limit=100,max_pages=2):
        if type(limit) is not int or not 1<=limit<=200 or type(max_pages) is not int or not 1<=max_pages<=2:
            raise ValueError('BOUNDED_SOURCE_LIMIT_REQUIRED')
        company=self._company(company_id);spec=self._spec(company);stamp=self.clock().isoformat();url=self._endpoint(spec)
        old=next((x for x in self.coverage()['companies'] if x['company_id']==company['id']),{})
        result={'source_id':company['id'],'company_id':company['id'],'company':company['name'],'official_careers_url':company['careers_url'],'endpoint':url,'retrieval_method':spec['kind'],'checked_at':stamp,'last_attempted_at':stamp,'jobs':[],'status':'FAILED','error_code':None,'last_successful_at':old.get('last_successful_at'),'last_failed_at':old.get('last_failed_at')}
        try:
            if spec['kind']=='public_html':
                reply=self._request(url);parser=Links();parser.feed(reply['text']);jobs=[]
                for target,title in parser.links:
                    if not ROLE.search(title):continue
                    try:
                        target=canonical_url(urljoin(reply['url'],target))
                        host=urlsplit(target).hostname
                        if host!=urlsplit(reply['url']).hostname or not re.search(r'/job|/position|/opening|/career.*\d',urlsplit(target).path,re.I):continue
                        jobs.append(self._normal({'title':title,'url':target,'description':''},company,'public_html',reply['url'],reply))
                    except (ValueError,TypeError,DiscoveryError):continue
                measures={'pages_requested':1,'records_retrieved':len(jobs) if jobs else None,'source_total':None,'pagination_complete':False,'http_cache_hits':int(reply['cache_hit'])}
                status='PARTIAL' if jobs else 'UNSUPPORTED'
                if not jobs:result['error_code']='NO_SUPPORTED_PUBLIC_LISTINGS_ON_PAGE'
                if not jobs and self.fallback is not None:
                    # Only an accessible public page with no supported links
                    # may use the separately authorized bounded paid route.
                    before=self.fallback.company_status(company['id'])
                    try:
                        fallback=asyncio.run(self.fallback.company(company['id'],limit=min(limit,30)))
                        jobs=fallback.get('jobs',[])
                        after=self.fallback.company_status(company['id'])
                        measures.update(records_retrieved=len(jobs) if jobs else None,
                                        fallback_provider='firecrawl-direct',fallback_cache_hit=bool(fallback.get('cache_hit')),
                                        fallback_requests_reserved_this_call=max(0,after['provider_requests_reserved']-before['provider_requests_reserved']),
                                        fallback_requests_completed_this_call=max(0,after['provider_requests_completed']-before['provider_requests_completed']),
                                        fallback_window_usage=after)
                        status='PARTIAL' if jobs else 'UNSUPPORTED'
                        result['error_code']=None if jobs else 'NO_VERIFIABLE_PUBLIC_JOB_LINKS'
                        result['retrieval_method']='PUBLIC_HTML_THEN_BOUNDED_DIRECT_FIRECRAWL'
                    except Exception as exc:
                        code=getattr(exc,'code','PUBLIC_FALLBACK_UNAVAILABLE')
                        after=self.fallback.company_status(company['id'])
                        measures.update(fallback_provider='firecrawl-direct',fallback_requests_reserved_this_call=max(0,after['provider_requests_reserved']-before['provider_requests_reserved']),fallback_window_usage=after)
                        result['error_code']=code
                        status='BLOCKED' if code in {'AUTHENTICATION_FAILED','AUTHORIZATION_FAILED','CREDIT_EXHAUSTED','ACCESS_RESTRICTED','OUTCOME_UNRESOLVED'} else 'UNSUPPORTED'

            else:
                jobs,measures=self._acquire_api(company,spec,max_pages)
                status='SUCCESS' if measures['pagination_complete'] and not measures.get('partial_error_code') else 'PARTIAL'
                result['error_code']=measures.get('partial_error_code')
            jobs.sort(key=lambda j:(bool(ROLE.search(j.get('title',''))),not bool(SENIOR.search(j.get('title',''))),j.get('posted_at') or '',j.get('title') or ''),reverse=True)
            selected=jobs[:limit];new=0
            with sqlite3.connect(self.path) as db:
                for job in selected:
                    identity=job.get('canonical_url') or job['id'];row=db.execute('SELECT first_seen FROM seen WHERE company_id=? AND identity=?',(company['id'],identity)).fetchone()
                    first=row[0] if row else stamp;job['first_discovered_at']=first;job['new_since_previous']=row is None;new+=int(row is None)
                    db.execute('INSERT OR IGNORE INTO seen VALUES(?,?,?)',(company['id'],identity,first))
            result.update(status=status,jobs=selected,counts={**measures,'candidates_returned':len(selected),'new_opportunities':new,'bounded_candidate_limit':limit,'candidate_order':'ENGINEERING_TITLE_THEN_NONSENIOR_THEN_POSTING_DATE'},source_verification_status='OFFICIAL_ENDPOINT_READ' if spec['kind']!='public_html' else 'CAREERS_PAGE_ONLY')
            if status in {'SUCCESS','PARTIAL'}:result['last_successful_at']=stamp
            else:result['last_failed_at']=stamp
        except (PublicSourceError,ValueError,KeyError,TypeError,DiscoveryError) as exc:
            code=getattr(exc,'code',None) or 'PUBLIC_SOURCE_SCHEMA_CHANGED'
            result.update(status='BLOCKED' if code in {'ACCESS_RESTRICTED','RATE_LIMITED'} else 'UNSUPPORTED' if code=='SOURCE_NOT_FOUND' else 'FAILED',error_code=code,last_failed_at=stamp,counts={'records_retrieved':None,'candidates_returned':None,'new_opportunities':None,'pagination_complete':False},source_verification_status='NOT_VERIFIED')
        with sqlite3.connect(self.path) as db:db.execute('INSERT INTO coverage VALUES(?,?) ON CONFLICT(company_id) DO UPDATE SET data=excluded.data',(company['id'],json.dumps({k:v for k,v in result.items() if k!='jobs'})))
        return result

    def coverage(self):
        with sqlite3.connect(self.path) as db:saved={r[0]:json.loads(r[1]) for r in db.execute('SELECT company_id,data FROM coverage')}
        rows=[saved.get(c['id'],{'company_id':c['id'],'company':c['name'],'official_careers_url':c['careers_url'],'retrieval_method':self._spec(c)['kind'],'status':'NOT_ATTEMPTED','last_successful_at':None,'last_failed_at':None}) for c in self.watchlist()]
        return {'companies':rows,'configured':len(rows),'attempted':sum(x['status']!='NOT_ATTEMPTED' for x in rows),'status_counts':{s:sum(x['status']==s for x in rows) for s in ['SUCCESS','PARTIAL','BLOCKED','UNSUPPORTED','FAILED','NOT_ATTEMPTED']}}

    def verify(self,job):
        url=canonical_url(job.get('application_url') or job.get('canonical_url'));parsed=urlsplit(url)
        company=next((c for c in self.watchlist(True) if c['id']==job.get('company_id')),None)
        configured_company=company
        identity=ats_identity(url)
        if company is None:
            company={'id':company_key(job.get('company','unknown')),'name':job.get('company','Unknown'),'careers_url':url,'ats':None,'board_id':None}
        spec=self._spec(company)
        if not identity and spec['kind']=='greenhouse':
            post=job.get('source_post_id') or dict(parse_qsl(parsed.query)).get('gh_jid')
            if post:identity=('greenhouse',spec['board'],post)
        try:
            if configured_company and not self._configured_ats_matches(spec,parsed,identity):
                raise PublicSourceError('EMPLOYER_ATS_MAPPING_NOT_VERIFIED')
            if identity:
                kind,board,post=identity
                if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',str(board)) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',str(post)):raise PublicSourceError('INVALID_ATS_IDENTITY')
                if kind=='greenhouse':
                    source=f'https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{post}';data,reply=self._json(source)
                    record={'title':data['title'],'description':html_text(data.get('content','')),'url':data['absolute_url'],'source_post_id':str(data['id']),'requisition_id':str(data.get('requisition_id') or data.get('internal_job_id') or data['id']),'location':(data.get('location') or {}).get('name'),'posted_at':data.get('first_published')}
                    verified=self._normal(record,company,kind,source,reply,len(record['description'])>=300)
                elif kind in {'lever','lever-eu'}:
                    source=f"https://api.{'eu.' if kind=='lever-eu' else ''}lever.co/v0/postings/{board}/{post}?mode=json";data,reply=self._json(source)
                    record={'title':data['text'],'description':data.get('descriptionPlain','')+'\n'+'\n'.join(html_text(x.get('content','')) for x in data.get('lists',[])),'url':data['hostedUrl'],'source_post_id':data['id'],'requisition_id':data['id'],'location':(data.get('categories') or {}).get('location'),'posted_at':datetime.fromtimestamp(data['createdAt']/1000,UTC).isoformat() if data.get('createdAt') else None}
                    verified=self._normal(record,company,kind,source,reply,len(record['description'])>=300)
                else:
                    full,meta=self._acquire_api(company,{'kind':'ashby','board':board},1)
                    verified=next((r for r in full if str(r.get('source_post_id'))==str(post)),None)
                    if verified is None:return self._closed(job,f'https://api.ashbyhq.com/posting-api/job-board/{board}',200,'OFFICIAL_ATS_ABSENT_FROM_COMPLETE_FEED')
                return {**verified,'provenance':job.get('provenance',[])+verified.get('provenance',[]),'first_discovered_at':job.get('first_discovered_at'), 'source_listing_id':job.get('source_listing_id'),'eligibility_indicators':job.get('eligibility_indicators')}
            if spec['kind']=='workday' and parsed.hostname==spec['host']:
                path=parsed.path[parsed.path.index('/job/'):] if '/job/' in parsed.path else None
                if not path:raise PublicSourceError('EMPLOYER_POSTING_URL_REQUIRED')
                source=f"https://{spec['host']}/wday/cxs/{spec['tenant']}/{spec['site']}"+path
                data,reply=self._json(source);info=data.get('jobPostingInfo') or {};description=html_text(info.get('jobDescription',''))
                if not info.get('title'):raise PublicSourceError('PUBLIC_SOURCE_SCHEMA_CHANGED')
                record={**job,'title':info['title'],'description':description,'posted_at':info.get('startDate') or job.get('posted_at'),'deadline':info.get('endDate'),'location':info.get('location') or job.get('location'),'source_post_id':path}
                return self._normal(record,company,'workday',source,reply,len(description)>=300)
            smart=re.match(r'^/(?:[^/]+)/(\d+)',parsed.path) if parsed.hostname=='jobs.smartrecruiters.com' else None
            if smart:
                board=parsed.path.split('/')[1];post=smart[1];source=f'https://api.smartrecruiters.com/v1/companies/{board}/postings/{post}';data,reply=self._json(source)
                sections=(data.get('jobAd') or {}).get('sections') or {};description='\n'.join(html_text(v.get('text','')) for v in sections.values() if isinstance(v,dict));record={**job,'title':data['name'],'description':description,'posted_at':data.get('releasedDate'),'source_post_id':post}
                return self._normal(record,company,'smartrecruiters',source,reply,len(description)>=300)
            # A successful HTML fetch alone does not establish an open job.
            if parsed.hostname=='linkedin.com' or parsed.hostname.endswith('.linkedin.com'):
                return {**job,'open_verified':False,'verification_status':'UNVERIFIED','verification_reason':'AUTHENTICATED_LINKEDIN_NOT_RETRIEVED'}
            page=self._request(url);parser=Links();parser.feed(page['text'])
            stack=list(parser.scripts);postings=[]
            while stack:
                value=stack.pop()
                if isinstance(value,list):stack.extend(value)
                elif isinstance(value,dict):
                    if value.get('@type')=='JobPosting':postings.append(value)
                    stack.extend(v for k,v in value.items() if k=='@graph')
            for posting in postings:
                deadline=_date(posting.get('validThrough'));description=html_text(posting.get('description',''))
                if deadline and deadline<=self.clock():return {**job,'verification_status':'CLOSED','open_verified':False,'active':False,'deadline':deadline.isoformat(),'retrieved_at':page['checked_at']}
                organization=posting.get('hiringOrganization') or {};name=organization.get('name','')
                if company_key(name)!=company_key(company['name']) or not deadline or len(description)<300:continue
                record={**job,'title':posting.get('title') or job['title'],'description':description,'deadline':deadline.isoformat(),'posted_at':posting.get('datePosted') or job.get('posted_at')}
                result=self._normal(record,company,'public_html',page['url'],page,True);result['employer_verification']['method']='OFFICIAL_JOBPOSTING_JSONLD';return result
            return {**job,'verification_status':'UNVERIFIED','open_verified':False,'verification_reason':'NO_CURRENT_STRUCTURED_EMPLOYER_AVAILABILITY','retrieved_at':page['checked_at']}
        except PublicSourceError as exc:
            if exc.code=='SOURCE_NOT_FOUND' and (identity or spec['kind']=='workday' or parsed.hostname=='jobs.smartrecruiters.com'):
                return self._closed(job,source,exc.status or 404,'OFFICIAL_ATS_CLOSURE_HTTP')
            return {**job,'verification_status':'UNVERIFIED','open_verified':False,'verification_reason':exc.code,'retrieved_at':self.clock().isoformat()}

    def _closed(self,job,source,status,method):
        stamp=self.clock().isoformat()
        return {**job,'verification_status':'CLOSED','open_verified':False,'active':False,'retrieved_at':stamp,
                'employer_verification':{'method':method,'http_status':status,'source_url':source,'checked_at':stamp,
                                         'company_id':job['company_id'],'complete_feed':method=='OFFICIAL_ATS_ABSENT_FROM_COMPLETE_FEED'}}

    def _identity_matches(self,job,source):
        try:identity=ats_identity(job.get('application_url'))
        except Exception:return False
        company=next((c for c in self.watchlist(True) if c['id']==job.get('company_id')),None)
        spec=self._spec(company) if company else {}
        if not identity and spec.get('kind')=='greenhouse':
            post=job.get('source_post_id') or dict(parse_qsl(urlsplit(job.get('application_url','')).query)).get('gh_jid')
            if post:identity=('greenhouse',spec['board'],str(post))
        if company and not self._configured_ats_matches(spec,urlsplit(job.get('application_url','')),identity):return False
        if identity:
            kind,board,post=identity
            if spec.get('kind') in {'greenhouse','ashby','lever','lever-eu'} and (spec['kind'],spec['board'])!=(kind,board):return False
            if kind=='greenhouse':return source.hostname=='boards-api.greenhouse.io' and source.path in {f'/v1/boards/{board}/jobs',f'/v1/boards/{board}/jobs/{post}'}
            if kind=='ashby':return source.hostname=='api.ashbyhq.com' and source.path==f'/posting-api/job-board/{board}'
            return source.hostname==('api.eu.lever.co' if kind=='lever-eu' else 'api.lever.co') and source.path in {f'/v0/postings/{board}',f'/v0/postings/{board}/{post}'}
        application=urlsplit(job.get('application_url',''))
        smart=re.fullmatch(r'/([^/]+)/(\d+)(?:-[^/]*)?',application.path) if application.hostname=='jobs.smartrecruiters.com' else None
        if smart:
            return source.hostname=='api.smartrecruiters.com' and source.path in {f'/v1/companies/{smart[1]}/postings',f'/v1/companies/{smart[1]}/postings/{smart[2]}'} and (not spec.get('board') or spec['board']==smart[1])
        if spec.get('kind')=='workday':
            tail=application.path[application.path.index('/job/'):] if '/job/' in application.path else None
            return bool(tail and source.hostname==spec['host']==application.hostname and source.path==f"/wday/cxs/{spec['tenant']}/{spec['site']}"+tail)
        return bool(company and source.hostname==urlsplit(company['careers_url']).hostname==application.hostname and source.path==application.path)

    @staticmethod
    def _configured_ats_matches(spec,application,identity):
        """Known employers require a reviewed ATS mapping, never a URL claim."""
        if identity:
            kind,board,_=identity
            return spec.get('kind')==kind and spec.get('board')==board
        if application.hostname=='jobs.smartrecruiters.com':
            pieces=[p for p in application.path.split('/') if p]
            return bool(len(pieces)>=2 and spec.get('kind')=='smartrecruiters' and spec.get('board')==pieces[0])
        if (application.hostname or '').endswith('.myworkdayjobs.com'):
            prefix=application.path.split('/job/',1)[0]
            return bool(spec.get('kind')=='workday' and spec.get('host')==application.hostname
                        and prefix.rstrip('/').split('/')[-1]==spec.get('site'))
        return True

    def is_verified(self,job,allow_closed=False):
        if not allow_closed and self.fallback is not None and self.fallback.trusted_employer_page(job,now=self.clock()):return True
        proof=job.get('employer_verification') or {};when=_date(proof.get('checked_at'));deadline=_date(job.get('deadline'))
        if not (when and self.clock()-timedelta(days=2)<=when<=self.clock()+timedelta(minutes=5) and proof.get('company_id')==job.get('company_id')):return False
        source=urlsplit(proof.get('source_url',''))
        if not self._identity_matches(job,source):return False
        if allow_closed and job.get('verification_status')=='CLOSED' and job.get('active') is False:
            return (proof.get('method')=='OFFICIAL_ATS_CLOSURE_HTTP' and proof.get('http_status') in {404,410}
                    or proof.get('method')=='OFFICIAL_ATS_ABSENT_FROM_COMPLETE_FEED' and proof.get('http_status')==200 and proof.get('complete_feed') is True)
        if not (job.get('verification_status')=='OPEN_VERIFIED' and job.get('open_verified') is True and job.get('active') is not False and proof.get('http_status')==200 and not (deadline and deadline<=self.clock())):return False
        if proof.get('application_url') != job.get('application_url'):return False
        if len(job.get('description',''))<300 or hashlib.sha256(job['description'].encode()).hexdigest()!=proof.get('description_sha256'):return False
        if proof.get('method')=='OFFICIAL_JOBPOSTING_JSONLD':return bool(deadline)
        return proof.get('method')=='OFFICIAL_PUBLIC_API'
