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
            sk = node("Skill", str(skill).casefold(), {"name": skill})
            link(ck, "HAS_SKILL", sk)
        for evidence in candidate.get("evidence", []):
            label = "Project" if evidence.get("kind", "").lower() == "project" else "Experience"
            ek = node(label, evidence["id"], evidence)
            link(ck, "HAS_EVIDENCE", ek)
            link(ck, "HAS_PROJECT" if label == "Project" else "HAS_EXPERIENCE", ek)
            for skill in evidence.get("skills", []):
                sk = node("Skill", str(skill).casefold(), {"name": skill})
                link(ek, "DEMONSTRATES" if label == "Project" else "USED_SKILL", sk)
        for job in snapshot.get("jobs", []):
            company_id = job["company_id"]
            co = node("Company", company_id, {"id": company_id, "name": job.get("company", company_id)})
            jk = node("Job", job["id"], job)
            link(co, "HAS_JOB", jk)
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

    def close(self):
        with self._lock:
            if self._closed:
                return
            if self._owner:
                self._run(self._conn.close)
                self._owner.shutdown(wait=True)
            self._closed = True
