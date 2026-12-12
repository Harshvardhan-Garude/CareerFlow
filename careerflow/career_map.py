"""Read-only Career Map projections. No provider client or workflow action."""
from __future__ import annotations
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from .memory import GraphMemory
from .storage import digest
from .v2_discovery import canonical_url, DiscoveryError

TYPES = {"Candidate","Experience","Project","Skill","Company","Job","Policy","Contact","Application",
         "ResumeVersion","ReferralRequest","ProfessionalInteraction","University","PreviousEmployer"}
RELATIONS = {"HAS_SKILL":"Has skill","HAS_EVIDENCE":"Has evidence","HAS_PROJECT":"Has project",
    "HAS_EXPERIENCE":"Has experience","DEMONSTRATES":"Demonstrates","USED_SKILL":"Used skill",
    "HAS_JOB":"Has opportunity","USES_SKILL":"Mentions skill","HAS_POLICY":"Has policy",
    "KNOWS":"Confirmed relationship","CONNECTED_TO":"Imported connection","WORKS_AT":"Works at",
    "HAS_APPLICATION":"Has preparation or application","TARGETS":"Targets","USES":"Uses resume",
    "HAS_INTERACTION":"Has recorded interaction","HAS_REFERRAL":"Has referral request","INVOLVES":"Involves contact",
    "ATTENDED":"Attended","WORKED_AT":"Previously worked at","INCLUDES_EVIDENCE":"Includes saved evidence"}
PRIORITY = {name:index for index,name in enumerate(("Candidate","Experience","Project","Skill","Application","ResumeVersion",
    "ReferralRequest","Contact","Company","Job","Policy","University","PreviousEmployer","ProfessionalInteraction"))}
RUN_ID = re.compile(r"[0-9a-f]{32}\Z")
STATUS = re.compile(r"[A-Z][A-Z_]{0,79}\Z")

def text(value, limit=240):
    if not isinstance(value,(str,int,float,bool)): return ""
    value=re.sub(r"[\x00-\x1f\x7f]"," ",str(value))
    value=re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}","[contact detail omitted]",value)
    value=re.sub(r"(?:[A-Za-z]:[\\/]|file://|/(?:Users|home|tmp)/)\S+","[local path omitted]",value)
    if re.search(r"\\(?:documentclass|begin|input|include|write|usepackage)\b",value): return "Source-backed evidence (source text kept local)"
    return value[:limit]

def safe_job_url(value):
    if not isinstance(value,str) or not value: return None
    try:
        result=canonical_url(value)
        return result if urlsplit(result).scheme=="https" else None
    except (ValueError,TypeError,DiscoveryError): return None

def _runs(service, profile_id):
    # Scope the SQL read itself: the demo never loads private run records.
    with service.store.connect() as db:
        return [json.loads(row[0]) for row in db.execute("SELECT data FROM records WHERE kind='run' AND json_extract(data,'$.profile_id')=? AND json_extract(data,'$.kind')='opportunity' ORDER BY id",(profile_id,))]

def _synthetic_graph(service):
    profile=service.profile("synthetic")
    if profile.get("kind") != "synthetic": raise ValueError("Synthetic profile required")
    profile={key:profile.get(key) for key in ("id","name","kind","skills","evidence")}
    jobs, applications = {}, []
    for run in _runs(service,"synthetic"):
        ref=run.get("stages",{}).get("retrieve_jd",{}).get("result_ref")
        if not ref: continue
        stored=service.artifact(ref).get("data",{})
        job=stored.get("job",stored)
        if not isinstance(job,dict) or job.get("verification_status") not in {"FIXTURE","OPEN_VERIFIED"}: continue
        job={key:job.get(key) for key in ("id","company_id","company","title","location","requirements","preferred","description","verification_status","mode")}
        job["id"]=run["job_id"];jobs[job["id"]]=job
        application={key:run.get(key) for key in ("id","job_id","kind","profile_id","version","status","stages")}
        prepared=run.get("stages",{}).get("tailor_resume",{}).get("result_ref")
        if prepared:
            material=service.artifact(prepared).get("data",{}).get("data",{})
            claims=material.get("resume_claims",[])
            application.update(resume_markdown="\n".join(c.get("text","") for c in claims),evidence_ids=[c.get("evidence_id") for c in claims])
        applications.append(application)
    nodes,edges=GraphMemory._projection({"candidate":profile,"jobs":list(jobs.values()),"contacts":[],"applications":applications})
    return {"provider":"LOCAL synthetic projection","nodes":[{"key":key,"type":value["label"],"payload":value["payload"]} for key,value in nodes.items()],
            "edges":[{"source":a,"relation":kind,"target":b} for a,kind,b in edges],"omitted_nodes":0,"omitted_edges":0}

