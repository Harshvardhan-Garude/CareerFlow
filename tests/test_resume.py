from pathlib import Path
import pytest

from careerflow.resume import ResumeManager, escape_tex, validate_source


MASTER = r"""\documentclass{article}
\newcommand{\resumeItem}[1]{\item #1}
\begin{document}
\begin{center}PRIVATE NAME contact@example.test\end{center}
\section{Experience}
\resumeSubheading{Example}{2024--2026}{Engineer}{Remote}
\begin{itemize}
\resumeItem{Built Python APIs with 30\% fewer errors.}
% \resumeItem{Commented old claim must never enter evidence.}
\resumeItem{Wrote SQL tests.}
\end{itemize}
\section{Education}
\resumeSubheading{College}{2020--2024}{BS Computer Science}{Town}
\end{document}
"""


def manager(tmp_path):
    source = tmp_path / 'master.tex'
    source.write_text(MASTER, encoding='utf-8')
    result = ResumeManager(source, tmp_path / 'outputs', compiler='not-installed-tectonic')
    return result, source


def test_ingest_active_claims_stable_ids_and_private_header_excluded(tmp_path):
    m, source = manager(tmp_path)
    a, b = m.ingest_private(), m.ingest_private()
    assert a == b
    assert len(a['evidence']) == 3
    assert all('PRIVATE NAME' not in e['claim'] and 'Commented' not in e['claim'] for e in a['evidence'])
    assert a['evidence'][0]['claim'] == 'Built Python APIs with 30% fewer errors.'
    assert a['employment'][0]['title'] == 'Engineer'
    assert source.read_text(encoding='utf-8') == MASTER


def test_private_template_preserved_omits_irrelevant_claims_and_escapes(tmp_path):
    m, source = manager(tmp_path)
    profile = m.ingest_private(); claim = profile['evidence'][0]
    result = m.render(profile, {}, {'resume_claims': [{'evidence_id': claim['id'], 'text': claim['claim']}]}, tmp_path / 'outputs' / 'one')
    text = Path(result['tex_path']).read_text(encoding='utf-8')
    assert text.split(r'\begin{document}')[0] == MASTER.split(r'\begin{document}')[0]
    assert 'PRIVATE NAME contact@example.test' in text
    assert r'30\%' in text and 'Wrote SQL tests.' not in text
    assert source.read_text(encoding='utf-8') == MASTER
    assert result['template_preserved'] is True and result['pdf_status'] == 'FAILED'


def test_synthetic_uses_no_private_body(tmp_path):
    m, _ = manager(tmp_path)
    p = {'mode': 'FIXTURE', 'name': 'Alex Demo', 'skills': ['Python'], 'evidence': [{'id': 'e', 'claim': 'Built APIs.', 'verified': True}]}
    r = m.render(p, {}, {'resume_claims': [{'evidence_id': 'e', 'text': 'Built APIs.'}]}, tmp_path / 'outputs' / 'two')
    text = Path(r['tex_path']).read_text(encoding='utf-8')
    assert 'Alex Demo' in text and 'PRIVATE NAME' not in text and 'contact@example.test' not in text


@pytest.mark.parametrize('command', [r'\write18{curl bad}', r'\input{private.env}', r'\openin1=secret', r'\csname input\endcsname', r'\directlua{os.execute("bad")}', r'\includegraphics{/secret}', '^^5cinput{secret}'])
def test_unsafe_tex_rejected(command):
    with pytest.raises(ValueError):
        validate_source(command)


def test_grounding_changed_master_and_output_path(tmp_path):
    m, source = manager(tmp_path); p = m.ingest_private()
    with pytest.raises(ValueError):
        m.render(p, {}, {'resume_claims': [{'evidence_id': p['evidence'][0]['id'], 'text': 'Invented metric'}]}, tmp_path / 'outputs' / 'x')
    with pytest.raises(ValueError):
        m.render(p, {}, {}, tmp_path / 'outside')
    source.write_text(MASTER + '%changed', encoding='utf-8')
    with pytest.raises(ValueError):
        m.render(p, {}, {}, tmp_path / 'outputs' / 'x')
    assert escape_tex('a_b & 20%') == r'a\_b \& 20\%'
