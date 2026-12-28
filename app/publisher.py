from __future__ import annotations

import base64
import hashlib
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger("incopisos.publisher")

GITHUB_API = "https://api.github.com"


class PublishError(RuntimeError):
    """Raised when publishing the static bundle to GitHub Pages fails."""


def _git_blob_sha(data: bytes) -> str:
    header = f"blob {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data).hexdigest()  # noqa: S324


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "gadia-incopisos-estoque/2.0",
    }


def get_branch_tree_state(
    *,
    repo_slug: str,
    token: str,
    branch: str = "gh-pages",
) -> tuple[str | None, dict[str, str]]:
    """
    Returns (existing_commit_sha, {rel_path: blob_sha}) for `branch` on GitHub.
    Used by stateless runners (like AWS Lambda) to discover which product images
    are already published on `gh-pages` without downloading them.
    """
    if "/" not in repo_slug:
        raise PublishError(f"GH_REPO inválido (esperado usuario/repositorio): {repo_slug}")
    if not token.strip():
        raise PublishError("GH_TOKEN não configurado.")

    owner, repo = repo_slug.strip().split("/", 1)
    base_url = f"{GITHUB_API}/repos/{owner}/{repo}"
    hdrs = _headers(token.strip())

    existing_commit_sha: str | None = None
    existing_shas: dict[str, str] = {}

    with httpx.Client(headers=hdrs, timeout=45.0) as client:
        ref_resp = client.get(f"{base_url}/git/ref/heads/{branch}")
        if ref_resp.status_code == 200:
            existing_commit_sha = ref_resp.json()["object"]["sha"]
            tree_resp = client.get(
                f"{base_url}/git/trees/{existing_commit_sha}",
                params={"recursive": "1"},
            )
            if tree_resp.status_code == 200:
                for node in tree_resp.json().get("tree", []):
                    if node.get("type") == "blob":
                        existing_shas[node["path"]] = node["sha"]
        elif ref_resp.status_code not in (404, 409):
            raise PublishError(
                f"Erro ao consultar branch '{branch}' no GitHub ({ref_resp.status_code}): "
                f"{ref_resp.text[:300]}"
            )

    return existing_commit_sha, existing_shas


