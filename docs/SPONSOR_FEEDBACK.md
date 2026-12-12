# Sponsor feedback from the implementation

Post-recording notes, December 11, 2026. Draft only; nothing submitted.

## Diagrid

- Worked: the actual V2 runtime preserved workflow identities across changed worker PIDs, resumed referral waiting, and retained completed activity results. Independently retrieved cloud metadata corroborated local execution records.
- Boundary: cloud history carries opaque references; the local artifact directory and global model ledger are still required for recovery. This should be prominent in bring-your-own-worker guidance.
- Observed limitation: this organization's connector exposed metadata-only, unsigned histories and withheld payloads. Documentation and dashboard cues should make that boundary obvious so developers do not infer payload inspection or signed evidence.
- Suggestion: provide a compact recovery comparison showing worker identity/PID changes, completed activity reuse and external-event handling. We assembled these facts from separate records to explain the demonstration.

## Nasiko

- Worked: the deployed model-free researcher executed actual Firecrawl search/scrape calls, returned results consumed by V2, and exposed independently retrieved sessions/traces.
- Observed friction: uploading a new version reset the connector's enabled flag while preserving tool rules. Upload success did not always establish that the running image was current.
- Observed friction: wildcard deny precedence blocked exact allow rules; bounded explicit tool permissions were needed. Search-mode catalogs initially exposed metadata tools rather than the desired operation.
- Observed friction: CLI display output could truncate an artifact. Reading the recorded session's full history recovered the result without repeating the research call.
- Suggestions: preserve/clearly report connector grants on deployment, show effective tool permissions, expose running-versus-registered version explicitly, and provide a consistent full-artifact output option and remaining capacity metadata.

## Neo4j Relate

- Worked: actual local graph retrieval contributed candidate evidence, contact/policy/history context and material relationships. SQLite continued to own transactional limits and approval versions.
- Observed integration requirement: graph connections are thread-affine. CareerFlow uses a dedicated owner thread and rebuildable projections.
- Product lesson: retrieving every profile fact was too broad for per-job approval. V3 adds job-specific selection and explains the chosen evidence before transmission.
- Suggestions: add concise FastAPI/thread-affinity examples and a worked example of evidence retrieval with stable source IDs and provenance-preserving updates.

## Firecrawl

- Worked: the direct route and Nasiko gateway route were independently exercised. Search and scrape can retrieve public information without giving a hosted researcher candidate or mailbox data.
- Observed boundary: a search result may be an aggregator, stale listing or irrelevant result; search success is not employer availability verification. The fresh V3 hosted search produced three aggregator hits that were excluded from the verified shortlist.
- Product lesson: separate source discovery, full-description retrieval and employer verification. Cache results and preserve uncertainty after an unknown provider outcome rather than blindly consuming credits again.
- Suggestions: clearer source/verification metadata and small examples for bounded job-board discovery, canonical URL handling and transparent credit accounting across MCP routes.

These are implementation observations, not claims of measured hours saved, improved hiring outcomes or vendor billing guarantees. Sources: `NASIKO.md`, `ARCHITECTURE.md`, `VERIFICATION.md`, V2 public evidence and the fresh V3 discovery manifest.
