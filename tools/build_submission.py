"""Build an allowlisted source ZIP excluding credentials, runtime data and venvs."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parent.parent
DIRECTORIES = {"festivalfit", "tests", "web", "docs", "data", "tools"}
SUFFIXES = {".py", ".md", ".json", ".html", ".css", ".js", ".txt"}


def source_files(root):
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        relative = path.relative_to(root)
        if any(part in {".git", ".venv", "__pycache__", "outputs", "work", ".pytest_cache"} for part in relative.parts):
            continue
        if path.name == ".env.example" and len(relative.parts) == 1:
            yield path
        elif path.name.startswith(".env") or ".sqlite3" in path.name:
            continue
        elif len(relative.parts) == 1 and (path.suffix in {".py", ".md"} or
                path.name in {"requirements.txt", "requirements-lock.txt", ".gitignore"}):
            yield path
        elif relative.parts[0] in DIRECTORIES and path.suffix in SUFFIXES:
            yield path


def build(root, output, group):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", group):
        raise ValueError("Invalid group name")
    root, output = Path(root).resolve(), Path(output).resolve()
    files = list(source_files(root))
    manifest = []
    for path in files:
        content = path.read_bytes()
        text = content.decode("utf-8-sig")
        # Known credential forms, not a universal secret detector.
        if re.search(r"AIza[0-9A-Za-z_-]{25,}|eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}", text):
            raise ValueError("Possible credential in: " + str(path.relative_to(root)))
        if path.name == ".env.example":
            for line in text.splitlines():
                key, separator, value = line.partition("=")
                if separator and key.strip() in {"GOOGLE_API_KEY", "ONEMAP_TOKEN", "ONEMAP_EMAIL", "ONEMAP_PASSWORD"} and value.strip():
                    raise ValueError("Credential template values must be blank")
        manifest.append({"path": path.relative_to(root).as_posix(), "sha256": hashlib.sha256(content).hexdigest()})
    def git(*args):
        result = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
        return result.stdout.strip() if result.returncode == 0 else "unavailable"
    metadata = {"group": group, "created_at": datetime.now(timezone.utc).isoformat(),
                "base_commit": git("rev-parse", "HEAD"), "working_tree_modified": bool(git("status", "--porcelain")),
                "files": manifest, "note": "Current source; credentials and runtime data excluded by allowlist."}
    output.mkdir(parents=True, exist_ok=True)
    target = output / ("FestivalFit_" + group + "_code.zip")
    prefix = "FestivalFit_" + group
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            archive.write(path, prefix + "/" + path.relative_to(root).as_posix())
        archive.writestr(prefix + "/SUBMISSION_MANIFEST.json", json.dumps(metadata, ensure_ascii=False, indent=2))
    with zipfile.ZipFile(target) as archive:
        if archive.testzip() is not None:
            raise ValueError("ZIP integrity check failed")
    return target, len(files)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", default="group24")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "outputs" / "submission")
    args = parser.parse_args()
    path, count = build(ROOT, args.output_dir, args.group)
    print(f"Created {path.name}; {count} source files; integrity check passed.")


if __name__ == "__main__":
    main()