def publish_dir_to_gh_pages(
    dist_dir: Path,
    *,
    repo_slug: str,
    token: str,
    branch: str = "gh-pages",
    preserve_existing_prefixes: tuple[str, ...] = (),
    existing_state: tuple[str | None, dict[str, str]] | None = None,
    commit_message: str | None = None,
) -> dict[str, Any]:
    """
    Publishes ONLY the credential-free `dist_dir` to `branch` on GitHub
    using the GitHub Git Data REST API (no local `git` binary required).

    - Performs incremental blob uploads: files whose git blob SHA already
      exists in the current `gh-pages` tree are reused without re-uploading.
    - When `preserve_existing_prefixes` is set (e.g. `("images/",)` on stateless
      AWS Lambda), existing remote blobs under those prefixes that aren't present
      in `dist_dir` are preserved directly in the new Git tree without downloading.
    """
    if not dist_dir.is_dir():
        raise PublishError(f"Pasta de saída não encontrada: {dist_dir}")
    if "/" not in repo_slug:
        raise PublishError(f"GH_REPO inválido (esperado usuario/repositorio): {repo_slug}")
    if not token.strip():
        raise PublishError("GH_TOKEN não configurado.")

    owner, repo = repo_slug.strip().split("/", 1)
    files: list[tuple[str, bytes, str]] = []
    local_paths: set[str] = set()
    for path in sorted(dist_dir.rglob("*")):
        if path.is_file():
            rel = path.relative_to(dist_dir).as_posix()
            # Extra defense-in-depth: never publish .env or .db files
            if path.name == ".env" or path.suffix.lower() == ".db":
                continue
            raw = path.read_bytes()
            files.append((rel, raw, _git_blob_sha(raw)))
            local_paths.add(rel)

    if not files:
        raise PublishError("Nenhum arquivo encontrado em dist/ para publicar.")

    base_url = f"{GITHUB_API}/repos/{owner}/{repo}"
    hdrs = _headers(token.strip())

    if existing_state is not None:
        existing_commit_sha, existing_shas = existing_state
    else:
        existing_commit_sha, existing_shas = get_branch_tree_state(
            repo_slug=repo_slug, token=token, branch=branch
        )

    with httpx.Client(headers=hdrs, timeout=45.0) as client:
        # 2. Upload only new or changed blobs
        tree_entries: list[dict[str, str]] = []
        uploaded_count = 0
        reused_count = 0

        for rel_path, content_bytes, local_sha in files:
            if existing_shas.get(rel_path) == local_sha:
                blob_sha = local_sha
                reused_count += 1
            else:
                b64 = base64.b64encode(content_bytes).decode("ascii")
                blob_resp = client.post(
                    f"{base_url}/git/blobs",
                    json={"content": b64, "encoding": "base64"},
                )
                if blob_resp.status_code != 201:
                    raise PublishError(
                        f"Falha ao enviar arquivo '{rel_path}' ({blob_resp.status_code}): "
                        f"{blob_resp.text[:300]}"
                    )
                blob_sha = blob_resp.json()["sha"]
                uploaded_count += 1

            tree_entries.append(
                {
                    "path": rel_path,
                    "mode": "100644",
                    "type": "blob",
                    "sha": blob_sha,
                }
            )

        # Preserve existing remote blobs under protected prefixes (e.g. cached images/)
        preserved_count = 0
        if preserve_existing_prefixes:
            for remote_path, remote_sha in sorted(existing_shas.items()):
                if remote_path in local_paths:
                    continue
                if any(remote_path.startswith(pfx) for pfx in preserve_existing_prefixes):
                    tree_entries.append(
                        {
                            "path": remote_path,
                            "mode": "100644",
                            "type": "blob",
                            "sha": remote_sha,
                        }
                    )
                    preserved_count += 1

        # 3. Create new root tree
        tree_create = client.post(
            f"{base_url}/git/trees",
            json={"tree": tree_entries},
        )
        if tree_create.status_code != 201:
            raise PublishError(
                f"Falha ao criar árvore Git ({tree_create.status_code}): {tree_create.text[:300]}"
            )
        new_tree_sha = tree_create.json()["sha"]

        # 4. Create commit
        now_label = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        commit_body: dict[str, Any] = {
            "message": commit_message or f"Atualização automática de estoque ({now_label})",
            "tree": new_tree_sha,
            "parents": [existing_commit_sha] if existing_commit_sha else [],
        }
        commit_resp = client.post(f"{base_url}/git/commits", json=commit_body)
        if commit_resp.status_code != 201:
            raise PublishError(
                f"Falha ao criar commit ({commit_resp.status_code}): {commit_resp.text[:300]}"
            )
        new_commit_sha = commit_resp.json()["sha"]

        # 5. Update or create refs/heads/gh-pages
        if existing_commit_sha:
            upd = client.patch(
                f"{base_url}/git/refs/heads/{branch}",
                json={"sha": new_commit_sha, "force": True},
            )
            if upd.status_code != 200:
                raise PublishError(
                    f"Falha ao atualizar branch '{branch}' ({upd.status_code}): {upd.text[:300]}"
                )
        else:
            crt = client.post(
                f"{base_url}/git/refs",
                json={"ref": f"refs/heads/{branch}", "sha": new_commit_sha},
            )
            if crt.status_code != 201:
                raise PublishError(
                    f"Falha ao criar branch '{branch}' ({crt.status_code}): {crt.text[:300]}"
                )

    public_url = f"https://{owner}.github.io/{repo}/"
    logger.info(
        "Publicado em %s (%d enviados, %d reaproveitados, %d preservados em cache)",
        public_url,
        uploaded_count,
        reused_count,
        preserved_count,
    )
    return {
        "public_url": public_url,
        "commit_sha": new_commit_sha,
        "uploaded_files": uploaded_count,
        "reused_files": reused_count,
        "preserved_files": preserved_count,
    }
