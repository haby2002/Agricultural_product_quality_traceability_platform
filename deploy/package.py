"""Build the standalone Compose distribution without including secret files."""
from pathlib import Path
import time
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
FILES = {
    "compose.server.yaml": "compose.yaml",
    "deploy/server.env.example": ".env.example",
    "deploy/server-start.sh": "deploy.sh",
    "deploy/SERVER-DEPLOY.md": "README.md",
    ".dockerignore": ".dockerignore",
    ".gitignore": ".gitignore",
    **{name: name for name in (
        "deploy/Dockerfile", "deploy/requirements-server.txt", "requirements.txt",
        "app.py", "lab.py", "query_support.py", "association.py", "retrieval.py", "extraction.py", "qa.py", "batch_extract.py", "build_case4_index.py", "glm.py", "openrouter_client.py", "spark.py", "verify_demo.py", "verify_case4.py", "verify_cases15.py", "verify_workflow.py",
        "static/lab.css", "static/lab.js", "static/association.js", "static/retrieval.js", "static/cases15.js", "templates/index.html",
        "data/01-snapshot.sql", "data/02-roles.sh", "data/03-case2.sh", "data/03-case2.sql", "data/version.txt", "data/case4-corpus.jsonl",
    )},
}


def main():
    directory = ROOT / "dist"
    directory.mkdir(exist_ok=True)
    archive = directory / "produce-trace-server.zip"
    with ZipFile(archive, "w", compression=ZIP_DEFLATED) as bundle:
        for source, destination in FILES.items():
            entry = ZipInfo(f"produce-trace-server/{destination}", time.localtime()[:6])
            entry.create_system = 3
            entry.external_attr = (0o100755 if destination == "deploy.sh" else 0o100644) << 16
            entry.compress_type = ZIP_DEFLATED
            data = (ROOT / source).read_bytes().replace(b"\r\n", b"\n")
            bundle.writestr(entry, data)
    print(archive)


if __name__ == "__main__":
    main()
