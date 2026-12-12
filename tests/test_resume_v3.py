"""Source-backed reorder tests never open the real private master."""
from pathlib import Path
import copy

import pytest

from careerflow.resume import ResumeManager, repair_generated_lists


MASTER = r"""\documentclass{article}
\newcommand{\resumeItem}[1]{\item #1}
\begin{document}
\begin{center}Synthetic Test Name\end{center}
\section{Experience}
\resumeSubheading{Employer One}{2024--2026}{Engineer}{Remote}
\begin{itemize}
\resumeItem{Built \textbf{Python} services.}
\resumeItem{Optimized SQL queries.}
\resumeItem{Prepared internal reports.}
\end{itemize}
\resumeSubheading{Employer Two}{2022--2024}{Developer}{Remote}
\begin{itemize}
\resumeItem{Implemented React interfaces.}
\end{itemize}
\end{document}
"""


def manager(tmp_path):
    master = tmp_path / "master.tex"
    master.write_text(MASTER, encoding="utf-8")
    obj = ResumeManager(master, tmp_path / "outputs")
    obj.compile = lambda _: {"pdf_status": "UNAVAILABLE", "compile_error_code": "TEST_NO_COMPILER"}
    return obj, master


def claims(profile, indices):
    return [{"evidence_id": profile["evidence"][i]["id"], "text": profile["evidence"][i]["claim"]} for i in indices]


def test_reorders_exact_source_bullets_within_employer_and_preserves_formatting(tmp_path):
    renderer, master = manager(tmp_path)
    original = master.read_bytes()
    profile = renderer.ingest_private()
    result = renderer.render(profile, {}, {"resume_claims": claims(profile, [3, 1, 0])}, tmp_path / "outputs" / "one")
    text = Path(result["tex_path"]).read_text(encoding="utf-8")
    assert text.index("Optimized SQL") < text.index(r"Built \textbf{Python}")
    assert text.index("Employer Two") < text.index("Implemented React")
    assert text.index("Employer One") < text.index("Optimized SQL") < text.index("Employer Two")
    assert "Prepared internal reports" not in text
    assert master.read_bytes() == original
    assert any(c["action"] == "reordered_within_original_entry" for c in result["changes"])
    assert result["ordering_scope"] == "within_original_entry"


def test_mutated_profile_spans_cannot_remove_header_or_invent_master_claim(tmp_path):
    renderer, _ = manager(tmp_path)
    profile = renderer.ingest_private()
    profile["evidence"][0]["command_span"] = [0, 100]
    result = renderer.render(profile, {}, {"resume_claims": claims(profile, [0])}, tmp_path / "outputs" / "safe")
    assert Path(result["tex_path"]).read_text(encoding="utf-8").startswith(r"\documentclass{article}")
    changed = copy.deepcopy(profile)
    changed["evidence"][0]["claim"] = "Invented achievement."
    with pytest.raises(ValueError, match="unchanged master"):
        renderer.render(changed, {}, {"resume_claims": claims(changed, [0])}, tmp_path / "outputs" / "bad")


def test_empty_or_duplicate_selection_never_adds_unreviewed_default_claims(tmp_path):
    renderer, _ = manager(tmp_path)
    profile = renderer.ingest_private()
    with pytest.raises(ValueError, match="at least one"):
        renderer.render(profile, {}, {"resume_claims": []}, tmp_path / "outputs" / "empty")
    with pytest.raises(ValueError, match="distinct"):
        renderer.render(profile, {}, {"resume_claims": claims(profile, [0, 0])}, tmp_path / "outputs" / "duplicate")


def test_public_synthetic_template_never_reads_private_preamble_or_metadata(tmp_path, monkeypatch):
    renderer, master = manager(tmp_path)
    private_source = MASTER.replace(r"\begin{document}", r"\newcommand{\privateContact}{PRIVATE-PREAMBLE-CONTACT}" + "\n" +
                                     r"\hypersetup{pdfauthor={PRIVATE-AUTHOR-METADATA}}" + "\n" + r"\begin{document}")
    master.write_text(private_source, encoding="utf-8")
    original_read = Path.read_bytes
    def guarded_read(path):
        if path.resolve() == master.resolve():
            pytest.fail("Synthetic rendering read the private master")
        return original_read(path)
    monkeypatch.setattr(Path, "read_bytes", guarded_read)
    profile = {"name": "Alex Demo", "mode": "FIXTURE", "skills": ["Python"], "evidence": [
        {"id": "demo", "claim": "Built Python APIs with 20% fewer errors.", "verified": True}]}
    result = renderer.render(profile, {}, {"resume_claims": [{"evidence_id": "demo", "text": profile["evidence"][0]["claim"]}]},
                             tmp_path / "outputs" / "synthetic")
    text = Path(result["tex_path"]).read_text(encoding="utf-8")
    assert "PRIVATE-" not in text and "privateContact" not in text and "pdfauthor" not in text
    assert r"\documentclass[11pt]{article}" in text and r"\usepackage[margin=0.75in]{geometry}" in text
    assert "Alex Demo" in text and r"20\% fewer errors" in text
    assert result["template_source"] == "SAFE_SYNTHETIC_TEMPLATE" and result["template_preserved"] is False
    assert result["source_sha256"] is None
    assert master.read_text(encoding="utf-8") == private_source


