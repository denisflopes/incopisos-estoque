from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# On AWS Lambda, /var/task is read-only; point data storage to /tmp
if os.getenv("AWS_LAMBDA_FUNCTION_NAME") and not os.getenv("APP_DATA_DIR"):
    os.environ["APP_DATA_DIR"] = "/tmp/incopisos-data"

from app.config import load_settings
from app.http_scraper import scrape_incopisos_stock_http
from app.publisher import get_branch_tree_state, publish_dir_to_gh_pages
from scripts.build_static import build_static_site

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("incopisos.lambda")


def lambda_handler(event: dict[str, Any] | None = None, context: Any = None) -> dict[str, Any]:
    """
    AWS Lambda (sa-east-1 / São Paulo) entry point.

    Flow (~6-8 seconds total, ~128-256 MB RAM, zero Playwright/Chromium):
    1. Reads current `gh-pages` Git tree via GitHub REST API to discover cached images.
    2. Scrapes Incopisos portal via direct HTTP (EXTRA + COMERCIAL) and downloads ONLY brand-new SKU images.
    3. Builds the credential-free static dashboard + JSON + Excel + CSV into /tmp.
    4. Publishes incrementally to `gh-pages` (preserving existing remote images without re-uploading).
    """
    started = time.monotonic()
    settings = load_settings()

    if not settings.has_credentials:
        raise RuntimeError(
            "Variáveis PORTAL_USER e PORTAL_PASSWORD não configuradas na Lambda."
        )
    if not settings.has_github_publish:
        raise RuntimeError(
            "Variáveis GH_REPO e GH_TOKEN não configuradas na Lambda."
        )

    # 1. Inspect existing gh-pages tree so we never re-download or overwrite cached images
    existing_state = get_branch_tree_state(
        repo_slug=settings.gh_repo,
        token=settings.gh_token,
        branch=settings.gh_branch,
    )
    _, existing_shas = existing_state
    remote_existing_images = {
        Path(p).name for p in existing_shas if p.startswith("images/")
    }
    logger.info(
        "Branch %s possui %d arquivos (%d imagens em cache remoto).",
        settings.gh_branch,
        len(existing_shas),
        len(remote_existing_images),
    )

    with tempfile.TemporaryDirectory(prefix="incopisos-lambda-") as tmp_root:
        tmp_path = Path(tmp_root)
        tmp_images = tmp_path / "images"
        tmp_dist = tmp_path / "dist"

        # 2. Scrape portal via pure HTTP (4-6 seconds)
        scraped = scrape_incopisos_stock_http(
            settings,
            images_dir=tmp_images,
            remote_existing_images=remote_existing_images,
        )

        # 3. Build credential-free static site bundle
        build_info = build_static_site(
            tmp_dist,
            scraped_data=scraped,
            images_dir=tmp_images,
        )

        # 4. Publish incrementally to GitHub Pages (preserving existing remote images/)
        now_label = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        pub_info = publish_dir_to_gh_pages(
            tmp_dist,
            repo_slug=settings.gh_repo,
            token=settings.gh_token,
            branch=settings.gh_branch,
            preserve_existing_prefixes=("images/",),
            existing_state=existing_state,
            commit_message=f"Atualização automática AWS Lambda ({now_label})",
        )

    elapsed = round(time.monotonic() - started, 2)
    run_meta = build_info["run"]
    result = {
        "status": "success",
        "elapsed_seconds": elapsed,
        "public_url": pub_info["public_url"],
        "commit_sha": pub_info["commit_sha"][:8],
        "rows": build_info["rows"],
        "unique_skus": build_info["unique_skus"],
        "total_metragem": run_meta["total_metragem"],
        "ready_metragem": run_meta["ready_metragem"],
        "forecast_metragem": run_meta["forecast_metragem"],
        "new_images_downloaded": build_info["copied_images"],
        "uploaded_files": pub_info["uploaded_files"],
        "reused_files": pub_info["reused_files"],
        "preserved_files": pub_info["preserved_files"],
    }
    logger.info("Lambda concluída com sucesso: %s", json.dumps(result, ensure_ascii=False))
    return {"statusCode": 200, "body": result}


if __name__ == "__main__":
    out = lambda_handler({}, None)
    print(json.dumps(out, indent=2, ensure_ascii=False))
