from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from app.config import IMAGES_DIR, Settings
from app.processor import (
    infer_referencia,
    normalize_text,
    parse_report_html,
    process_stock_rows,
    safe_code_slug,
    strip_accents,
)

logger = logging.getLogger("incopisos.http_scraper")


class PortalHttpScrapeError(RuntimeError):
    """Raised when direct HTTP login or report extraction fails."""


def _norm_key(text: str) -> str:
    return strip_accents(normalize_text(text)).lower()


def _option_candidates(target: str) -> list[str]:
    norm = _norm_key(target)
    if not norm:
        return []
    if norm in {"comercial", "cial", "com"}:
        return ["cial", "comercial", "com", "b", "c"]
    if norm == "extra":
        return ["extra", "a"]
    return [norm]


def _pick_select_value(options: list[tuple[str, str]], target: str) -> str | None:
    """
    Matches an option (value, label) against `target` (case/accent-insensitive),
    supporting aliases like COMERCIAL -> CIAL.
    """
    candidates = _option_candidates(target)
    if not candidates:
        return None

    # 1. Exact match on text or value
    for cand in candidates:
        for val, label in options:
            if _norm_key(label) == cand or _norm_key(val) == cand:
                return val

    # 2. Substring match on text or value
    for cand in candidates:
        for val, label in options:
            if cand in _norm_key(label) or cand in _norm_key(val):
                return val

    return None


