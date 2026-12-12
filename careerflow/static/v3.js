/* No background discovery or paid work. Refresh only reads local results. */
const $ = s => document.querySelector(s);
const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const params=new URLSearchParams(location.search), pageMode=params.has('mode')?params.get('mode'):'private';
const validMode=['private','redacted','demo'].includes(pageMode), demo=pageMode==='demo', redacted=pageMode==='redacted', e=escapeHtml;
let state = {}, view = redacted?'map':(['today','attention','referrals','sources','map'].includes(params.get('view'))?params.get('view'):'today'), currentRun = null, packet = null, uncertainty = null, opportunityPacket = null, researchJob = null;
let mapMounted=false;
let contactContext = null, referralContext = null;
async function api(path, body, method) {
  if(!validMode||(redacted&&path!=='/api/v3/career-map?mode=redacted'))throw Error('This view permits only the redacted Career Map.');
  const response = await fetch(path, {method:method || (body ? 'POST' : 'GET'), headers:{'Content-Type':'application/json','X-CareerFlow':'1'}, body:body ? JSON.stringify(body) : undefined});
  const data = await response.json();
  if (!response.ok) throw Error(data.detail || 'This operation could not be completed.');
  return data;
}
const json = value => e(JSON.stringify(value, null, 2));
const pill = (value, warning=false) => value ? `<span class="pill${warning ? ' warning' : ''}">${e(String(value).replaceAll('_',' '))}</span>` : '';
const when = value => value ? e(new Date(value).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'})) : 'Not known';
const count = value => value == null ? 'Unknown' : e(value);
function mailboxSuggestions(item, attention, index) {
  const proposed=item.history_suggestions||[], ids=new Set(proposed.map(p=>p.run_id));
  const details=proposed.length?`<h4>Proposed matches · review required</h4><ul class="reasons">${proposed.map(p=>`<li><strong>${e(p.company)} · ${e(p.title)}</strong><br><span class="small">${(p.reasons||[]).map(e).join(' · ')}</span></li>`).join('')}</ul>`:`<p class="small">${item.history_suggestions_status==='LOCAL_MATCHING_UNAVAILABLE'?'Saved matching evidence is unavailable for this receipt. Review it manually.':'No sufficiently supported match was found. Choose an application only if you can verify the association.'}</p>`;
  const options=proposed.map(p=>`<option value="${e(p.run_id)}">Suggested: ${e(p.company)} · ${e(p.title)}</option>`).join('')+attention.filter(r=>!ids.has(r.run_id)).map(r=>`<option value="${e(r.run_id)}">${e(r.company||'')} · ${e(r.title||r.run_id)}</option>`).join('');
  return `${details}<label>Confirm the actual association<select id="v3-match-${index}"><option value="">Choose the correct application…</option>${options}</select></label><p class="small">Suggestions do not confirm that an application was submitted.</p>`;
}
function coveragePanel() {
  const coverage=state.employer_coverage, sources=state.batch?.sources||[], simplify=sources.find(s=>s.source_kind==='simplify');
  if(!coverage)return '';
  const amounts=coverage.status_counts||{};
  return `<section class="card coverage"><h2>Source coverage · ${count(coverage.attempted)} / ${count(coverage.configured)} attempted</h2><p>${pill((amounts.SUCCESS||0)+' complete')}${pill((amounts.PARTIAL||0)+' partial',true)}${pill((amounts.BLOCKED||0)+' blocked',true)}${pill((amounts.UNSUPPORTED||0)+' unsupported',true)}${pill((amounts.FAILED||0)+' failed',true)}</p><p class="small">Blocked or unsupported means unknown coverage, not zero jobs. Partial results and earlier successful checkpoints are preserved.</p><div class="table-scroll"><table><thead><tr><th>Company / source</th><th>Status</th><th>Records</th><th>Pages / total</th><th>Last success</th></tr></thead><tbody>${(coverage.companies||[]).map(c=>`<tr><td>${e(c.company||c.company_id)}<small>${e(c.retrieval_method||'')}</small></td><td>${pill(c.status,!['SUCCESS','COMPLETE'].includes(c.status))}<small>${e(c.error_code||'')}</small></td><td>${count(c.counts?.records_retrieved)}<small>${c.counts?.candidates_returned==null?'':count(c.counts.candidates_returned)+' candidates'}${c.counts?.http_cache_hits?' · cached response':''}</small></td><td>${count(c.counts?.pages_requested)} / ${count(c.counts?.source_total)}<small>${c.counts?.pagination_complete?'Complete':'Bounded / incomplete'}</small></td><td>${when(c.last_successful_at)}</td></tr>`).join('')}</tbody></table></div><div class="source-note"><h3>Simplify · structured new-grad listings</h3>${simplify?`${pill(simplify.status,simplify.status!=='SUCCESS')}<p>${count(simplify.counts?.records_retrieved)} source records · ${count(simplify.counts?.fresh_records)} active listings from 0d / 1d / 2d · ${count(simplify.counts?.fresh_new_records)} newly seen</p><p class="small">${simplify.unchanged_revision?'Unchanged source revision; normalized cache reused.':'Source revision checked.'} Every recommendation still needs employer verification. ${e(simplify.error_code||'')}</p>`:'<p>Not attempted in the latest batch. The all-source sweep includes Simplify automatically.</p>'}</div></section>`;
}
function referralList() {
  const runs=(state.referrals||[]).filter(r=>r.profile_id==='private'&&!r.synthetic);
  return `<h2>Referral and follow-up actions</h2><p class="muted">You review and send each message yourself. Diagrid preserves the waiting state and deadlines; no message or application is sent by these controls.</p><div class="stack">${runs.map(r=>{const row=state.opportunities.find(o=>o.job_id===r.job_id);return `<article class="card row"><div>${pill(r.status)}<h3>${e(row?.job?.company||'Saved opportunity')} · ${e(row?.job?.title||'Referral lifecycle')}</h3><p>${e(r.referral_status||'NOT SENT')} · Follow-up ${e(r.followup_status||'NOT STARTED')}</p><p class="small">${r.deadline?e(r.deadline_kind)+' deadline: '+when(r.deadline):'No timer is active until outreach is confirmed.'}</p>${r.error_code?`<p class="alert">${e(r.error_code)}</p>`:''}</div><button data-referral="${e(r.id)}">Review referral</button></article>`;}).join('')||'<div class="empty">No private referral lifecycle yet. Open “Referrals & contacts” on a verified opportunity, select a sourced contact, and prepare an unsent draft.</div>'}</div>`;
}
function historyForm() {
  return `<details class="card"><summary>Confirm a historical application manually</summary><p>Only record an application you actually submitted. Email observations remain unconfirmed until reviewed. History may still be incomplete.</p><div class="grid2"><label>Company<input id="history-company" required></label><label>Role title<input id="history-title" required></label><label>Actual application date<input id="history-date" type="date" required></label><label>Public employer posting URL<input id="history-url" type="url" required></label><label>Requisition ID, if known<input id="history-req"></label></div><label><input type="checkbox" id="history-confirm">I confirm I personally submitted this application on the stated date.</label><button data-action="history-confirm">Record confirmed history</button><p class="small">${(state.confirmed_history||[]).length} confirmed records retained. Saving does not submit an application.</p></details>`;
}
function link(url, label) {
  try { const u=new URL(url); return u.protocol==='https:' ? `<a href="${e(u.href)}" target="_blank" rel="noopener noreferrer">${e(label)} ↗</a>` : ''; } catch { return ''; }
}
function resumeChanges(changes) {
  const labels={retained_verified_claim:'source-backed bullets retained',reordered_within_original_entry:'bullets reordered within their original entry',omitted_for_relevance:'bullets omitted for relevance',retained_source_context:'source context retained',selected_verified_claim:'verified claims selected'};
  const counts={},lines=[];
  for(const change of changes||[]) {
    if(typeof change==='string')lines.push(change);
    else if(change?.action)counts[change.action]=(counts[change.action]||0)+1;
  }
  return [...lines,...Object.entries(counts).map(([key,count])=>`${count} ${labels[key]||key.replaceAll('_',' ')}`)].map(e).join('<br>');
}
function notice(message) { $('#notice').textContent = message; }
function configureShell(){
  const restricted=redacted||!validMode;
  document.querySelectorAll('nav button').forEach(b=>{b.hidden=restricted&&b.dataset.view!=='map';b.classList.toggle('active',b.dataset.view===view);});
  document.body.classList.toggle('map-view',view==='map');
  $('#mode-label').textContent=!validMode?'VIEW UNAVAILABLE':redacted?'REDACTED LIVE STRUCTURE · ANONYMIZED ON SERVER':demo?'SYNTHETIC DEMONSTRATION · RECORDED RESULTS':'LOCAL PRIVATE WORKSPACE · V3';
  $('#mode-link').textContent=restricted||demo?'Return to private workspace':'Synthetic demo';
  $('#mode-link').href=restricted?'/v3?view=map':demo?'/v3':'/v3?mode=demo';
  document.querySelector('.brand').href=redacted?'/v3?view=map&mode=redacted':!validMode?'/v3?view=map&mode=redacted':'/v3';
  document.querySelector('h1').textContent=view==='map'?'Your career, connected.':'Your next move.';
  $('#subtitle').textContent=view==='map'?(redacted?'Real relationship structure. Private labels and actions stay off this screen.':demo?'Explore recorded synthetic evidence and connections.':'Follow the evidence behind your opportunities, people and prepared work.'):'A short list, grounded in your experience. You choose what happens next.';
  if(restricted){state={};currentRun=null;packet=null;uncertainty=null;opportunityPacket=null;contactContext=null;referralContext=null;researchJob=null;$('#detail').close();$('#detail-content').replaceChildren();document.querySelector('footer').textContent=redacted?'Read-only redacted structure · No private details · No messages or applications sent':'Unknown mode · No workspace data loaded';}
}
async function openMapRun(id){
  if(redacted||!validMode)throw Error('Private actions are unavailable in this view.');
  if(demo&&!state.profile)state=await api('/api/v3/dashboard?mode=demo');
  await showRun(id);
}
async function refresh() {
  configureShell();
  if(!validMode){$('#content').textContent='This workspace mode is not supported. Choose the explicit private workspace link or open the redacted Career Map.';return;}
  if(view==='map'){if(mapMounted)await window.CareerMap.refresh();else await render();return;}
  state = await api('/api/v3/dashboard?mode='+(demo?'demo':'private'));
  await render();
}
function card(row) {
  const job=row.job;
  return `<article class="card"><div class="card-top">${pill(job.verification_status,job.verification_status!=='OPEN_VERIFIED')}${row.new_since_previous?pill('NEW'):''}<span class="score">${row.ai_fit??row.score??'—'}<small class="small"> /100</small></span></div>
  <h3>${e(job.title)}</h3><div class="company">${e(job.company)} · ${e(job.location||'Location not supplied')}</div>
  <p class="small">${row.ai_fit!=null?'AI assessment':'Deterministic shortlist score'} · A ranking aid, not a hiring probability</p>
  ${!demo?`<div>${pill(row.freshness||'DATE UNKNOWN',!row.freshness||row.freshness==='DATE_UNKNOWN')}${pill(row.resume_track||'SOFTWARE ENGINEERING')}</div><p class="small">Posted: ${when(job.posted_at)} · First discovered: ${when(job.first_discovered_at)}<br>Source: ${e(job.provider||'See provenance')} · Availability checked: ${when(job.retrieved_at)}</p>${(row.eligibility_flags||[]).length?`<div class="alert"><strong>Eligibility needs review</strong><p>${row.eligibility_flags.map(f=>e(f.replaceAll('_',' '))).join(' · ')}</p><span class="small">A source flag does not establish your citizenship, sponsorship needs or eligibility.</span></div>`:''}<details><summary>Source provenance</summary><pre>${json({source:job.provider,provenance:job.provenance,eligibility:job.eligibility_indicators,origin:row.shortlist_origin})}</pre></details>`:''}
  <ul class="reasons">${(row.reasons||[]).slice(0,4).map(reason=>`<li>${e(reason)}</li>`).join('')}</ul>
  ${(row.gaps||[]).length?`<details><summary>Qualifications to check</summary><ul class="reasons">${row.gaps.map(gap=>`<li>${e(gap)}</li>`).join('')}</ul></details>`:''}
  <div>${pill(row.seniority_fit)} ${pill(row.strategy||row.run_status)} ${row.pdf_ready?pill('PDF READY'):''}</div>
  <div class="next"><strong>${e(row.next_action)}</strong><p class="small">Company policy: ${e(row.policy_status)}. Review known restrictions and application history before applying.</p></div>
  <div class="actions">${row.run_id?`<button class="primary" data-run="${e(row.run_id)}">Review progress</button>`:!demo?`<button class="primary" data-prepare="${e(row.job_id)}">Prepare & review evidence</button>`:''}${!demo?`<button data-research="${e(row.job_id)}">Company & outreach</button><button data-contacts="${e(row.job_id)}">Referrals & contacts</button>`:''}${link(job.application_url,'Employer posting')}</div></article>`;
}
function render() {
  configureShell();
  if(!validMode)return;
  if(view==='map'){mapMounted=true;return window.CareerMap.mount($('#content'),{mode:pageMode,onRun:openMapRun});}
  if(mapMounted){window.CareerMap.unmount();mapMounted=false;}
  document.querySelectorAll('nav button').forEach(b=>b.classList.toggle('active', b.dataset.view===view));
  const content=$('#content'), rows=state.opportunities||[], attention=state.attention||[], counts=state.batch?.counts||{};
  if(view==='today') {
    content.innerHTML=`<div class="stats"><div class="stat"><strong>${rows.length}</strong><span>${demo?'Synthetic preparations':'Verified opportunities shortlisted'}</span></div><div class="stat"><strong>${rows.filter(r=>r.new_since_previous).length}</strong><span>New since previous batch</span></div><div class="stat"><strong>${rows.filter(r=>r.pdf_ready).length}</strong><span>Resumes ready</span></div><div class="stat"><strong>${attention.filter(r=>!['CLOSED','REJECTED'].includes(r.status)).length}</strong><span>Active next actions</span></div></div>
      ${state.batch?`<p class="muted">Latest discovery: ${e(state.batch.status)} · ${counts.companies_attempted??0} companies attempted · ${counts.companies_succeeded??0} complete · ${counts.companies_partial??0} partial · ${counts.employer_verified??counts.full_descriptions_verified??0} employer-verified descriptions</p><p class="small">${e(state.batch.workflow_id)} · ${e(state.batch.shortlist_origin||'Saved discovery results')}</p>`:''}
      <div class="cards">${rows.map(card).join('')}</div>${!rows.length?`<div class="empty"><h2>Your shortlist starts here.</h2><p>Run a bounded discovery batch or add a complete employer posting. Weak and unverified matches stay out of this list.</p>${!demo?'<button class="primary" data-view="sources">Choose discovery sources</button>':''}</div>`:''}`;
  } else if(view==='attention') {
    content.innerHTML=`<h2>What needs you next</h2><div class="stack">${attention.map(r=>`<article class="card row"><div>${pill(r.status)}<h3>${e(r.company||'Opportunity')} · ${e(r.title||r.next_action)}</h3><p>${e(r.next_action)}</p><p class="small">Referral: ${e(r.referral_status)} · Follow-up: ${e(r.followup_status)}</p></div><button data-run="${e(r.run_id)}">Review</button></article>`).join('')||'<p class="empty">No active preparation or application tasks yet.</p>'}</div>
    ${!demo?`<h2>Mailbox matches requiring review</h2><p class="muted">${state.mail_review.length} ambiguous records. These have not been treated as confirmed applications.</p>${state.mail_review.map((m,i)=>`<article class="card"><p>${e(m.type)} · ${e(m.timestamp||'Date unavailable')}</p><p class="small">${e(m.review_reason)}</p><select id="match-${i}"><option value="">Choose the matching application…</option>${attention.map(r=>`<option value="${e(r.run_id)}">${e(state.opportunities.find(o=>o.run_id===r.run_id)?.job?.company||r.run_id)} · ${e(r.status)}</option>`).join('')}</select><button data-match="${i}">Confirm match</button></article>`).join('')}`:''}`;
  } else if(view==='referrals') {
    content.innerHTML=demo?'<div class="empty">Private relationship data and referral controls are unavailable in the synthetic demonstration.</div>':referralList();
  } else {
    content.innerHTML=demo?'<div class="empty">Discovery controls are unavailable in the read-only synthetic demonstration.</div>':`<div class="grid2"><section class="card"><h2>Autonomous discovery</h2><p>Scan the existing thirty-company watchlist, fresh Simplify listings and saved public opportunities. Each source has an independent durable checkpoint.</p><label>Company<select id="company">${state.watchlist.map(c=>`<option value="${e(c.id)}">${e(c.name)}${c.ats?' · '+e(c.ats):''}</option>`).join('')}</select></label><div class="actions"><button class="primary" data-action="discover-watchlist">Scan all 30 + Simplify</button><button data-action="discover-company">Check this company</button><button data-action="discover-simplify">Check Simplify only</button></div><p class="small">Bounded public retrieval, including authorized direct Firecrawl fallback when needed. No OpenAI call. Verify up to 30 candidates and shortlist at most 10; partial and blocked sources stay visible.</p></section>
    <section class="card"><h2>Public startup research</h2><p>Nasiko-hosted research uses Firecrawl. Direct Firecrawl is a separate source; provenance stays explicit.</p><label>Public query<input id="research-query" placeholder="US backend or applied AI engineer startups"></label><div class="actions"><button data-action="nasiko">Research with Nasiko</button><button data-action="startups">Direct Firecrawl discovery</button></div><p class="small">Use public company and role terms only. Results require employer verification.</p></section>
    <section class="card"><h2>Add an opportunity</h2><label>Company<input id="manual-company"></label><label>Title<input id="manual-title"></label><label>Employer posting URL<input id="manual-url" type="url"></label><label>Or paste the full job description<textarea id="manual-description" rows="5"></textarea></label><button data-action="manual" class="primary">Import opportunity</button></section>
    <section class="card"><h2>Mailbox and daily routine</h2><p>Read-only, bounded job-related searches. No messages are sent or modified.</p><div class="actions"><button data-action="alerts">Import new LinkedIn alerts</button><button data-action="mailbox">Sync application responses</button></div><hr><h3>Daily routine · ${e(state.schedule?.config?.local_time||'10:00')} Pacific</h3>${pill(state.schedule?.schedule_enabled?'ENABLED':'NOT ENABLED',true)}<p class="small">Durable timers are implemented and locally tested. Live scheduled execution is not yet verified. A separate budget approval and explicit enablement are required. Existing ChatGPT automations are unchanged.</p><button data-action="schedule-config">Configure the daily routine</button></section></div>
    ${state.batch?`<details class="card"><summary>Latest discovery measurements and checkpoints</summary><pre>${json(state.batch)}</pre></details>`:''}`;
  }
  if(view==='attention'&&!demo&&state.mail_review_v3?.length) {
    content.innerHTML+=`<h2>Incremental mailbox review</h2><p class="muted">Inferred fields are clues, not confirmed application history. You can match or dismiss each record.</p><div class="stack">${state.mail_review_v3.map((m,i)=>`<article class="card"><h3>${e(m.inferred_fields?.company||'Company needs review')} · ${e(m.inferred_fields?.title||m.type)}</h3><p>${e(m.timestamp)} ${pill('INFERRED · NEEDS REVIEW',true)}</p><p class="small">${e(m.review_reason)}</p>${mailboxSuggestions(m,attention,i)}<div class="actions"><button data-mail-v3="${i}">Confirm match</button><button data-dismiss-v3="${e(m.receipt_id)}">Not an application update</button></div></article>`).join('')}</div>`;
  }
  if(view==='attention'&&!demo&&state.application_history?.length)content.innerHTML+=`<details class="card"><summary>Imported application observations (${state.application_history.length})</summary><p>Email observations, user confirmations and synthetic events remain distinct. This import is not a complete application history.</p><pre>${json(state.application_history)}</pre></details>`;
  if(!demo&&view==='attention')content.innerHTML+=referralList()+historyForm();
  if(!demo&&view==='sources')content.innerHTML+=coveragePanel();
}
async function showContacts(jobId) {
  if(demo)throw Error('Private contacts are unavailable in the synthetic demonstration.');
  const row=state.opportunities.find(o=>o.job_id===jobId);
  if(!row)throw Error('Choose a verified shortlisted opportunity.');
  const data=await api('/api/career/contacts/'+encodeURIComponent(jobId));
  contactContext={jobId,row,data};
  $('#detail-content').innerHTML=`<div class="modal-head"><div><div class="eyebrow">PRIVATE RELATIONSHIP MEMORY · MANUAL OUTREACH</div><h2>${e(row.job.company)} · contacts</h2><p>${e(row.job.title)}</p></div><button class="close" data-action="close">×</button></div><div class="modal-body"><p>Priority comes from documented relationships, current employer evidence and role relevance. A public professional is not assumed to know you. Scores are not referral probabilities.</p><label>Wait after you confirm sending<select id="referral-wait"><option value="48">48 hours</option><option value="72">72 hours</option></select></label><div class="stack">${(data.contacts||[]).map(c=>`<article class="card"><div class="card-top">${pill(c.graph_relationship||c.relationship_class)}${pill(c.recommended_outreach)}<strong>${e(c.priority_score)} priority</strong></div><h3>${e(c.name)}</h3><p>${e(c.role||'Role not supplied')} · ${e(c.relevance||'Needs relevance review')}</p><ul class="reasons">${(c.reasons||[]).map(reason=>`<li>${e(reason)}</li>`).join('')}</ul><p class="small">Employer evidence checked: ${when(c.checked_at)} · ${c.email?'Professional email result saved privately; status needs review.':'No email address is assumed.'}</p>${link(c.source_url||c.profile_url,'Professional source')}<details><summary>Relationship provenance</summary><pre>${json({relationship_class:c.relationship_class,evidence_refs:c.evidence_refs,source_url:c.source_url,source_excerpt:c.source_excerpt,shared_background:c.shared_background,email_status:c.email_status,hunter_result_id:c.hunter_result_id})}</pre></details><div class="actions"><button class="primary" data-create-referral="${e(c.id)}" ${c.recommended?'':'disabled'}>Prepare unsent draft</button>${c.recommended&&!c.email?`<button data-find-email="${e(c.id)}">Find professional email with Hunter</button>`:''}</div></article>`).join('')||'<div class="empty">No current, sourced contact is eligible. Import your own professional connections or add verified public research first. No relationship or address is invented.</div>'}</div><details><summary>Relate relationship memory</summary><pre>${json(data.memory)}</pre></details></div>`;
  if(!$('#detail').open)$('#detail').showModal();
}
async function showReferral(id) {
  if(demo)throw Error('Private referral controls are unavailable in the synthetic demonstration.');
  const value=await api('/api/career/referrals/'+encodeURIComponent(id)), detail=value.detail, r=detail.run;
  if(r.profile_id!=='private'||r.synthetic)throw Error('This lifecycle is outside the private workspace.');
  referralContext=value;
  const draft=detail.artifacts?.draft, assessment=detail.artifacts?.reassess||detail.artifacts?.strategy;
  let controls='';
  if(r.status==='AWAITING_OUTREACH_REVIEW'&&draft)controls=`<label><input type="checkbox" id="referral-review-confirm">I reviewed this exact draft, recipient and evidence.</label><button class="primary" data-referral-event="draft_reviewed">Confirm draft reviewed</button>`;
  if(r.status==='AWAITING_OUTREACH_CONFIRMATION')controls=`<label>Where you sent it<select id="referral-channel"><option value="LINKEDIN">LinkedIn</option><option value="EMAIL">Email</option><option value="OTHER_PROFESSIONAL">Other professional channel</option></select></label><label><input type="checkbox" id="referral-sent-confirm">I already sent this reviewed message myself.</label><button class="primary" data-referral-event="outreach_sent">Record that I sent it manually</button><p class="small">This records a fact and starts the ${Math.round(r.wait_seconds/3600)}-hour timer. It does not send the draft.</p>`;
  if(r.outreach_sent_at&&!r.applied_at&&!['CLOSED','REJECTED','OFFER'].includes(r.status))controls+=`<div class="actions"><button data-referral-event="referral_response" data-outcome="RECEIVED">Record referral received</button><button data-referral-event="referral_response" data-outcome="DECLINED">Record referral declined</button>${['WAITING','TIMEOUT'].includes(r.referral_status)?'<button data-referral-event="wait_longer" data-hours="48">Explicitly wait 48 more hours</button><button data-referral-event="wait_longer" data-hours="72">Explicitly wait 72 more hours</button>':''}</div>`;
  if(r.status==='READY_TO_APPLY'&&r.preparation_run_id)controls+='<p>Review and approve current materials before applying on the employer site.</p><button data-referral-event="application_confirmed">I submitted the approved application manually</button>';
  if(r.applied_at&&!['CLOSED','REJECTED','OFFER'].includes(r.status))controls+=`<label>${r.status==='INTERVIEWING'?'Final interview outcome':'Actual application response'}<select id="referral-response">${r.status==='INTERVIEWING'?'<option value="">Choose the actual final outcome…</option>':'<option value="REPLIED">Reply received</option><option value="INTERVIEWING">Interview requested</option>'}<option value="REJECTED">Rejected</option><option value="OFFER">Offer received</option></select></label><button data-referral-event="response">${r.status==='INTERVIEWING'?'Record final outcome':'Confirm response and cancel follow-up'}</button>`;
  if(r.status==='BLOCKED')controls+='<button data-referral-event="resume">Resume after resolving the blocker</button>';
  if(!['CLOSED','REJECTED','OFFER'].includes(r.status))controls+='<button data-referral-event="close">Close this lifecycle</button>';
  $('#detail-content').innerHTML=`<div class="modal-head"><div><div class="eyebrow">PRIVATE REFERRAL · NOTHING SENT AUTOMATICALLY</div><h2>${e(detail.job.company)} · ${e(detail.contact.name)}</h2><p>${e(detail.job.title)} ${pill(r.status)}</p></div><button class="close" data-action="close">×</button></div><div class="modal-body"><div class="actions"><button data-referral="${e(r.id)}">Refresh saved progress</button>${r.preparation_run_id?`<button data-run="${e(r.preparation_run_id)}">Review application materials</button>`:''}${link(detail.job.application_url,'Employer posting')}</div><p class="small">${e(r.workflow_id)}</p><div class="card"><h3>Current decision ${pill(r.strategy)}</h3><p>Referral: ${e(r.referral_status)} · Follow-up: ${e(r.followup_status)}</p><p>${r.deadline?`<strong>${e(r.deadline_kind)} deadline: ${when(r.deadline)}</strong>`:'No active deadline.'}</p><p class="small">Wait preference: ${Math.round(r.wait_seconds/3600)} hours. Waiting survives a worker restart.</p>${detail.contact.email?`<details><summary>Private professional email · ${e(detail.contact.email_status||'UNVERIFIED')}</summary><p>${e(detail.contact.email)}</p><p class="small">Hunter result; accept-all or inferred addresses do not guarantee delivery. Review before sending manually.</p></details>`:''}${r.error_code?`<p class="alert">${e(r.error_code)} · ${e(r.blocked_stage)}</p>`:''}${assessment?`<details><summary>Policy and availability assessment</summary><pre>${json(assessment)}</pre></details>`:''}</div>${draft?`<div class="card"><h3>${e(draft.kind)} ${pill('UNSENT DRAFT')}</h3><pre>${e(draft.body)}</pre><h4>LinkedIn connection note</h4><pre>${e(draft.linkedin)}</pre><p class="small">Review and copy the appropriate draft to your chosen service. The application has no send button.</p></div>`:'<p>Preparation activities are running or blocked. Refresh to read persisted progress.</p>'}<div class="card"><h3>Your next action</h3>${controls||'<p>No manual action is currently required.</p>'}</div><details><summary>Durable activity and event evidence</summary><pre>${json({workflow:value.workflow,attempts:detail.attempts,event_counts:detail.event_counts,timeline:detail.timeline})}</pre></details></div>`;
  if(!$('#detail').open)$('#detail').showModal();
}
async function referralEvent(target) {
  if(demo||!referralContext)throw Error('Open a private referral first.');
  const r=referralContext.detail.run, name=target.dataset.referralEvent, payload={confirmed:true,simulated:false};
  if(name==='draft_reviewed') {
    if(!$('#referral-review-confirm')?.checked)throw Error('Confirm that you reviewed this exact draft and recipient.');
    Object.assign(payload,{version:r.version,draft_hash:r.draft_hash});
  } else if(name==='outreach_sent') {
    if(!$('#referral-sent-confirm')?.checked)throw Error('Only confirm after you actually sent the reviewed message yourself.');
    payload.channel=$('#referral-channel').value;
  } else {
    if(name==='referral_response')payload.outcome=target.dataset.outcome;
    if(name==='response') {
      payload.outcome=$('#referral-response').value;
      if(!payload.outcome)throw Error('Choose the actual final interview outcome.');
    }
    if(name==='wait_longer')payload.hours=Number(target.dataset.hours);
    const question=name==='application_confirmed'?'Confirm that you personally submitted the approved application on the employer website?':name==='referral_response'?`Confirm that this contact actually ${payload.outcome==='RECEIVED'?'provided':'declined'} the referral?`:name==='response'?'Confirm this actual application response and cancel the pending follow-up?':name==='wait_longer'?`Extend the referral wait by ${payload.hours} hours from now?`:name==='close'?'Close this lifecycle and cancel pending follow-up?':'Resume this lifecycle after resolving its blocker?';
    if(!confirm(question))return;
    if(name==='application_confirmed')payload.preparation_version=(await api('/api/v2/runs/'+encodeURIComponent(r.preparation_run_id))).run.version;
  }
  await api('/api/career/referrals/'+encodeURIComponent(r.id)+'/events',{name,payload});
  notice('Confirmation recorded. Nothing was sent or submitted. Refresh saved progress if the durable event is still processing.');
  await refresh();await showReferral(r.id);
}
async function showResearch(jobId) {
  if(demo)throw Error('Research and private drafts are unavailable in the public demonstration.');
  researchJob=jobId;
  const job=state.opportunities.find(o=>o.job_id===jobId)?.job;
  if(!job)throw Error('Choose a shortlisted opportunity.');
  const context=await api('/api/v3/research/'+encodeURIComponent(job.company_id));
  const drafts=await api('/api/v3/outreach/'+encodeURIComponent(jobId));
  $('#detail-content').innerHTML=`<div class="modal-head"><div><div class="eyebrow">PUBLIC COMPANY RESEARCH · PRIVATE UNSENT DRAFTS</div><h2>${e(job.company)}</h2><p>${e(job.title)}</p></div><button class="close" data-action="close">×</button></div><div class="modal-body"><div class="card"><h3>Application restrictions ${pill(context.policy?.status,true)}</h3><p>Unknown limits remain unknown. General hiring guidance is separate from an enforced application rule.</p>${(context.general_process||[]).map(p=>`<p>${e(p.claim||p.text||p.excerpt)}</p>`).join('')}<details><summary>Official policy evidence and sources</summary><pre>${json({policy:context.policy,general_process:context.general_process,sources:context.sources})}</pre></details></div><div class="card"><h3>Public professional contacts</h3>${(context.contacts||[]).map(c=>`<p><strong>${e(c.name)}</strong> · ${e(c.role)} ${pill(c.relevance)}</p><p class="small">${e(c.relevance_note)} No existing relationship or email address is assumed.</p>`).join('')||'<p>No verified professional source is available.</p>'}<p class="small">${e(context.memory?.provider||'')} · Public research relationships are distinct from your personal network.</p></div><div class="card"><h3>Prepare an unsent message locally</h3><p>Uses relevant verified evidence. This makes no model call and sends nothing.</p><select id="draft-kind"><option value="linkedin">LinkedIn connection note</option><option value="recruiter_intro">Recruiter introduction</option><option value="referral">Referral request</option><option value="followup">Post-application follow-up</option></select><select id="draft-contact"><option value="">Leave recipient unspecified</option>${(context.contacts||[]).map(c=>`<option value="${e(c.id)}">${e(c.name)} · ${e(c.role)}</option>`).join('')}</select><button data-action="draft" class="primary">Generate local draft</button></div>${drafts.map(d=>`<div class="card"><h3>${e(d.kind)} ${pill(d.status)} ${pill('UNSENT')}</h3>${d.stale?'<p class="alert">Facts changed since this draft was prepared. Generate a current version before using it.</p>':''}<pre>${e(d.text||d.missing_inputs?.join(', '))}</pre><p class="small">${e(d.character_count)} characters · ${e(d.addressing)} · Review the recipient and send manually.</p></div>`).join('')}<details><summary>Hosted research and graph provenance</summary><pre>${json({memory:context.memory,nasiko:context.nasiko,sources:context.sources})}</pre></details></div>`;
  if(!$('#detail').open)$('#detail').showModal();
}
async function showRun(id) {
  // The demo can only request runs explicitly returned by its server projection.
  if(demo && !state.attention.some(r=>r.run_id===id)) throw Error('This run is outside the synthetic demonstration.');
  const data=await api((demo?'/api/v3/demo/runs/':'/api/v2/runs/')+encodeURIComponent(id));
  if(demo && data.profile?.kind!=='synthetic') throw Error('Only synthetic runs can be displayed in this mode.');
  currentRun=data; packet=null; uncertainty=null;
  const r=data.run, artifacts=data.artifacts||{}, fit=artifacts.analyze_fit?.data?.data, strategy=artifacts.strategy?.data?.data;
  const material=artifacts.tailor_resume?.data, outreach=artifacts.outreach?.data;
  // Mutable current job data may contain mailbox-enriched values: use only the
  // allowlisted demo card on a public screen.
  const job=demo ? state.opportunities.find(o=>o.run_id===id)?.job : data.job;
  $('#detail-content').innerHTML=`<div class="modal-head"><div><div class="eyebrow">${demo?'SYNTHETIC VERIFICATION':'PRIVATE PREPARATION'}</div><h2>${e(job?.title||'Opportunity')}</h2><p>${e(job?.company)} ${pill(r.status)}</p></div><button class="close" data-action="close" aria-label="Close">×</button></div><div class="modal-body">
    <div class="actions"><button data-action="run-refresh">Refresh progress</button>${!demo?'<button class="primary" data-action="preview">Review exact OpenAI evidence</button>':''}</div><p class="small">${e(r.workflow_id)}</p>${r.error_code?`<p class="alert">${e(r.error_code)} · ${e(r.blocked_stage)}</p>`:''}<div id="consent"></div>
    <div class="card"><h3>Preparation progress</h3>${Object.entries(r.stages).map(([name,value])=>`<p>${pill(value.status)} ${e(name.replaceAll('_',' '))}</p>`).join('')||'<p>Waiting for the first activity.</p>'}</div>
    ${fit?`<div class="card"><h3>Fit assessment · ${e(fit.score)}/100</h3><p>${e(fit.summary)}</p><ul>${(fit.missing_qualifications||[]).map(x=>`<li>${e(x)}</li>`).join('')}</ul><p class="small">A ranking heuristic; review qualifications yourself.</p></div>`:''}
    ${strategy?`<div class="card"><h3>${e(strategy.strategy)}</h3><p>${e(strategy.explanation)}</p>${!demo?'<button data-action="uncertainty">Review unknown policy or incomplete history</button><div id="uncertainty"></div>':''}</div>`:''}
    ${material?`<div class="card"><h3>Your tailored resume ${pill(material.rendered?.pdf_status)}</h3><p>${resumeChanges(material.rendered?.changes)}</p><div class="actions">${material.rendered?.pdf_path?`<a href="/api/v2/runs/${e(id)}/resume/pdf" target="_blank" rel="noopener">Open compiled PDF ↗</a>`:''}${!demo?`<a href="/api/v2/runs/${e(id)}/resume/tex">Download LaTeX</a>`:''}</div>${!demo?`<details><summary>Edit verified claims</summary><div id="claims">${data.profile.evidence.filter(x=>x.verified).map(x=>`<label><input type="checkbox" value="${e(x.id)}" ${(material.data?.resume_claims||[]).some(c=>c.evidence_id===x.id)?'checked':''}>${e(x.claim)}</label>`).join('')}</div><button data-action="save-claims">Save selection and invalidate old approval</button></details><div class="actions"><button data-action="approve">Approve these materials</button>${link(job.application_url,'Apply manually')}<button data-action="applied">I submitted this application</button></div><p class="small">Opening the employer website does not record an application.</p>`:''}</div>`:''}
    ${outreach?`<div class="card"><h3>Outreach drafts · manual sending</h3>${outreach.drafts?.length?outreach.drafts.map(d=>`<p>${e(d.kind)}</p><pre>${e(d.body)}</pre><p>${e(d.linkedin)}</p>`).join(''):'<p>No verified recipient is available. Add a sourced professional contact before preparing addressed outreach.</p>'}</div>`:''}
    ${!demo?`<details><summary>Technical evidence and provenance</summary><pre>${json({workflow:data.workflow,policy:data.current_policy,provenance:job?.provenance})}</pre></details>`:'<p class="small">Recorded verification. No new workflow, private evidence or mailbox data is shown.</p>'}</div>`;
  if(!$('#detail').open) $('#detail').showModal();
}
async function act(action) {
  if(action==='close'){ $('#detail').close(); return; }
  if(redacted||!validMode)throw Error('This view is read-only.');
  if(action==='run-refresh'){ await showRun(currentRun.run.id); return; }
  if(demo) throw Error('The synthetic demonstration is read-only.');
  if(action==='history-confirm') {
    if(!$('#history-confirm').checked)throw Error('Explicitly confirm that this application actually occurred.');
    const fields={company:$('#history-company').value.trim(),title:$('#history-title').value.trim(),applied_at:$('#history-date').value,application_url:$('#history-url').value.trim(),requisition_id:$('#history-req').value.trim(),confirmed:true};
    if(!fields.company||!fields.title||!fields.applied_at||!fields.application_url)throw Error('Supply the company, role, actual date and employer posting URL.');
    const result=await api('/api/career/history',fields);
    notice(result.duplicate?'This confirmed historical application was already recorded.':'Confirmed historical application saved. No application was submitted.');
    await refresh();return;
  }
  if(action==='authorize-opportunity') {
    if(!opportunityPacket) throw Error('Review the exact evidence packet first.');
    const result=await api('/api/v3/opportunities/'+opportunityPacket.job_id+'/prepare',{authorize:true,payload_hash:opportunityPacket.payload_hash,profile_version:opportunityPacket.profile_version});
    opportunityPacket=null; await showRun(result.run.id); return;
  }
  if(action==='schedule-config') {
    const value=await api('/api/v3/schedule');
    $('#detail-content').innerHTML=`<div class="modal-head"><div><h2>Daily routine · disabled until approved</h2><p>Public ATS discovery and read-only Gmail. No private model calls.</p></div><button class="close" data-action="close">×</button></div><div class="modal-body"><label>Pacific time<input id="schedule-time" type="time" value="${e(value.config.local_time)}"></label><p>Select up to four supported employers.</p>${state.watchlist.filter(c=>['greenhouse','ashby','lever','lever-eu'].includes(c.ats)).map(c=>`<label><input name="schedule-company" type="checkbox" value="${e(c.id)}" ${value.config.company_ids.includes(c.id)?'checked':''}>${e(c.name)}</label>`).join('')}<button class="primary" data-action="save-schedule">Save configuration only</button><p class="small">Saving changes revokes previous approval and keeps execution disabled. Firecrawl and Nasiko scheduling remains blocked until per-cycle credit accounting is available.</p><details><summary>Exact limits and approval state</summary><pre>${json(value)}</pre></details></div>`;
    if(!$('#detail').open)$('#detail').showModal();return;
  }
  if(action==='save-schedule') {
    const ids=[...document.querySelectorAll('[name="schedule-company"]:checked')].map(x=>x.value);
    if(ids.length>4)throw Error('Select at most four employers.');
    await api('/api/v3/schedule',{local_time:$('#schedule-time').value,company_ids:ids},'PUT');
    $('#detail').close();notice('Configuration saved. Scheduled execution remains disabled.');await refresh();return;
  }
  if(action==='draft'){const result=await api('/api/v3/outreach/'+researchJob,{kind:$('#draft-kind').value,contact_id:$('#draft-contact').value||null});notice('Local draft saved. Nothing was sent.');await showResearch(researchJob);return;}
  const id=currentRun?.run.id;
  if(action==='preview') {
    packet=await api('/api/v2/runs/'+id+'/consent');
    const selection=packet.selection||packet.preview?.selection;
    $('#consent').innerHTML=`<div class="consent"><h3>Approve the exact data to be sent</h3><p>Destination: ${e(packet.preview.destination)}</p><p>${e(packet.scope)}</p>${selection?`<details open><summary>Job-specific evidence selection</summary><pre>${json(selection)}</pre></details>`:''}<details open><summary>Exact candidate evidence and public job packet</summary><pre>${json(packet.preview)}</pre></details><p class="small">Approval binds this packet and its current versions. A changed packet needs renewed approval.</p><button class="primary" data-action="authorize">Authorize this exact packet for OpenAI</button></div>`; return;
  }
  if(action==='authorize') { if(!packet) throw Error('Review the current packet first.'); await api('/api/v2/runs/'+id+'/consent',{authorize:true,payload_hash:packet.payload_hash,profile_version:packet.profile_version}); notice('Evidence authorized. The durable workflow can resume within the existing budget.'); await showRun(id); return; }
  if(action==='uncertainty') { uncertainty=await api('/api/v2/runs/'+id+'/uncertainty'); $('#uncertainty').innerHTML=`<pre>${json(uncertainty)}</pre><button data-action="acknowledge">Acknowledge these unknowns for manual review</button>`; return; }
  if(action==='acknowledge') { await api('/api/v2/runs/'+id+'/uncertainty',{version:uncertainty.version,review_hash:uncertainty.review_hash,accepted:true}); await showRun(id); return; }
  if(action==='save-claims') { const selected=[...document.querySelectorAll('#claims input:checked')].map(x=>x.value); const evidence=currentRun.profile.evidence.filter(x=>selected.includes(x.id)); await api('/api/v2/runs/'+id+'/materials',{resume_claims:evidence.map(x=>({evidence_id:x.id,text:x.claim}))},'PUT'); await showRun(id); return; }
  if(action==='approve'||action==='applied') { if(!confirm(action==='applied'?'Confirm that you personally submitted this application on the employer website.':'Approve the current version of these materials?'))return; await api('/api/v2/runs/'+id+'/events',{name:action==='applied'?'manual_applied':'approval',payload:{version:currentRun.run.version,confirmed:true,confirmation:true,approved:true}}); await showRun(id); return; }
  let result;
  if(action==='discover-company'||action==='discover-watchlist'||action==='discover-simplify') result=await api('/api/career/discovery',{company_ids:action==='discover-company'?[$('#company').value]:action==='discover-simplify'?[]:null,include_simplify:action!=='discover-company',include_existing:action==='discover-watchlist',per_company_limit:200,verify_limit:30,shortlist_limit:10});
  if(action==='nasiko'||action==='startups') { const query=$('#research-query').value.trim(); if(!query)throw Error('Enter public role and company terms.'); result=await api('/api/v2/discovery',{source:action==='nasiko'?'nasiko':'startups',query,limit:5}); }
  if(action==='manual') result=await api('/api/v2/discovery',{source:'manual',company:$('#manual-company').value,title:$('#manual-title').value,url:$('#manual-url').value,description:$('#manual-description').value,limit:1});
  if(action==='alerts') result=await api('/api/v3/mailbox',{purpose:'linkedin_alerts'});
  if(action==='mailbox') result=await api('/api/v3/mailbox',{purpose:'application_responses'});
  if(result) { notice('Started '+result.workflow_id+'. Refresh to see saved progress; no automatic model analysis was requested.'); await refresh(); }
}
document.addEventListener('click',async event=>{
  const target=event.target.closest('button'); if(!target)return;
  if(target.closest('.career-map'))return;
  try {
    target.disabled=true;
    if(target.dataset.view){
      if(!validMode||(redacted&&target.dataset.view!=='map'))return;
      view=target.dataset.view;
      const url=new URL(location.href);url.searchParams.set('view',view);history.replaceState(null,'',url);
      if(view==='map'||!state.profile)await refresh();else await render();
    }
    else if(target.id==='refresh')await refresh();
    else if(target.dataset.run)await showRun(target.dataset.run);
    else if(target.dataset.research)await showResearch(target.dataset.research);
    else if(target.dataset.contacts)await showContacts(target.dataset.contacts);
    else if(target.dataset.referral)await showReferral(target.dataset.referral);
    else if(target.dataset.referralEvent)await referralEvent(target);
    else if(target.dataset.createReferral){
      if(demo||!contactContext)throw Error('Choose a private opportunity and sourced contact.');
      const result=await api('/api/career/referrals',{job_id:contactContext.jobId,contact_id:target.dataset.createReferral,preparation_run_id:contactContext.row.run_id||null,wait_hours:Number($('#referral-wait').value)});
      notice('Unsent draft preparation started. No message was sent and no waiting timer has started.');
      await refresh();await showReferral(result.run.id);
    }
    else if(target.dataset.findEmail){
      if(demo||!contactContext)throw Error('Choose a private professional contact.');
      if(confirm('Use the bounded Hunter allowance for this specific professional contact? This can use lookup credits and sends no message.')){
        await api('/api/career/contacts/'+encodeURIComponent(target.dataset.findEmail)+'/email',{confirmed:true});
        notice('Professional lookup saved with provider provenance. Deliverability is not guaranteed.');await showContacts(contactContext.jobId);
      }
    }
    else if(target.dataset.mailV3){ const i=Number(target.dataset.mailV3),run=$('#v3-match-'+i).value;if(!run)throw Error('Choose the actual matching application.');await api('/api/v3/mailbox/review/'+state.mail_review_v3[i].receipt_id,{run_id:run,confirmed:true});await refresh(); }
    else if(target.dataset.dismissV3){if(confirm('Exclude this message from application history?')){await api('/api/v3/mailbox/review/'+target.dataset.dismissV3,{dismiss:true,confirmed:true});await refresh();}}
    else if(target.dataset.prepare){
      if(demo)throw Error('Read-only demonstration.');
      opportunityPacket=await api('/api/v3/opportunities/'+target.dataset.prepare+'/consent');
      $('#detail-content').innerHTML=`<div class="modal-head"><div><div class="eyebrow">LOCAL PREVIEW · NO WORKFLOW STARTED</div><h2>${e(opportunityPacket.preview.job.title)}</h2><p>${e(opportunityPacket.preview.job.company)}</p></div><button class="close" data-action="close" aria-label="Close">×</button></div><div class="modal-body"><p>${e(opportunityPacket.scope)}</p><p>Destination: <strong>${e(opportunityPacket.preview.destination)}</strong></p><details open><summary>Why these facts were selected</summary><pre>${json(opportunityPacket.selection)}</pre></details><details open><summary>Exact evidence and public job packet</summary><pre>${json(opportunityPacket.preview)}</pre></details><p class="small">No workflow, provider research or model call has started. Approval covers this exact packet and its versions, within your existing budget.</p><button class="primary" data-action="authorize-opportunity">Authorize this packet and start preparation</button></div>`;
      if(!$('#detail').open)$('#detail').showModal();
    }
    else if(target.dataset.match){const i=Number(target.dataset.match),run=$('#match-'+i).value;if(!run)throw Error('Select the correct application first.');await api('/api/v2/mail/review/'+state.mail_review[i].id,{run_id:run});await refresh();}
    else if(target.dataset.action)await act(target.dataset.action);
  } catch(error){notice(error.message);} finally {target.disabled=false;}
});
refresh().catch(error=>notice(error.message));
