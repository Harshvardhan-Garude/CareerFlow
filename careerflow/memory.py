"""Persistent, rebuildable relationship memory; transactional truth stays in SQLite.

Relate's connection is thread-affine, so all native calls execute on one owner
thread. The explicit local mode is a JSON projection, never advertised as Relate.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import threading
from typing import Any

from .evidence_selection import DEFAULT_EVIDENCE_LIMIT, job_skill_matches, select_graph_evidence, skill_key


class GraphMemory:
    def __init__(self, path: str | Path, mode: str = "relate"):
        if mode not in {"relate", "local"}:
            raise ValueError("Memory mode must be relate or local")
        self.path, self.mode = Path(path), mode
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._closed = False
        self._owner = None
        self._conn = None
        self._snapshot: dict[str, Any] = {}
        if mode == "relate":
            import relate
            self._owner = ThreadPoolExecutor(max_workers=1, thread_name_prefix="careerflow-relate")
            try:
                self._conn = self._owner.submit(relate.connect, str(self.path)).result()
            except Exception:
                self._owner.shutdown(wait=True)
                raise
        else:
            self.path = self.path.with_suffix(".snapshot.json")
            if self.path.exists():
                self._snapshot = json.loads(self.path.read_text(encoding="utf-8"))

    def _run(self, fn):
        if self._closed:
            raise RuntimeError("Graph memory is closed")
        return self._owner.submit(fn).result()

    @staticmethod
    def _projection(snapshot: dict) -> tuple[dict, list]:
        nodes: dict[str, dict] = {}
        edges: list[tuple[str, str, str]] = []
        if not snapshot:
            return nodes, edges

        def node(label, identity, payload):
            key = f"{label}:{identity}"
            nodes[key] = {"key": key, "label": label, "payload": payload}
            return key

        def link(source, kind, target):
            edge = (source, kind, target)
            if edge not in edges:
                edges.append(edge)

        candidate = snapshot.get("candidate") or snapshot.get("profile") or {}
        candidate_id = candidate.get("id", "demo-candidate")
        ck = node("Candidate", candidate_id, candidate)
        for skill in candidate.get("skills", []):
            sk = node("Skill", skill_key(skill), {"name": skill_key(skill)})
            link(ck, "HAS_SKILL", sk)
        for evidence in candidate.get("evidence", []):
            label = "Project" if evidence.get("kind", "").lower() == "project" else "Experience"
            ek = node(label, evidence["id"], evidence)
            link(ck, "HAS_EVIDENCE", ek)
            link(ck, "HAS_PROJECT" if label == "Project" else "HAS_EXPERIENCE", ek)
            for skill in evidence.get("skills", []):
                sk = node("Skill", skill_key(skill), {"name": skill_key(skill)})
                link(ek, "DEMONSTRATES" if label == "Project" else "USED_SKILL", sk)
        for job in snapshot.get("jobs", []):
            company_id = job["company_id"]
            co = node("Company", company_id, {"id": company_id, "name": job.get("company", company_id)})
            jk = node("Job", job["id"], job)
            link(co, "HAS_JOB", jk)
            vocabulary = [s for e in candidate.get("evidence", []) if e.get("verified") is True for s in e.get("skills", [])]
            for skill in job_skill_matches(job, vocabulary):
                sk = node("Skill", skill, {"name": skill})
                link(jk, "USES_SKILL", sk)
        for policy in snapshot.get("policies", []):
            company_id = policy["company_id"]
            co = f"Company:{company_id}"
            if co not in nodes:
                co = node("Company", company_id, {"id": company_id})
            pk = node("Policy", policy.get("id", company_id), policy)
            link(co, "HAS_POLICY", pk)
        contacts = snapshot.get("contacts", candidate.get("contacts", []))
        for contact in contacts:
            company_id = contact["company_id"]
            co = f"Company:{company_id}"
            if co not in nodes:
                co = node("Company", company_id, {"id": company_id})
            tk = node("Contact", contact["id"], contact)
            link(ck, "KNOWS", tk)
            link(tk, "WORKS_AT", co)
        for app in snapshot.get("applications", []):
            ak = node("Application", app["id"], app)
            link(ck, "HAS_APPLICATION", ak)
            jk = f"Job:{app.get('job_id')}"
            if jk in nodes:
                link(ak, "TARGETS", jk)
            if app.get("resume_markdown"):
                rk = node("ResumeVersion", f"{app['id']}:{app.get('version', 1)}", {
                    "version": app.get("version", 1), "resume_markdown": app["resume_markdown"],
                    "evidence_ids": app.get("evidence_ids", []),
                })
                link(ak, "USES", rk)
            for interaction in app.get("interactions", []):
                ik = node("Interaction", interaction["id"], interaction)
                link(ak, "HAS_INTERACTION", ik)
        for interaction in snapshot.get("interactions", []):
            ik = node("Interaction", interaction["id"], interaction)
            ak = f"Application:{interaction.get('application_id')}"
            if ak in nodes:
                link(ak, "HAS_INTERACTION", ik)
        for saved in list(nodes.values()):
            if saved["label"] != "ResumeVersion": continue
            for identity in saved["payload"].get("evidence_ids", []):
                for label in ("Experience", "Project"):
                    target = f"{label}:{identity}"
                    if target in nodes: link(saved["key"], "INCLUDES_EVIDENCE", target)
        return nodes, edges

    def sync_snapshot(self, snapshot: dict) -> None:
        """Atomically refresh the projection. No eligibility decisions are made here."""
        # JSON copy prevents callers mutating an in-flight projection.
        snapshot = json.loads(json.dumps(snapshot))
        with self._lock:
            if self.mode == "local":
                temporary = self.path.with_suffix(".tmp")
                temporary.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
                temporary.replace(self.path)
                self._snapshot = snapshot
                return
            nodes, edges = self._projection(snapshot)

            def write():
                self._conn.autocommit = False
                try:
                    self._conn.execute("MATCH (n:CFNode) DETACH DELETE n")
                    for item in nodes.values():
                        # Labels come solely from the fixed internal projection above.
                        self._conn.execute(
                            f"CREATE (:CFNode:{item['label']} {{key: $key, payload: $payload}})",
                            {"key": item["key"], "payload": json.dumps(item["payload"], ensure_ascii=False)},
                        )
                    for source, kind, target in edges:
                        self._conn.execute(
                            f"MATCH (a:CFNode {{key: $source}}), (b:CFNode {{key: $target}}) CREATE (a)-[:{kind}]->(b)",
                            {"source": source, "target": target},
                        )
                    self._conn.commit()
                except Exception:
                    self._conn.rollback()
                    raise
                finally:
                    self._conn.autocommit = True
            self._run(write)

    def _read(self, query, params):
        return self._run(lambda: [json.loads(r["payload"]) for r in self._conn.execute(query, params).fetchall()])

    def evidence_for_candidate(self, candidate_id: str) -> list[dict]:
        with self._lock:
            if self.mode == "local":
                candidate = self._snapshot.get("candidate", self._snapshot.get("profile", {}))
                return list(candidate.get("evidence", [])) if candidate.get("id") == candidate_id else []
            return self._read(
                "MATCH (:Candidate {key: $key})-[:HAS_EVIDENCE]->(e) RETURN e.payload AS payload",
                {"key": f"Candidate:{candidate_id}"},
            )

    def contacts_for_company(self, candidate_id: str, company_id: str) -> list[dict]:
        with self._lock:
            if self.mode == "local":
                candidate = self._snapshot.get("candidate", self._snapshot.get("profile", {}))
                if candidate.get("id") != candidate_id:
                    return []
                return [c for c in self._snapshot.get("contacts", candidate.get("contacts", [])) if c.get("company_id") == company_id]
            return self._read(
                "MATCH (:Candidate {key: $candidate})-[:KNOWS]->(c:Contact)-[:WORKS_AT]->(:Company {key: $company}) RETURN c.payload AS payload",
                {"candidate": f"Candidate:{candidate_id}", "company": f"Company:{company_id}"},
            )

    def evidence_for_job(self, candidate_id: str, job_id: str, limit: int = DEFAULT_EVIDENCE_LIMIT) -> dict:
        """Retrieve/rank verified facts using actual job/skill/evidence paths.

        The native mode deliberately never reads the in-memory JSON snapshot.
        Missing or disconnected graph nodes produce no fabricated fallback.
        """
        with self._lock:
            if self.mode == "local":
                candidate = self._snapshot.get("candidate", self._snapshot.get("profile", {}))
                facts = list(candidate.get("evidence", [])) if candidate.get("id") == candidate_id else []
                job = next((j for j in self._snapshot.get("jobs", []) if j.get("id") == job_id), None)
                weights = job_skill_matches(job or {}, [s for e in facts for s in e.get("skills", [])])
                paths = {e["id"]: [skill_key(s) for s in e.get("skills", []) if skill_key(s) in weights] for e in facts}
            else:
                jobs = self._read("MATCH (j:Job {key: $job}) RETURN j.payload AS payload", {"job": f"Job:{job_id}"})
                job = jobs[0] if jobs else None
                facts = self.evidence_for_candidate(candidate_id)
                def read_paths():
                    rows = self._conn.execute(
                        "MATCH (:Candidate {key: $candidate})-[:HAS_EVIDENCE]->(e)-[r]->(s:Skill)<-[:USES_SKILL]-(:Job {key: $job}) "
                        "RETURN e.payload AS evidence, s.payload AS skill",
                        {"candidate": f"Candidate:{candidate_id}", "job": f"Job:{job_id}"},
                    ).fetchall()
                    return [(json.loads(row["evidence"])["id"], json.loads(row["skill"])["name"]) for row in rows]
                paths = {}
                for identity, skill in self._run(read_paths):
                    paths.setdefault(identity, []).append(skill)
            if job is None:
                raise ValueError("Job is absent from the graph projection")
            return select_graph_evidence(facts, job, paths, limit=limit,
                                         provider="Neo4j Relate" if self.mode == "relate" else "json")

    def policy_for_company(self, company_id: str) -> dict | None:
        with self._lock:
            if self.mode == "local":
                return next((p for p in self._snapshot.get("policies", []) if p.get("company_id") == company_id), None)
            rows = self._read(
                "MATCH (:Company {key: $key})-[:HAS_POLICY]->(p:Policy) RETURN p.payload AS payload",
                {"key": f"Company:{company_id}"},
            )
            return rows[0] if rows else None

    def applications_for_candidate(self, candidate_id: str) -> list[dict]:
        with self._lock:
            if self.mode == "local":
                candidate = self._snapshot.get("candidate", self._snapshot.get("profile", {}))
                return list(self._snapshot.get("applications", [])) if candidate.get("id") == candidate_id else []
            return self._read(
                "MATCH (:Candidate {key: $key})-[:HAS_APPLICATION]->(a:Application) RETURN a.payload AS payload",
                {"key": f"Candidate:{candidate_id}"},
            )

    def stats(self) -> dict:
        with self._lock:
            if self.mode == "local":
                nodes, edges = self._projection(self._snapshot)
                return {"provider": "json", "mode": "LOCAL", "nodes": len(nodes), "relationships": len(edges)}
            def read():
                nodes = self._conn.execute("MATCH (n:CFNode) RETURN count(n) AS total").single()["total"]
                edges = self._conn.execute("MATCH (:CFNode)-[r]->(:CFNode) RETURN count(r) AS total").single()["total"]
                return {"provider": "Neo4j Relate", "mode": "LOCAL", "nodes": nodes, "relationships": edges}
            return self._run(read)

    def export_graph(self, *, max_nodes=10000, max_edges=30000) -> dict:
        """Bounded local graph export; callers must separately allowlist payloads.

        Native rows are queried on the Relate owner thread, never reconstructed
        from a cached snapshot and presented as a successful Relate query.
        """
        if type(max_nodes) is not int or not 1 <= max_nodes <= 10000 or type(max_edges) is not int or not 1 <= max_edges <= 30000:
            raise ValueError("Bounded graph export limits are required")
        with self._lock:
            if self.mode == "local":
                projected, links = self._projection(self._snapshot)
                all_nodes = [{"key":key,"type":value["label"],"payload":value["payload"]} for key,value in sorted(projected.items())]
                all_edges = [{"source":a,"relation":kind,"target":b} for a,kind,b in sorted(links)]
                total_nodes, total_edges = len(all_nodes), len(all_edges)
                nodes = all_nodes[:max_nodes]
                keys = {node["key"] for node in nodes}
                edges = [edge for edge in all_edges if edge["source"] in keys and edge["target"] in keys][:max_edges]
                return {"provider":"LOCAL JSON projection (simulator)","nodes":nodes,"edges":edges,
                        "omitted_nodes":total_nodes-len(nodes),"omitted_edges":total_edges-len(edges)}
            def read():
                total_nodes = self._conn.execute("MATCH (n:CFNode) RETURN count(n) AS total").single()["total"]
                total_edges = self._conn.execute("MATCH (:CFNode)-[r]->(:CFNode) RETURN count(r) AS total").single()["total"]
                rows = self._conn.execute(f"MATCH (n:CFNode) RETURN n.key AS key, labels(n) AS labels, n.payload AS payload ORDER BY n.key LIMIT {max_nodes}").fetchall()
                nodes = [{"key":row["key"],"type":next((label for label in row["labels"] if label != "CFNode"),"Unknown"),
                          "payload":json.loads(row["payload"])} for row in rows]
                keys = {node["key"] for node in nodes}
                rows = self._conn.execute(f"MATCH (a:CFNode)-[r]->(b:CFNode) RETURN a.key AS source, type(r) AS relation, b.key AS target ORDER BY a.key, b.key LIMIT {max_edges}").fetchall()
                edges = [{"source":row["source"],"relation":row["relation"],"target":row["target"]} for row in rows if row["source"] in keys and row["target"] in keys]
                return {"provider":"Neo4j Relate","nodes":nodes,"edges":edges,
                        "omitted_nodes":total_nodes-len(nodes),"omitted_edges":total_edges-len(edges)}
            return self._run(read)

    def close(self):
        with self._lock:
            if self._closed:
                return
            if self._owner:
                self._run(self._conn.close)
                self._owner.shutdown(wait=True)
            self._closed = True