def test_private_rendering_keeps_the_original_design_and_metadata(tmp_path):
    renderer, master = manager(tmp_path)
    source = MASTER.replace(r"\begin{document}", r"\usepackage{lmodern}" + "\n" + r"\begin{document}")
    master.write_text(source, encoding="utf-8")
    profile = renderer.ingest_private()
    result = renderer.render(profile, {}, {"resume_claims": claims(profile, [0])}, tmp_path / "outputs" / "private")
    text = Path(result["tex_path"]).read_text(encoding="utf-8")
    assert text.split(r"\begin{document}")[0] == source.split(r"\begin{document}")[0]
    assert result["template_preserved"] is True and result["template_source"] == "PRIVATE_MASTER"
    assert result["source_sha256"] == profile["source_sha256"]
    assert master.read_text(encoding="utf-8") == source


LIST_TEMPLATE = r"""\documentclass{article}
\newcommand{\resumeItem}[1]{\item #1}
\newcommand{\resumeSubheadingNoSpace}[4]{\item \textbf{#1} #2 #3 #4}
\newcommand{\resumeSubHeadingListStart}{\begin{itemize}}
\newcommand{\resumeSubHeadingListEnd}{\end{itemize}}
\newcommand{\resumeItemListStart}{\begin{itemize}}
\newcommand{\resumeItemListEnd}{\end{itemize}}
\begin{document}
\section{Experience}
\resumeSubheadingNoSpace{Example One}{2024--2026}{Engineer}{Remote}
\resumeItemListStart
\resumeItem{Built verified Python services.}
\resumeItemListEnd
\resumeSubheadingNoSpace{Example Two}{2022--2024}{Developer}{Remote}
\resumeItemListStart
% An omitted source bullet must not leave an empty list.
\vspace{-3pt}
\resumeItem{Prepared internal reports.}
\resumeItemListEnd
\section{Skills}
Python
\end{document}
"""


def test_private_copy_repairs_orphan_heading_and_selection_empty_list(tmp_path):
    master = tmp_path / "master.tex"
    master.write_bytes(LIST_TEMPLATE.replace("\n", "\r\n").encode())
    original = master.read_bytes()
    renderer = ResumeManager(master, tmp_path / "outputs")
    renderer.compile = lambda _: {"pdf_status": "UNAVAILABLE", "compile_error_code": "TEST_NO_COMPILER"}
    profile = renderer.ingest_private()
    result = renderer.render(profile, {}, {"resume_claims": claims(profile, [0])}, tmp_path / "outputs" / "fixed")
    text = Path(result["tex_path"]).read_text(encoding="utf-8")
    body = text.split(r"\begin{document}", 1)[1]
    assert body.count(r"\resumeSubHeadingListStart") == body.count(r"\resumeSubHeadingListEnd") == 1
    assert body.index(r"\resumeSubHeadingListStart") < body.index("Example One")
    assert body.index("Example Two") < body.index(r"\resumeSubHeadingListEnd") < body.index(r"\section{Skills}")
    assert body.count(r"\resumeItemListStart") == body.count(r"\resumeItemListEnd") == 1
    assert "Built verified Python services." in body and "Prepared internal reports." not in body
    assert {c["action"] for c in result["changes"]} >= {"restored_missing_heading_list", "removed_empty_bullet_list"}
    assert text.split(r"\begin{document}")[0] == LIST_TEMPLATE.split(r"\begin{document}")[0]
    assert master.read_bytes() == original


def test_balanced_template_lists_unchanged_and_repair_is_idempotent():
    balanced = LIST_TEMPLATE.replace(r"\section{Experience}", "\\section{Experience}\n\\resumeSubHeadingListStart").replace(
        r"\section{Skills}", "\\resumeSubHeadingListEnd\n\\section{Skills}")
    assert repair_generated_lists(balanced) == (balanced, [])
    fixed, repairs = repair_generated_lists(LIST_TEMPLATE)
    assert repairs == [{"action": "restored_missing_heading_list"}]
    assert repair_generated_lists(fixed) == (fixed, [])


def test_empty_literal_list_removed_without_changing_nonempty_list():
    source = "\\begin{document}\n\\begin{itemize}\n% omitted\n\\end{itemize}\n\\begin{itemize}\\item Kept fact.\\end{itemize}\n\\end{document}"
    fixed, repairs = repair_generated_lists(source)
    assert fixed.count(r"\begin{itemize}") == 1 and "Kept fact." in fixed
    assert repairs == [{"action": "removed_empty_bullet_list"}]