def _graphs(service, referrals, mode):
    if mode=="demo": return [_synthetic_graph(service)]
    profile=service.profile("private")
    if profile.get("kind") != "private": raise ValueError("Private profile required")
    with service._lock:
        memory,_=service._graph_context(profile)
        prepared=memory.export_graph()
    # The legacy preparation projection assigns KNOWS indiscriminately. Only
    # authoritative evidence-backed ReferralMemory may supply contact topology.
    removed={row["key"] for row in prepared["nodes"] if row["type"] in {"Contact","Interaction"}}
    prepared["nodes"]=[row for row in prepared["nodes"] if row["key"] not in removed]
    prepared["edges"]=[row for row in prepared["edges"] if row["source"] not in removed and row["target"] not in removed]
    result=[prepared]
    if referrals is not None:
        with referrals._lock: result.append(referrals._graph("private").export_graph())
    return result

def _pdf_action(service, run_id):
    if not isinstance(run_id,str) or not RUN_ID.fullmatch(run_id): return None
    try:
        run=service.run(run_id)
        if run.get("profile_id") != "private": return None
        reference=run.get("stages",{}).get("tailor_resume",{}).get("result_ref")
        rendered=service.artifact(reference).get("data",{}).get("rendered",{}) if reference else {}
        if rendered.get("pdf_status") != "COMPILED" or not rendered.get("pdf_path"): return None
        storage=rendered.get("storage_key") or run_id
        if not isinstance(storage,str) or not RUN_ID.fullmatch(storage): return None
        path=Path(rendered["pdf_path"]).resolve()
        root=(service.data_dir/"outputs"/storage).resolve()
        if root not in path.parents or not path.is_file(): return None
        return {"kind":"resume","label":"Open compiled resume","target":f"/api/v2/runs/{run_id}/resume/pdf"}
    except (ValueError,KeyError,OSError,TypeError): return None

def _private_node(row, service, resume_owners, job_context, mode):
    kind,payload=row["type"],row["payload"]
    payload=payload if isinstance(payload,dict) else {}
    output_kind="Preparation" if kind=="Application" and payload.get("kind")=="opportunity" and not payload.get("applied_at") else kind
    label=kind;summary="Stored relationship record";details=[];actions=[]
    def add(label,value):
        value=text(value,420)
        if value: details.append({"label":label,"value":value})
    if kind=="Candidate":
        label=text(payload.get("name")) or "Candidate";summary="Resume evidence and career activity"
        add("Profile","Synthetic verification" if mode=="demo" else "Private local profile")
    elif kind in {"Experience","Project"}:
        label=text(payload.get("title") or payload.get("name") or payload.get("claim"),88) or kind
        summary=text(payload.get("claim"),320);add("Verified",payload.get("verified") is True)
        add("Evidence",payload.get("claim"))
    elif kind=="Skill": label=text(payload.get("name")) or "Skill";summary="Skill linked to candidate evidence and opportunities"
    elif kind=="Company": label=text(payload.get("name") or payload.get("id")) or "Company";summary="Employer linked to stored opportunities"
    elif kind=="Job":
        label=text(payload.get("title")) or "Opportunity";summary=text(payload.get("company")) or "Stored opportunity"
        add("Company",payload.get("company"));add("Location",payload.get("location"));add("Availability",payload.get("verification_status"))
        target=safe_job_url(payload.get("application_url"))
        if mode=="private" and target: actions.append({"kind":"job","label":"Open employer posting","target":target})
    elif kind=="Application":
        label="Preparation" if output_kind=="Preparation" else "Application record"
        summary="Saved application materials and review state" if output_kind=="Preparation" else "Recorded application history"
        context=job_context.get(row["key"],{})
        if context.get("title"):
            label=" · ".join(part for part in (text(context.get("company"),80),text(context.get("title"),120)) if part)
        add("Current state",payload.get("status"));add("Material version",payload.get("version"))
        identity=payload.get("id")
        if mode=="private" and payload.get("kind")=="opportunity" and isinstance(identity,str) and RUN_ID.fullmatch(identity):
            actions.append({"kind":"run","label":"Review preparation" if output_kind=="Preparation" else "Review application","target":identity})
    elif kind=="ResumeVersion":
        label="Resume version "+text(payload.get("version") or "saved");summary="Saved source-backed resume selection"
        context=job_context.get(row["key"],{})
        if context.get("company"): label=text(context["company"],100)+" · Resume v"+text(payload.get("version") or "saved")
        if context.get("title"): summary=text(context["title"],240)
        add("Selected evidence",len(payload.get("evidence_ids",[])))
        action=_pdf_action(service,resume_owners.get(row["key"])) if mode=="private" else None
        if action: actions.append(action)
    elif kind=="Contact":
        label=text(payload.get("name")) or "Professional contact";summary=text(payload.get("role")) or "Sourced professional"
        add("Relationship",payload.get("relationship_class"));add("Role",payload.get("role"));add("Employer verified",payload.get("current_employer_verified") is True)
        add("Evidence source",payload.get("source"));add("Employer checked",payload.get("checked_at"))
        add("Email verification category",payload.get("email_status"))
    elif kind=="ReferralRequest":
        label="Referral request";summary="Manual outreach and durable response waiting"
        add("Current state",payload.get("status"));add("Referral",payload.get("referral_status"));add("Follow-up",payload.get("followup_status"));add("Waiting deadline",payload.get("deadline"))
    elif kind=="Policy":
        label="Company policy";summary="Recorded restrictions and uncertainty"
        add("Verification",payload.get("status"));add("Application limit",payload.get("application_limit"));add("Window days",payload.get("window_days"));add("Referral required",payload.get("referral_before_apply"))
    elif kind in {"University","PreviousEmployer"}:label=text(payload.get("name")) or kind;summary="Explicitly sourced professional background"
    elif kind=="ProfessionalInteraction":label="Professional interaction";summary="Recorded interaction evidence; correspondence kept local";add("Source",payload.get("source"))
    node={"id":"node-"+digest(row["key"]),"type":output_kind,"label":label,"summary":summary,"details":details}
    status=payload.get("status")
    if isinstance(status,str) and STATUS.fullmatch(status): node["status"]=status
    if actions: node["actions"]=actions
    return node

