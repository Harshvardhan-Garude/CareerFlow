"""Build an upload archive from an exact public-source allowlist, never a tree."""
from pathlib import Path
import hashlib
import json
import zipfile

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = Path(__file__).resolve().parent
ALLOWLIST = {
    "AgentCard.json": PACKAGE / "AgentCard.json",
    "Dockerfile": PACKAGE / "Dockerfile",
    "requirements.txt": PACKAGE / "requirements.txt",
    "src/__init__.py": PACKAGE / "src/__init__.py",
    "src/app.py": PACKAGE / "src/app.py",
    "careerflow/__init__.py": ROOT / "careerflow/__init__.py",
    "careerflow/retrieval.py": ROOT / "careerflow/retrieval.py",
}


def build(output=None):
    target = Path(output) if output else ROOT / ".local/nasiko/careerflow-research.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    manifest = []
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, path in sorted(ALLOWLIST.items()):
            if path.is_symlink() or not path.resolve().is_relative_to(ROOT.resolve()):
                raise ValueError("Allowlisted file escapes the repository")
            data = path.read_bytes()
            if len(data) > 100000:
                raise ValueError("Unexpectedly large source file")
            archive.writestr(name, data)
            manifest.append({"path": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    return {"files": manifest, "file_count": len(manifest), "archive_bytes": target.stat().st_size,
            "private_files_included": False, "model_code_included": False}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--output")
    print(json.dumps(build(parser.parse_args().output), indent=2))
