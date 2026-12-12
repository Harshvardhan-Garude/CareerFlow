"""Evidence-backed referral graph; SQLite records remain authoritative."""
from __future__ import annotations

from .memory import GraphMemory


class ReferralMemory(GraphMemory):
    @staticmethod
    def _projection(snapshot):
        base = {k: v for k, v in snapshot.items() if k not in {"contacts", "interactions", "referrals"}}
        base["contacts"] = []
        nodes, edges = GraphMemory._projection(base)
        candidate = snapshot.get("candidate", {})
        ck = "Candidate:" + candidate.get("id", "private")

        def node(label, identity, value):
            key = label + ":" + identity
            nodes[key] = {"key": key, "label": label, "payload": value}
            return key

        def edge(a, kind, b):
            if (a, kind, b) not in edges:
                edges.append((a, kind, b))

        for contact in snapshot.get("contacts", []):
            tk = node("Contact", contact["id"], contact)
            co = "Company:" + contact["company_id"]
            if co not in nodes:
                node("Company", contact["company_id"], {"id": contact["company_id"]})
            if contact.get("current_employer_verified") is True:
                edge(tk, "WORKS_AT", co)
            relationship = contact.get("relationship_class")
            if relationship == "LINKEDIN_CONNECTION" and contact.get("evidence_refs"):
                edge(ck, "CONNECTED_TO", tk)
            if relationship in {"KNOWN_REFERRAL", "CONFIRMED_INTERACTION", "RECRUITER_RELATIONSHIP"} and contact.get("relationship_confirmed") is True and contact.get("evidence_refs"):
                edge(ck, "KNOWS", tk)
            for label, field, relation in (("University", "universities", "ATTENDED"), ("PreviousEmployer", "previous_employers", "WORKED_AT")):
                for claim in contact.get(field, []):
                    if claim.get("verified") is True and claim.get("source_url"):
                        identity = claim["name"].strip().casefold()
                        target = node(label, identity, {"name": claim["name"]})
                        edge(tk, relation, target)
        # Candidate background is accepted only from explicit verified facts.
        for label, field, relation in (("University", "universities", "ATTENDED"), ("PreviousEmployer", "previous_employers", "WORKED_AT")):
            for claim in candidate.get(field, []):
                if claim.get("verified") is True and claim.get("evidence_ref"):
                    target = node(label, claim["name"].strip().casefold(), {"name": claim["name"]})
                    edge(ck, relation, target)
        for interaction in snapshot.get("interactions", []):
            tk = "Contact:" + interaction["contact_id"]
            if tk in nodes:
                ik = node("ProfessionalInteraction", interaction["id"], interaction)
                edge(tk, "HAS_INTERACTION", ik)
                if interaction.get("confirmed") is True:
                    edge(ck, "HAS_INTERACTION", ik)
        for referral in snapshot.get("referrals", []):
            rk = node("ReferralRequest", referral["id"], referral)
            jk, tk = "Job:" + referral["job_id"], "Contact:" + str(referral.get("contact_id"))
            if jk in nodes:
                edge(rk, "TARGETS", jk)
            if tk in nodes:
                edge(rk, "INVOLVES", tk)
            edge(ck, "HAS_REFERRAL", rk)
        return nodes, edges

    def contacts_for_job(self, candidate_id, job_id):
        """Read employment and relationship paths from the actual graph."""
        with self._lock:
            if self.mode == "local":
                nodes, edges = self._projection(self._snapshot)
                company = next((a for a, kind, b in edges if kind == "HAS_JOB" and b == "Job:" + job_id), None)
                keys = {a for a, kind, b in edges if kind == "WORKS_AT" and b == company}
                rows = [dict(nodes[key]["payload"]) for key in sorted(keys)]
                known = {b for a, kind, b in edges if a == "Candidate:" + candidate_id and kind == "KNOWS"}
                connected = {b for a, kind, b in edges if a == "Candidate:" + candidate_id and kind == "CONNECTED_TO"}
            else:
                rows = self._read("MATCH (c:Contact)-[:WORKS_AT]->(:Company)-[:HAS_JOB]->(:Job {key:$job}) RETURN c.payload AS payload", {"job": "Job:" + job_id})
                known = {"Contact:" + r["id"] for r in self._read("MATCH (:Candidate {key:$candidate})-[:KNOWS]->(c:Contact) RETURN c.payload AS payload", {"candidate": "Candidate:" + candidate_id})}
                connected = {"Contact:" + r["id"] for r in self._read("MATCH (:Candidate {key:$candidate})-[:CONNECTED_TO]->(c:Contact) RETURN c.payload AS payload", {"candidate": "Candidate:" + candidate_id})}
            for row in rows:
                key = "Contact:" + row["id"]
                row["graph_relationship"] = "KNOWN" if key in known else "CONNECTED" if key in connected else "PUBLIC"
            return rows

    def shared_background(self, candidate_id, contact_id):
        with self._lock:
            if self.mode == "local":
                nodes, edges = self._projection(self._snapshot)
                a = {b for x, k, b in edges if x == "Candidate:" + candidate_id and k in {"ATTENDED", "WORKED_AT"}}
                b = {z for x, k, z in edges if x == "Contact:" + contact_id and k in {"ATTENDED", "WORKED_AT"}}
                return [nodes[k]["payload"] for k in sorted(a & b)]
            return self._read("MATCH (:Candidate {key:$candidate})-[a]->(b)<-[c]-(:Contact {key:$contact}) WHERE (b:University OR b:PreviousEmployer) RETURN b.payload AS payload", {"candidate": "Candidate:" + candidate_id, "contact": "Contact:" + contact_id})
