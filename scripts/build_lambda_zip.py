from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT_DIR / "dist-lambda"
OUT_ZIP = OUT_DIR / "gadia-incopisos-lambda.zip"

# Pure-Python minimal runtime dependencies (NO Playwright, NO FastAPI, NO Uvicorn!)
LAMBDA_DEPS = [
    "httpx>=0.28.1",
    "beautifulsoup4>=4.12.3",
    "openpyxl>=3.1.5",
    "python-dotenv>=1.0.1",
]

PROJECT_FILES = [
    "lambda_function.py",
    "app/__init__.py",
    "app/config.py",
    "app/processor.py",
    "app/http_scraper.py",
    "app/publisher.py",
    "app/static/index.html",
    "app/static/app.js",
    "app/static/styles.css",
    "app/static/gadia-logo.png",
    "scripts/build_static.py",
]


def _resolve_uv() -> str:
    uv_cmd = shutil.which("uv")
    if uv_cmd:
        return uv_cmd
    candidate = Path.home() / ".local" / "bin" / "uv.exe"
    if candidate.exists():
        return str(candidate)
    raise RuntimeError("Comando 'uv' não encontrado no PATH.")


def build_lambda_zip() -> Path:
    uv_cmd = _resolve_uv()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if OUT_ZIP.exists():
        OUT_ZIP.unlink()

    with tempfile.TemporaryDirectory(prefix="lambda-pkg-") as tmp_str:
        pkg_dir = Path(tmp_str) / "package"
        pkg_dir.mkdir(parents=True, exist_ok=True)

        # Install Linux x86_64 Python 3.12 wheels cleanly from Windows
        cmd = [
            uv_cmd,
            "pip",
            "install",
            "--python-platform",
            "x86_64-manylinux2014",
            "--python-version",
            "3.12",
            "--only-binary=:all:",
            "--target",
            str(pkg_dir),
            *LAMBDA_DEPS,
        ]
        print("Instalando dependências Linux (Python 3.12 x86_64)...")
        proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(
                f"Falha ao instalar dependências Lambda:\n{proc.stdout}\n{proc.stderr}"
            )

        # Copy project modules (guaranteed zero .env / zero .db / zero Playwright)
        for rel in PROJECT_FILES:
            src = ROOT_DIR / rel
            if not src.exists():
                raise FileNotFoundError(f"Arquivo obrigatório ausente: {src}")
            dst = pkg_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)

        # Ensure scripts/__init__.py exists so `from scripts.build_static import ...` works cleanly
        scripts_init = pkg_dir / "scripts" / "__init__.py"
        if not scripts_init.exists():
            scripts_init.write_text("", encoding="utf-8")

        # Create clean ZIP archive (excluding caches / dist-info tests / sensitive files)
        file_count = 0
        with zipfile.ZipFile(OUT_ZIP, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            for item in sorted(pkg_dir.rglob("*")):
                if not item.is_file():
                    continue
                rel = item.relative_to(pkg_dir).as_posix()
                if "__pycache__" in rel or rel.endswith(".pyc") or item.name == ".env" or item.suffix == ".db":
                    continue
                zf.write(item, rel)
                file_count += 1

    size_mb = OUT_ZIP.stat().st_size / (1024 * 1024)
    print(f"Pacote AWS Lambda gerado com sucesso: {OUT_ZIP} ({size_mb:.2f} MB, {file_count} arquivos)")
    return OUT_ZIP


if __name__ == "__main__":
    build_lambda_zip()