def career_map(service, referrals=None, *, mode="redacted", max_nodes=300, max_edges=700):
    if mode not in {"private","redacted","demo"}: raise ValueError("Choose private, redacted or demo")
    if type(max_nodes) is not int or not 1<=max_nodes<=500 or type(max_edges) is not int or not 1<=max_edges<=1500: raise ValueError("Bounded map limits required")
    graphs=_graphs(service,referrals,mode)
    merged={};links=set()
    for graph in graphs:
        for row in graph["nodes"]:
            if row["type"] not in TYPES or not isinstance(row.get("key"),str): continue
            old=merged.get(row["key"])
            if old and old["type"]!=row["type"]: continue
            merged[row["key"]]={**row,"payload":{**(old or {}).get("payload",{}),**row.get("payload",{})}}
        for edge in graph["edges"]:
            if edge["relation"] in RELATIONS:links.add((edge["source"],edge["relation"],edge["target"]))
    links={edge for edge in links if edge[0] in merged and edge[2] in merged}
    selected=sorted(merged.values(),key=lambda row:(PRIORITY.get(row["type"],99),row["key"]))[:max_nodes]
    keys={row["key"] for row in selected}
    chosen=sorted(edge for edge in links if edge[0] in keys and edge[2] in keys)[:max_edges]
    resume_owners={target:merged[source]["payload"].get("id") for source,kind,target in links if kind=="USES" and merged[source]["type"]=="Application"}
    job_context={source:merged[target]["payload"] for source,kind,target in sorted(links)
                 if kind=="TARGETS" and merged[target]["type"]=="Job"}
    for source,kind,target in sorted(links):
        if kind=="USES" and merged[target]["type"]=="ResumeVersion" and source in job_context:
            job_context[target]=job_context[source]
    counters=Counter();nodes=[];mapped={}
    for row in selected:
        if mode=="redacted":
            kind="Evidence" if row["type"] in {"Experience","Project"} else "Preparation" if row["type"]=="Application" and row["payload"].get("kind")=="opportunity" and not row["payload"].get("applied_at") else row["type"]
            counters[kind]+=1
            node={"id":f"n{len(nodes)+1}","type":kind,"label":kind+" "+str(counters[kind]),"summary":"Actual stored relationship; identifying details withheld","details":[]}
        else: node=_private_node(row,service,resume_owners,job_context,mode)
        mapped[row["key"]]=node["id"];nodes.append(node)
    edges=[{"id":f"e{index+1}","source":mapped[a],"target":mapped[b],"label":RELATIONS[kind]} for index,(a,kind,b) in enumerate(chosen)]
    providers=sorted({graph["provider"] for graph in graphs})
    return {"mode":mode,"title":{"private":"Your Career Map","redacted":"Career Map · redacted view","demo":"Career Map · synthetic demonstration"}[mode],
        "description":{"private":"Your saved resume evidence, opportunities, preparations and sourced relationship memory.","redacted":"Your saved career connections with anonymous labels. Counts and relationships reflect the real local data.","demo":"Preserved synthetic profile and preparation artifacts only; no private profile, contacts or mail."}[mode],
        "provider":" + ".join(providers),"checked_at":None if mode=="redacted" else datetime.now(timezone.utc).isoformat(),
        "counts":{"nodes":len(nodes),"edges":len(edges),"by_type":dict(Counter(node["type"] for node in nodes)),
            "omitted_nodes":len(merged)-len(nodes)+sum(graph.get("omitted_nodes",0) for graph in graphs),
            "omitted_edges":len(links)-len(edges)+sum(graph.get("omitted_edges",0) for graph in graphs)},
        "nodes":nodes,"edges":edges,"redacted":mode=="redacted",
        "source_notes":["Read-only derived view; no research, model call, outreach or application is started.",
            "Graph memory is derived from local authoritative records; the local database retains approvals and workflow state.",
            "Resume-to-evidence links use explicit evidence identifiers in saved material selections; no claim-text matching is inferred.",
            "Public professionals are not assumed known; confirmed relationship edges require explicit evidence.",
            "Demo uses preserved synthetic artifacts." if mode=="demo" else "Preparation and relationship graph projections are combined; duplicate entities are merged.",
            "Bounded output; omitted counts report any display limits."]}
