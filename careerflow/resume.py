"""Local evidence ingestion and conservative, template-preserving LaTeX tailoring.

The original source is never changed. Generated text is escaped, facts are
selected by evidence ID, and compilation uses Tectonic's untrusted mode.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess

from .providers import mentioned_skills


ROOT = Path(__file__).resolve().parents[1]


def without_comments(source):
    return re.sub(r"(?<!\\)%[^\n]*", lambda m: " " * len(m[0]), source)


def argument(source, offset):
    while offset < len(source) and source[offset].isspace():
        offset += 1
    if offset >= len(source) or source[offset] != "{":
        raise ValueError("Expected a braced LaTeX argument")
    start, depth = offset + 1, 1
    offset += 1
    while offset < len(source):
        if source[offset] == "\\":
            offset += 2
            continue
        if source[offset] == "{":
            depth += 1
        elif source[offset] == "}":
            depth -= 1
            if depth == 0:
                return source[start:offset], start, offset, offset + 1
        offset += 1
    raise ValueError("Unbalanced LaTeX argument")


def plain_tex(value):
    value = without_comments(value)
    # Preserve visible link text; never turn a contact URL into evidence.
    for _ in range(8):
        before = value
        value = re.sub(r"\\href\{[^{}]*\}\{([^{}]*)\}", r"\1", value)
        value = re.sub(r"\\(?:vspace|hspace|fontsize)\*?\{[^{}]*\}", " ", value)
        value = re.sub(r"\\(?:textbf|textit|texttt|emph|underline|small|large|scshape)\{([^{}]*)\}", r"\1", value)
        if value == before:
            break
    value = re.sub(r"\\([%&#_{}$])", r"\1", value)
    value = re.sub(r"\\[A-Za-z@]+\*?(?:\[[^\]]*\])?", " ", value)
    return " ".join(value.replace("{", "").replace("}", "").replace("~", " ").split())


def escape_tex(value):
    escapes = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "$": r"\$", "&": r"\&",
               "#": r"\#", "%": r"\%", "_": r"\_", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}
    return "".join(escapes.get(c, c) for c in str(value))


def validate_source(source):
    active = without_comments(source)
    blocked = r"(?:write\d*|openin|openout|read|readline|catcode|csname|endcsname|directlua|special|include|includegraphics|VerbatimInput|immediate|newread|newwrite|everyjob|scantokens|pdfobj|pdfliteral|usepackage\s*\{(?:shellesc|minted)\})"
    if re.search(r"\\" + blocked + r"(?![A-Za-z])", active, re.I) or "^^" in active:
        raise ValueError("Unsafe LaTeX command")
    for match in re.finditer(r"\\input\b", active):
        value, _, _, _ = argument(active, match.end())
        if value != "glyphtounicode":
            raise ValueError("Arbitrary LaTeX input is disabled")


class ResumeManager:
    def __init__(self, master_path=None, private_root=None, compiler=None):
        self.master_path = Path(master_path or os.getenv("CAREERFLOW_RESUME_PATH", ROOT / ".local/private/resume/master.tex"))
        self.private_root = Path(private_root or ROOT / ".local/private/v2/resumes").resolve()
        self.compiler = compiler

    def ingest_private(self):
        raw = self.master_path.read_bytes()
        source = raw.decode("utf-8-sig")
        active = without_comments(source)
        body = active.find(r"\begin{document}")
        if body < 0:
            raise ValueError("Master resume has no document body")
        section, heading, evidence, records = "", {}, [], []
        pattern = re.compile(r"\\(section|resumeSubheadingNoSpace|resumeSubheading|resumeProjectHeading|resumeItem)\b")
        consumed = body
        for match in pattern.finditer(active, body):
            if match.start() < consumed:
                continue
            command = match[1]
            count = 4 if command in {"resumeSubheadingNoSpace", "resumeSubheading"} else 2 if command == "resumeProjectHeading" else 1
            args, spans, end = [], [], match.end()
            try:
                for _ in range(count):
                    value, start, stop, end = argument(active, end)
                    args.append(plain_tex(value)); spans.append([start, stop])
            except ValueError:
                continue
            consumed = end
            if command == "section":
                section, heading = args[0], {}
                continue
            kind = "education" if "education" in section.lower() else "project" if "project" in section.lower() else "employment" if "experience" in section.lower() else "achievement"
            if command.startswith("resumeSubheading") or command == "resumeProjectHeading":
                heading = {"organization": args[0] if count == 4 else "", "title": args[2] if count == 4 else args[0], "period": args[1], "kind": kind}
                records.append(dict(heading))
                if kind != "education":
                    continue
                claim = " | ".join(args)
                span = None
            else:
                claim, span = args[0], spans[0]
            if not claim:
                continue
            identity = "|".join([kind, heading.get("organization", ""), heading.get("title", ""), heading.get("period", ""), claim])
            evidence.append({"id": "ev-" + hashlib.sha256(identity.encode()).hexdigest()[:20], "claim": claim,
                             "kind": kind, "section": section, "title": heading.get("title", section),
                             "organization": heading.get("organization", ""), "period": heading.get("period", ""),
                             "skills": mentioned_skills(claim), "verified": True,
                             "verification_source": "user_provided_master_resume", "source_span": span,
                             "command_span": [match.start(), end] if span else None})
        skills = mentioned_skills(plain_tex(active[body:]))
        return {"id": "private", "name": "Private candidate", "mode": "PRIVATE", "seniority": "early-career",
                "skills": skills, "evidence": evidence, "education": [r for r in records if r["kind"] == "education"],
                "employment": [r for r in records if r["kind"] == "employment"], "projects": [r for r in records if r["kind"] == "project"],
                "history_complete": False, "known_contacts": [], "source_sha256": hashlib.sha256(raw).hexdigest(),
                "preferences": {"locations": ["United States"], "relocation": True, "work_arrangements": ["onsite", "hybrid", "remote"]}}

    def render(self, profile, job, materials, output_dir):
        target = Path(output_dir).resolve()
        if target != self.private_root and self.private_root not in target.parents:
            raise ValueError("Resume output must stay in private storage")
        target.mkdir(parents=True, exist_ok=True)
        evidence = {e["id"]: e for e in profile.get("evidence", []) if e.get("verified")}
        claims = materials.get("resume_claims", [])
        for claim in claims:
            item = evidence.get(claim.get("evidence_id"))
            if not item or claim.get("text") != item["claim"]:
                raise ValueError("Resume claim must match reviewed evidence exactly")
        if not claims:
            claims = [{"evidence_id": e["id"], "text": e["claim"]} for e in list(evidence.values())[:6]]
        selected = {c["evidence_id"] for c in claims}
        is_private = profile.get("mode") == "PRIVATE" or profile.get("kind") == "private"
        master_bytes = self.master_path.read_bytes() if self.master_path.exists() else None
        source_hash = hashlib.sha256(master_bytes).hexdigest() if master_bytes else None
        changes = []
        if is_private:
            if not master_bytes or profile.get("source_sha256") != source_hash:
                raise ValueError("Master resume changed; ingest and review its evidence again")
            source = master_bytes.decode("utf-8-sig")
            edits = []
            for identity, item in evidence.items():
                if not item.get("source_span"):
                    continue
                start, end = item["source_span"]
                if identity in selected:
                    edits.append((start, end, escape_tex(item["claim"])))
                    changes.append({"evidence_id": identity, "action": "retained_verified_claim"})
                elif item.get("command_span"):
                    start, end = item["command_span"]
                    edits.append((start, end, ""))
                    changes.append({"evidence_id": identity, "action": "omitted_for_relevance"})
            for start, end, value in sorted(edits, reverse=True):
                source = source[:start] + value + source[end:]
            template_preserved = True
        else:
            preamble = master_bytes.decode("utf-8-sig").split(r"\begin{document}", 1)[0] if master_bytes else self._fallback_template()
            source = preamble + "\n\\begin{document}\n\\begin{center}\n{\\Huge\\bfseries " + escape_tex(profile.get("name", "Synthetic Candidate")) + "}\\\\\nSynthetic verification profile\n\\end{center}\n"
            source += "\\section{Relevant Experience}\n\\begin{itemize}\n"
            for claim in claims:
                source += "\\resumeItem{" + escape_tex(claim["text"]) + "}\n"
                changes.append({"evidence_id": claim["evidence_id"], "action": "selected_verified_claim"})
            source += "\\end{itemize}\n\\section{Skills}\n" + escape_tex(", ".join(profile.get("skills", []))) + "\n\\end{document}\n"
            template_preserved = bool(master_bytes)
        # The master is a pdfTeX template. Tectonic uses XeTeX, which already
        # emits Unicode mappings and has no pdfTeX glyph mapping primitives.
        # Guard those two engine-specific lines without altering its design.
        source = source.replace(r"\input{glyphtounicode}", r"\ifdefined\pdfglyphtounicode\input{glyphtounicode}\fi")
        source = source.replace(r"\pdfgentounicode=1", r"\ifdefined\pdfgentounicode\pdfgentounicode=1\fi")
        validate_source(source)
        path = target / "tailored-resume.tex"
        with path.open("w", encoding="utf-8", newline="") as output:
            output.write(source)
        result = {"tex_path": str(path), "pdf_path": None, "pdf_status": "UNAVAILABLE", "compile_error_code": None,
                  "changes": changes, "source_sha256": source_hash, "template_preserved": template_preserved,
                  "claim_rewriting": "Conservative exact-evidence selection; no new facts or metrics"}
        result.update(self.compile(path))
        return result

    @staticmethod
    def _fallback_template():
        return "\\documentclass[11pt]{article}\n\\usepackage[margin=0.75in]{geometry}\n\\newcommand{\\resumeItem}[1]{\\item #1}\n"

    def compile(self, path):
        path = Path(path).resolve()
        validate_source(path.read_text(encoding="utf-8"))
        compiler = self.compiler or shutil.which("tectonic")
        if not compiler:
            return {"pdf_status": "UNAVAILABLE", "compile_error_code": "TECTONIC_NOT_INSTALLED"}
        environment = {k: v for k, v in os.environ.items() if k.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME", "FONTCONFIG_PATH", "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR"}}
        try:
            completed = subprocess.run([str(compiler), "-X", "compile", "--untrusted", "--keep-logs", "--outdir", str(path.parent), str(path)],
                                       cwd=path.parent, env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90, check=False)
            (path.parent / "compile.log").write_bytes(completed.stdout)
            pdf = path.with_suffix(".pdf")
            if completed.returncode == 0 and pdf.exists():
                return {"pdf_path": str(pdf), "pdf_status": "COMPILED", "compile_error_code": None}
            return {"pdf_status": "FAILED", "compile_error_code": "TEX_COMPILATION_FAILED", "compile_log_path": str(path.parent / "compile.log")}
        except subprocess.TimeoutExpired as exc:
            log = path.parent / "compile.log"
            log.write_bytes((exc.stdout or b"") + b"\nCompilation exceeded the 90 second limit. Source retained.\n")
            return {"pdf_status": "FAILED", "compile_error_code": "TEX_COMPILER_TIMEOUT", "compile_log_path": str(log)}
        except OSError:
            return {"pdf_status": "FAILED", "compile_error_code": "TEX_COMPILER_UNAVAILABLE_OR_TIMEOUT"}