def _extract_representante_from_html(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    text = normalize_text(soup.get_text(" "))
    for pattern in (
        r"REPRESENTANTE:\s*([^\n\r|]+?)(?:\s+Referencia:|\s+Tamanho:|\s+Marca:|\s+Data:|$)",
        r"Bem[- ]vindo(?:a)?[,:\s]+([A-Z0-9][A-Z0-9\s.&/-]{4,80})",
    ):
        m = re.search(pattern, text, flags=re.IGNORECASE)
        if m:
            rep = normalize_text(m.group(1))
            if rep and "comunicado" not in rep.lower():
                return rep
    return ""


def _find_cached_image_in_dir(images_dir: Path, slug: str) -> str | None:
    if not images_dir.exists():
        return None
    for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
        candidate = images_dir / f"{slug}{ext}"
        if candidate.exists() and candidate.stat().st_size > 200:
            return f"/images/{candidate.name}"
    return None


def _find_remote_image(remote_by_stem: dict[str, str], slug: str) -> str | None:
    fname = remote_by_stem.get(slug.upper())
    if fname:
        return f"/images/{fname}"
    return None


def _cache_product_images_http(
    client: httpx.Client,
    raw_items: list[dict[str, Any]],
    *,
    images_dir: Path,
    remote_existing_images: set[str] | None = None,
) -> tuple[int, int]:
    """
    Downloads ONLY ceramic tile preview images that are neither in local
    `images_dir` nor already present in `remote_existing_images` (e.g. gh-pages).
    Returns (newly_downloaded, total_with_image).
    """
    images_dir.mkdir(parents=True, exist_ok=True)
    remote_by_stem: dict[str, str] = {}
    for fname in remote_existing_images or set():
        stem = Path(fname).stem.upper()
        if stem and stem not in remote_by_stem:
            remote_by_stem[stem] = Path(fname).name

    slug_to_src: dict[str, str] = {}
    for item in raw_items:
        code = normalize_text(item.get("codigo"))
        src = normalize_text(item.get("image_src"))
        if code and src:
            slug = safe_code_slug(code)
            if slug not in slug_to_src:
                slug_to_src[slug] = src

    slug_to_url: dict[str, str] = {}
    downloaded = 0

    for slug, img_url in slug_to_src.items():
        local_cached = _find_cached_image_in_dir(images_dir, slug)
        if local_cached:
            slug_to_url[slug] = local_cached
            continue

        remote_cached = _find_remote_image(remote_by_stem, slug)
        if remote_cached:
            slug_to_url[slug] = remote_cached
            continue

        try:
            resp = client.get(img_url, timeout=15.0)
            if resp.status_code != 200:
                continue
            ctype = (resp.headers.get("content-type") or "").lower()
            body = resp.content
            if len(body) < 200 or (
                "image" not in ctype
                and not body[:4].startswith((b"\xff\xd8", b"\x89PNG", b"GIF8", b"RIFF"))
            ):
                continue

            ext = ".jpg"
            if "png" in ctype or body.startswith(b"\x89PNG"):
                ext = ".png"
            elif "webp" in ctype or body[:4] == b"RIFF":
                ext = ".webp"
            elif "gif" in ctype or body.startswith(b"GIF8"):
                ext = ".gif"

            out_path = images_dir / f"{slug}{ext}"
            out_path.write_bytes(body)
            slug_to_url[slug] = f"/images/{out_path.name}"
            downloaded += 1
        except Exception as exc:  # noqa: BLE001
            logger.debug("Falha ao baixar imagem de %s: %s", slug, exc)

    for item in raw_items:
        code = normalize_text(item.get("codigo"))
        if code:
            slug = safe_code_slug(code)
            item["image_url"] = (
                slug_to_url.get(slug)
                or _find_cached_image_in_dir(images_dir, slug)
                or _find_remote_image(remote_by_stem, slug)
                or ""
            )

    logger.info(
        "Imagens HTTP: %d SKUs vinculados (%d baixadas agora, %d reaproveitadas)",
        len(slug_to_url),
        downloaded,
        len(slug_to_url) - downloaded,
    )
    return downloaded, len(slug_to_url)


def scrape_incopisos_stock_http(
    settings: Settings,
    *,
    images_dir: Path | None = None,
    remote_existing_images: set[str] | None = None,
) -> dict[str, Any]:
    """
    Pure-HTTP (no browser/Playwright) scraper for Portal Grupo Incopisos.
    Runs in ~4-6 seconds with ~60 MB RAM — ideal for AWS Lambda (sa-east-1)
    and any lightweight server in Brazil.
    """
    if not settings.has_credentials:
        raise PortalHttpScrapeError(
            "Credenciais não configuradas. Defina PORTAL_USER e PORTAL_PASSWORD."
        )

    target_images_dir = images_dir or IMAGES_DIR
    started = time.monotonic()
    timeout_s = max(15.0, settings.playwright_timeout_ms / 1000.0)
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "pt-BR,pt;q=0.9",
    }

    with httpx.Client(follow_redirects=True, timeout=timeout_s, headers=headers) as client:
        # 1. Load login page and extract form action + hidden fields
        logger.info("Acessando portal via HTTP: %s", settings.portal_url)
        r_login_page = client.get(settings.portal_url)
        if r_login_page.status_code != 200:
            raise PortalHttpScrapeError(
                f"Portal indisponível (HTTP {r_login_page.status_code})."
            )

        soup_login = BeautifulSoup(r_login_page.text, "html.parser")
        login_form = soup_login.find("form")
        if not login_form:
            raise PortalHttpScrapeError("Formulário de login não encontrado no portal.")

        login_action = urljoin(str(r_login_page.url), login_form.get("action") or "../login.php")
        login_payload: dict[str, str] = {}
        for el in login_form.find_all(["input", "select"]):
            name = el.get("name")
            if name:
                login_payload[name] = el.get("value") or ""

        login_payload["form_user_id"] = settings.portal_user
        login_payload["form_password"] = settings.portal_password
        login_payload["sistema"] = settings.portal_sistema

        # 2. Submit login
        r_main = client.post(login_action, data=login_payload)
        if r_main.status_code != 200:
            raise PortalHttpScrapeError(
                f"Erro no POST de login (HTTP {r_main.status_code})."
            )

        main_url = str(r_main.url)
        qs = parse_qs(urlparse(main_url).query)
        ssid = (qs.get("ssid") or [""])[0]

        soup_main = BeautifulSoup(r_main.text, "html.parser")
        if not ssid:
            hidden_ssid = soup_main.find("input", {"name": "ssid"})
            if hidden_ssid and hidden_ssid.get("value"):
                ssid = str(hidden_ssid["value"]).strip()

        if not ssid:
            body_norm = _norm_key(soup_main.get_text(" "))
            if any(
                k in body_norm
                for k in ("login ou senha invalida", "senha invalida", "acesso negado", "form_user_id")
            ) or soup_main.find(id="form_user_id"):
                raise PortalHttpScrapeError(
                    "Login recusado pelo portal. Verifique PORTAL_USER, PORTAL_PASSWORD e PORTAL_SISTEMA."
                )
            raise PortalHttpScrapeError(
                f"Sessão (ssid) não encontrada após login (URL final: {main_url})."
            )

        logger.info("Login HTTP concluído em %.2fs", time.monotonic() - started)

        # Find target report option (default: rel_estoque.php / eco_index=4)
        nome_rel = "rel_estoque.php"
        mostra = settings.filter_relatorio or "Estoque"
        opcoes = "4"
        menu_select = soup_main.find("select", id="menu") or soup_main.find("select", {"name": "menu"})
        if menu_select:
            target_norm = _norm_key(settings.filter_relatorio)
            for opt in menu_select.find_all("option"):
                opt_val = (opt.get("value") or "").strip()
                opt_txt = normalize_text(opt.get_text(" "))
                if target_norm and (_norm_key(opt_txt) == target_norm or target_norm in _norm_key(opt_txt)):
                    if opt_val:
                        nome_rel = opt_val
                    mostra = opt_txt or mostra
                    opcoes = (opt.get("eco_index") or opcoes).strip()
                    break

        # 3. Load report filter configuration page (bypasses frontend comunicado overlay cleanly)
        format_url = urljoin(main_url, "../relatorios/format_rel.php")
        r_fmt = client.get(
            format_url,
            params={
                "nome_rel": nome_rel,
                "mostra": mostra,
                "opcoes": opcoes,
                "ssid": ssid,
            },
        )
        if r_fmt.status_code != 200:
            raise PortalHttpScrapeError(
                f"Falha ao abrir formulário de filtros (HTTP {r_fmt.status_code})."
            )

        soup_fmt = BeautifulSoup(r_fmt.text, "html.parser")
        filter_form = soup_fmt.find("form")
        if not filter_form:
            raise PortalHttpScrapeError("Formulário de filtros do relatório não encontrado.")

        report_action = urljoin(str(r_fmt.url), filter_form.get("action") or nome_rel)
        base_payload: dict[str, str] = {}
        select_options: dict[str, list[tuple[str, str]]] = {}

        for el in filter_form.find_all(["input", "select"]):
            name = el.get("name")
            if not name:
                continue
            if el.name == "select":
                opts = [
                    ((o.get("value") or "").strip(), normalize_text(o.get_text(" ")))
                    for o in el.find_all("option")
                ]
                select_options[name] = opts
                selected = next(
                    ((o.get("value") or "").strip() for o in el.find_all("option") if o.has_attr("selected")),
                    opts[0][0] if opts else "",
                )
                base_payload[name] = selected
            else:
                base_payload[name] = el.get("value") or ""

        base_payload["ssid"] = ssid

        # Identify filter select names dynamically
        ref_field = next((k for k in select_options if _norm_key(k) in {"ref", "referencia", "qualidade", "classe"} or "ref" in _norm_key(k)), None)
        tam_field = next((k for k in select_options if "tam" in _norm_key(k) or "formato" in _norm_key(k)), None)
        marca_field = next((k for k in select_options if "marca" in _norm_key(k) or "fab" in _norm_key(k)), None)
        prod_field = next((k for k in base_payload if "prod" in _norm_key(k) or "prd" in _norm_key(k)), None)

        if tam_field and settings.filter_tamanho:
            tam_val = _pick_select_value(select_options[tam_field], settings.filter_tamanho)
            if tam_val is not None:
                base_payload[tam_field] = tam_val
            elif _norm_key(settings.filter_tamanho) == "todos":
                base_payload[tam_field] = "Todos"

        if marca_field and settings.filter_marca:
            marca_val = _pick_select_value(select_options[marca_field], settings.filter_marca)
            if marca_val is None:
                raise PortalHttpScrapeError(
                    f"Marca '{settings.filter_marca}' não encontrada nas opções: {select_options[marca_field]}"
                )
            base_payload[marca_field] = marca_val

        if prod_field and settings.filter_produto:
            base_payload[prod_field] = settings.filter_produto

        # 4. Fetch report for each configured Referência (e.g. EXTRA, COMERCIAL)
        referencias = settings.filter_referencias
        all_raw_items: list[dict[str, Any]] = []
        representante = ""
        report_headers: list[str] = []
        ref_counts: dict[str, int] = {}

        for ref_value in referencias:
            ref_label = infer_referencia(ref_value, "")
            payload = dict(base_payload)
            if ref_field:
                chosen_ref = _pick_select_value(select_options[ref_field], ref_value)
                if chosen_ref is None:
                    if len(referencias) > 1:
                        logger.warning("Referência '%s' indisponível no portal; pulando.", ref_value)
                        ref_counts[ref_label or ref_value] = 0
                        continue
                    raise PortalHttpScrapeError(
                        f"Referência '{ref_value}' não encontrada em {select_options[ref_field]}"
                    )
                payload[ref_field] = chosen_ref

            r_rep = client.post(report_action, data=payload)
            if r_rep.status_code != 200:
                raise PortalHttpScrapeError(
                    f"Falha ao gerar relatório para {ref_value} (HTTP {r_rep.status_code})."
                )

            parsed = parse_report_html(r_rep.text, base_url=str(r_rep.url))
            if parsed["representante"] and not representante:
                representante = parsed["representante"]
            if parsed["headers"] and not report_headers:
                report_headers = parsed["headers"]

            pass_items = parsed["raw_items"]
            for item in pass_items:
                item["referencia"] = infer_referencia(ref_value, item.get("qualidade", ""))
            all_raw_items.extend(pass_items)
            ref_counts[ref_label or ref_value] = len(pass_items)
            logger.info("HTTP %s coletada: %d linhas brutas", ref_value, len(pass_items))

        if not all_raw_items:
            raise PortalHttpScrapeError(
                "Relatório HTTP gerado, mas nenhuma linha de estoque foi encontrada."
            )

        # Grab representante name from principal/welcome frame if not present in report HTML
        if not representante:
            representante = _extract_representante_from_html(r_main.text)
        if not representante:
            iframe = soup_main.find("iframe", {"name": "detalhe"})
            if iframe and iframe.get("src"):
                try:
                    r_branco = client.get(urljoin(main_url, iframe["src"]), timeout=10.0)
                    if r_branco.status_code == 200:
                        representante = _extract_representante_from_html(r_branco.text)
                except Exception:  # noqa: BLE001
                    pass
        if not representante:
            representante = "GADIA REPRESENTACOES COMERCIAIS LTDA"

        # 5. Cache only brand-new product images
        _cache_product_images_http(
            client,
            all_raw_items,
            images_dir=target_images_dir,
            remote_existing_images=remote_existing_images,
        )

    items, raw_count, merged_duplicates = process_stock_rows(all_raw_items)
    elapsed = round(time.monotonic() - started, 2)
    logger.info(
        "Coleta HTTP concluída em %.2fs: %d linhas brutas -> %d tratadas (%d somadas) | refs=%s",
        elapsed,
        raw_count,
        len(items),
        merged_duplicates,
        ref_counts,
    )
    return {
        "representante": representante,
        "headers": report_headers,
        "items": items,
        "raw_rows": raw_count,
        "grouped_rows": len(items),
        "merged_duplicates": merged_duplicates,
        "ref_counts": ref_counts,
        "elapsed_seconds": elapsed,
    }
