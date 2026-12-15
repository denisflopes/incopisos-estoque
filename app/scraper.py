from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from playwright.sync_api import Browser, Frame, Page, Playwright, sync_playwright

from app.config import DEBUG_DIR, IMAGES_DIR, Settings
from app.processor import (
    infer_referencia,
    normalize_text,
    parse_report_html,
    process_stock_rows,
    safe_code_slug,
    strip_accents,
)

logger = logging.getLogger("incopisos.scraper")


class PortalScrapeError(RuntimeError):
    """Raised when login, navigation, or table extraction fails."""


def _norm_key(text: str) -> str:
    return strip_accents(normalize_text(text)).lower()


def _launch_browser(p: Playwright, settings: Settings) -> Browser:
    channel = settings.playwright_channel.lower()
    candidates: list[str | None]
    if channel == "auto":
        candidates = ["chrome", "msedge", None]
    elif channel in {"chrome", "msedge"}:
        candidates = [channel, None]
    else:
        candidates = [None]

    last_err: Exception | None = None
    for cand in candidates:
        try:
            kwargs: dict[str, Any] = {"headless": settings.playwright_headless}
            if cand:
                kwargs["channel"] = cand
            logger.info("Iniciando navegador Playwright (channel=%s)", cand or "chromium")
            return p.chromium.launch(**kwargs)
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            logger.warning("Falha ao abrir channel=%s: %s", cand or "chromium", exc)

    raise PortalScrapeError(
        f"Não foi possível iniciar o navegador Playwright ({last_err}). "
        "Verifique se Chrome/Edge está instalado ou rode 'uv run playwright install chromium'."
    )


def _save_debug_snapshot(page: Page, prefix: str = "last_error") -> None:
    try:
        DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        png_path: Path = DEBUG_DIR / f"{prefix}.png"
        html_path: Path = DEBUG_DIR / f"{prefix}.html"
        page.screenshot(path=str(png_path), full_page=True)
        html_parts = [f"<!-- URL: {page.url} -->\n", page.content()]
        for idx, frame in enumerate(page.frames):
            if frame != page.main_frame:
                try:
                    html_parts.append(
                        f"\n<!-- FRAME {idx}: name={frame.name} url={frame.url} -->\n"
                        + frame.content()
                    )
                except Exception:  # noqa: BLE001
                    pass
        html_path.write_text("\n".join(html_parts), encoding="utf-8", errors="replace")
        logger.info("Diagnóstico salvo em %s e %s", png_path, html_path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Não foi possível salvar snapshot de debug: %s", exc)


def _wait_quiet(page: Page, ms: int = 1200) -> None:
    try:
        page.wait_for_load_state("networkidle", timeout=8000)
    except Exception:  # noqa: BLE001
        pass
    page.wait_for_timeout(ms)


def _option_candidates(target: str) -> list[str]:
    """
    Returns candidate option labels/values for a filter target.
    In Portal Grupo Incopisos, the Comercial option in Referencia is labeled 'CIAL'.
    """
    norm = _norm_key(target)
    if not norm:
        return []
    if norm in {"comercial", "cial", "com"}:
        return ["CIAL", "COMERCIAL", "COM"]
    if norm == "extra":
        return ["EXTRA"]
    return [target]


def _select_option_smart(frame: Frame, select_el: Any, target: str) -> bool:
    """
    Selects an option in a <select> matching by value or visible label
    (exact case/accent-insensitive first, then substring match, supporting aliases like COMERCIAL -> CIAL).
    """
    candidates = [_norm_key(c) for c in _option_candidates(target) if _norm_key(c)]
    if not candidates:
        return False

    options = select_el.evaluate(
        """(el) => Array.from(el.options).map((opt, idx) => ({
            index: idx,
            value: opt.value || '',
            text: (opt.textContent || '').trim(),
            selected: opt.selected
        }))"""
    )

    chosen = None
    # 1. Exact match on text or value across candidates
    for cand in candidates:
        for opt in options:
            if _norm_key(opt["text"]) == cand or _norm_key(opt["value"]) == cand:
                chosen = opt
                break
        if chosen is not None:
            break

    # 2. Substring match on text or value across candidates
    if chosen is None:
        for cand in candidates:
            for opt in options:
                if cand in _norm_key(opt["text"]) or cand in _norm_key(opt["value"]):
                    chosen = opt
                    break
            if chosen is not None:
                break

    if chosen is None:
        return False

    if chosen["selected"]:
        return True

    select_el.select_option(index=chosen["index"])
    return True


def _find_select_by_hints(
    pages: list[Page],
    *,
    label_hints: list[str],
    name_hints: list[str],
    option_hint: str,
) -> tuple[Frame, Any] | None:
    """
    Finds a <select> across all pages and frames using 3 tiers:
    1. name/id attribute matching name_hints
    2. preceding/parent label text matching label_hints
    3. an option matching option_hint (or one of its aliases, e.g. COMERCIAL -> CIAL)
    """
    norm_labels = [_norm_key(h) for h in label_hints]
    norm_names = [_norm_key(h) for h in name_hints]
    opt_candidates = [_norm_key(c) for c in _option_candidates(option_hint) if _norm_key(c)]

    candidates: list[tuple[int, Frame, Any]] = []

    for page in pages:
        for frame in page.frames:
            try:
                selects = frame.locator("select")
                count = selects.count()
            except Exception:  # noqa: BLE001
                continue

            for idx in range(count):
                sel = selects.nth(idx)
                try:
                    info = sel.evaluate(
                        """(el) => {
                            const parentText = el.parentElement ? (el.parentElement.textContent || '') : '';
                            const prevText = el.previousElementSibling ? (el.previousElementSibling.textContent || '') : '';
                            const td = el.closest('td');
                            const prevTd = td && td.previousElementSibling ? (td.previousElementSibling.textContent || '') : '';
                            return {
                                name: el.name || '',
                                id: el.id || '',
                                context: (prevTd + ' ' + prevText + ' ' + parentText).slice(0, 300),
                                options: Array.from(el.options).map(o => ({
                                    value: o.value || '',
                                    text: (o.textContent || '').trim()
                                }))
                            };
                        }"""
                    )
                except Exception:  # noqa: BLE001
                    continue

                score = 0
                name_id = _norm_key(f"{info['name']} {info['id']}")
                context = _norm_key(info["context"])
                has_opt = any(
                    any(
                        cand == _norm_key(o["text"])
                        or cand == _norm_key(o["value"])
                        or (cand and cand in _norm_key(o["text"]))
                        for cand in opt_candidates
                    )
                    for o in info["options"]
                )

                if any(nh in name_id for nh in norm_names):
                    score += 50
                if any(lh in context for lh in norm_labels):
                    score += 40
                if has_opt:
                    score += 30

                # Must match at least label/name OR option
                if score >= 30 and (has_opt or not opt_candidates):
                    candidates.append((score, frame, sel))

    if not candidates:
        return None

    candidates.sort(key=lambda item: item[0], reverse=True)
    _, best_frame, best_sel = candidates[0]
    return best_frame, best_sel


def _click_generate_button(pages: list[Page]) -> bool:
    selectors = [
        'input[type="submit"][value*="Gerar" i]',
        'input[type="button"][value*="Gerar" i]',
        'button:has-text("Gerar Relatório")',
        'button:has-text("Gerar Relatorio")',
        'button:has-text("Gerar")',
        'input[value*="Relat" i]',
    ]
    for page in pages:
        for frame in page.frames:
            for sel in selectors:
                try:
                    loc = frame.locator(sel)
                    if loc.count() > 0 and loc.first.is_visible():
                        loc.first.click()
                        return True
                except Exception:  # noqa: BLE001
                    continue
    return False


def _extract_best_report_from_pages(pages: list[Page]) -> dict[str, Any]:
    best: dict[str, Any] = {"representante": "", "headers": [], "raw_items": []}
    fallback_rep = ""
    for page in pages:
        for frame in page.frames:
            try:
                html = frame.content()
                frame_url = frame.url or page.url
            except Exception:  # noqa: BLE001
                continue
            parsed = parse_report_html(html, base_url=frame_url)
            if parsed["representante"] and not fallback_rep:
                fallback_rep = parsed["representante"]
            if len(parsed["raw_items"]) > len(best["raw_items"]):
                best = parsed
    if not best["representante"] and fallback_rep:
        best["representante"] = fallback_rep
    return best


def _find_cached_image(slug: str) -> str | None:
    if not IMAGES_DIR.exists():
        return None
    for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
        candidate = IMAGES_DIR / f"{slug}{ext}"
        if candidate.exists() and candidate.stat().st_size > 200:
            return f"/images/{candidate.name}"
    return None


def _cache_product_images(context: Any, raw_items: list[dict[str, Any]]) -> int:
    """
    Downloads and caches unique ceramic tile images inside data/images/
    using the authenticated Playwright context (so ssid/cookies work).
    Returns number of newly downloaded images.
    """
    IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    slug_to_src: dict[str, str] = {}
    for item in raw_items:
        code = normalize_text(item.get("codigo"))
        src = normalize_text(item.get("image_src"))
        if code and src:
            slug = safe_code_slug(code)
            if slug not in slug_to_src:
                slug_to_src[slug] = src

    slug_to_local: dict[str, str] = {}
    downloaded = 0

    for slug, img_url in slug_to_src.items():
        cached = _find_cached_image(slug)
        if cached:
            slug_to_local[slug] = cached
            continue
        try:
            resp = context.request.get(img_url, timeout=12000)
            if not resp.ok:
                continue
            ctype = (resp.headers.get("content-type") or "").lower()
            body = resp.body()
            if len(body) < 200 or ("image" not in ctype and not body[:4].startswith((b"\xff\xd8", b"\x89PNG", b"GIF8", b"RIFF"))):
                continue
            ext = ".jpg"
            if "png" in ctype or body.startswith(b"\x89PNG"):
                ext = ".png"
            elif "webp" in ctype or body[:4] == b"RIFF":
                ext = ".webp"
            elif "gif" in ctype or body.startswith(b"GIF8"):
                ext = ".gif"
            out_path = IMAGES_DIR / f"{slug}{ext}"
            out_path.write_bytes(body)
            slug_to_local[slug] = f"/images/{out_path.name}"
            downloaded += 1
        except Exception as exc:  # noqa: BLE001
            logger.debug("Falha ao baixar imagem de %s: %s", slug, exc)

    # Attach local cached /images/... path to every raw item
    for item in raw_items:
        code = normalize_text(item.get("codigo"))
        if code:
            slug = safe_code_slug(code)
            local_url = slug_to_local.get(slug) or _find_cached_image(slug) or ""
            item["image_url"] = local_url

    logger.info(
        "Cache de imagens: %d SKUs com imagem (%d baixadas agora, %d já em cache)",
        len(slug_to_local),
        downloaded,
        len(slug_to_local) - downloaded,
    )
    return downloaded


def _report_signature(parsed: dict[str, Any]) -> tuple[Any, ...]:
    items = parsed.get("raw_items") or []
    if not items:
        return (0, "", "", "")
    first = items[0]
    last = items[-1]
    return (
        len(items),
        first.get("codigo", ""),
        first.get("qualidade", ""),
        last.get("codigo", ""),
        str(first.get("metragem", "")),
        str(last.get("metragem", "")),
    )


def _handle_pending_comunicados(context: Any, page: Page) -> int:
    """
    Handles Portal Grupo Incopisos '#bloqueio-comunicado' overlay when unread
    announcements lock the top reports dropdown. Opens each unread announcement
    (marked with 0.jpg) via MostraMensagem, saves a local record in
    data/debug/comunicados_lidos.log, closes popups, and reloads the main frame
    so the reports dropdown becomes enabled.
    """
    total_opened = 0

    for attempt in range(2):
        bloqueio_visible = False
        menu_disabled = False
        for fr in page.frames:
            try:
                bl = fr.locator("#bloqueio-comunicado")
                if bl.count() > 0 and bl.first.is_visible():
                    bloqueio_visible = True
            except Exception:  # noqa: BLE001
                pass
            try:
                mn = fr.locator("select#menu")
                if mn.count() > 0 and mn.first.is_disabled():
                    menu_disabled = True
            except Exception:  # noqa: BLE001
                pass

        if not bloqueio_visible and not menu_disabled:
            return total_opened

        logger.info(
            "Comunicados pendentes detectados (tentativa %d); abrindo para liberar menu...",
            attempt + 1,
        )

        # Click 'Ler comunicado' button or topbar #comunicados link
        clicked_open = False
        for fr in page.frames:
            for sel in ("#bloqueio-comunicado button", "#comunicados"):
                try:
                    loc = fr.locator(sel)
                    if loc.count() > 0 and loc.first.is_visible():
                        loc.first.click()
                        clicked_open = True
                        break
                except Exception:  # noqa: BLE001
                    continue
            if clicked_open:
                break

        if not clicked_open:
            break

        _wait_quiet(page, 2200)

        # Locate the ListComunicados frame
        com_frame = None
        for fr in page.frames:
            if "comunicad" in (fr.url or "").lower():
                com_frame = fr
                break
        if com_frame is None:
            for fr in page.frames:
                try:
                    if fr.locator('a[onclick*="MostraMensagem"]').count() > 0:
                        com_frame = fr
                        break
                except Exception:  # noqa: BLE001
                    continue

        if com_frame is None:
            logger.warning("Frame ListComunicados não encontrado após clicar em Ler comunicado.")
            break

        # Find unread rows (lido icon ends with 0.jpg)
        rows = com_frame.locator("table.list tbody tr")
        row_count = rows.count()
        opened_this_pass = 0

        for idx in range(row_count):
            if opened_this_pass >= 10:
                break
            row = rows.nth(idx)
            try:
                is_unread = row.locator('img[src$="/0.jpg"], img[src*="0.jpg"]').count() > 0
                if not is_unread:
                    continue
                link = row.locator('a[onclick*="MostraMensagem"]').first
                if link.count() == 0:
                    continue

                row_summary = normalize_text(row.inner_text())
                pages_before = list(context.pages)
                logger.info("Abrindo comunicado não lido: %s", row_summary[:120])
                link.click()
                _wait_quiet(page, 2000)

                # Capture popup content for local audit log and close popup
                for pg in list(context.pages):
                    if pg not in pages_before and pg != page:
                        try:
                            _wait_quiet(pg, 1000)
                            popup_text = normalize_text(pg.locator("body").inner_text() or "")
                            DEBUG_DIR.mkdir(parents=True, exist_ok=True)
                            with (DEBUG_DIR / "comunicados_lidos.log").open("a", encoding="utf-8") as f:
                                f.write(f"=== {time.strftime('%Y-%m-%d %H:%M:%S')} | {row_summary} ===\n")
                                f.write(popup_text[:1500] + "\n\n")
                        except Exception:  # noqa: BLE001
                            pass
                        try:
                            pg.close()
                        except Exception:  # noqa: BLE001
                            pass

                opened_this_pass += 1
                total_opened += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("Falha ao abrir comunicado na linha %d: %s", idx, exc)

        if opened_this_pass == 0:
            break

        # Reload principal.php so the server returns the unlocked menu
        logger.info("%d comunicado(s) aberto(s); recarregando menu principal...", opened_this_pass)
        try:
            page.reload(wait_until="domcontentloaded")
            _wait_quiet(page, 2000)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Erro ao recarregar página após comunicados: %s", exc)

    return total_opened


def _select_estoque_report(context: Any, page: Page, settings: Settings) -> None:
    logger.info("Selecionando relatório: %s", settings.filter_relatorio)
    relatorio_match = _find_select_by_hints(
        context.pages,
        label_hints=["selecione um relatorio", "relatorio"],
        name_hints=["relat", "report", "menu"],
        option_hint=settings.filter_relatorio,
    )
    if not relatorio_match:
        _save_debug_snapshot(page, "last_error")
        raise PortalScrapeError(
            "Dropdown 'Selecione um Relatório' não encontrado após o login. "
            "Veja o print em data/debug/last_error.png."
        )

    rel_frame, rel_select = relatorio_match
    if not _select_option_smart(rel_frame, rel_select, settings.filter_relatorio):
        _save_debug_snapshot(page, "last_error")
        raise PortalScrapeError(
            f"Opção '{settings.filter_relatorio}' não encontrada no menu de relatórios."
        )
    _wait_quiet(page, 1800)


def scrape_incopisos_stock(settings: Settings) -> dict[str, Any]:
    """
    Logs into Portal Grupo Incopisos, selects the Estoque report, applies filters
    for each configured Referencia (default: EXTRA and COMERCIAL, Tamanho=Todos,
    Marca=INCOPISOS), clicks Gerar Relatório, and returns combined processed stock data.
    """
    if not settings.has_credentials:
        raise PortalScrapeError(
            "Credenciais não configuradas. Preencha PORTAL_USER e PORTAL_PASSWORD no arquivo .env."
        )

    dialogs: list[str] = []
    started = time.monotonic()

    with sync_playwright() as p:
        browser = _launch_browser(p, settings)
        context = browser.new_context(
            viewport={"width": 1440, "height": 900},
            locale="pt-BR",
        )
        page = context.new_page()
        page.set_default_timeout(settings.playwright_timeout_ms)

        def _on_dialog(dialog: Any) -> None:
            dialogs.append(dialog.message)
            logger.warning("Dialog do portal: %s", dialog.message)
            try:
                dialog.accept()
            except Exception:  # noqa: BLE001
                pass

        page.on("dialog", _on_dialog)

        try:
            # 1. Login
            logger.info("Acessando portal: %s", settings.portal_url)
            page.goto(settings.portal_url, wait_until="domcontentloaded")
            page.wait_for_selector("#form_user_id", state="visible")

            page.fill("#form_user_id", settings.portal_user)
            page.fill("#form_password", settings.portal_password)

            if page.locator("#sistema").count() > 0:
                try:
                    page.select_option("#sistema", value=settings.portal_sistema)
                except Exception:  # noqa: BLE001
                    logger.warning("Não foi possível selecionar sistema=%s", settings.portal_sistema)

            submit_btn = page.locator(
                'input[type="submit"][value="Acessar"], form.formLogin input.btn, button[type="submit"]'
            ).first
            submit_btn.click()
            _wait_quiet(page, 1800)

            # Verify login succeeded
            if dialogs:
                joined_dialogs = " | ".join(dialogs)
                if any(
                    k in _norm_key(joined_dialogs)
                    for k in ("inval", "erro", "senha", "usuario", "bloque")
                ):
                    _save_debug_snapshot(page, "last_error")
                    raise PortalScrapeError(f"Login recusado pelo portal: {joined_dialogs}")

            if page.locator("#form_user_id").count() > 0 and page.locator("#form_user_id").first.is_visible():
                _save_debug_snapshot(page, "last_error")
                raise PortalScrapeError(
                    "Login não concluído (o portal continuou na tela de login). "
                    "Verifique usuário, senha e tipo de acesso em 'Configurar Login'."
                )

            body_text_norm = _norm_key(page.locator("body").inner_text() or "")
            if any(
                phrase in body_text_norm
                for phrase in (
                    "login ou senha invalida",
                    "usuario ou senha invalida",
                    "senha invalida",
                    "acesso negado",
                )
            ):
                _save_debug_snapshot(page, "last_error")
                raise PortalScrapeError(
                    "Portal retornou 'Login ou senha inválida'. Clique em 'Configurar Login' "
                    "e confira seu usuário, senha e o tipo de acesso (Representante/Cliente/Transportadora)."
                )

            # 1b. Automatically clear pending unread announcements if portal locks the menu
            _handle_pending_comunicados(context, page)

            # 2. Select "Estoque" in "Selecione um Relatório"
            _select_estoque_report(context, page, settings)

            # 3. Collect report for each configured Referencia (e.g., EXTRA, COMERCIAL)
            referencias = settings.filter_referencias
            all_raw_items: list[dict[str, Any]] = []
            representante = ""
            headers: list[str] = []
            ref_counts: dict[str, int] = {}
            prev_signature: tuple[Any, ...] | None = None

            for pass_idx, ref_value in enumerate(referencias):
                ref_label = infer_referencia(ref_value, "")
                if pass_idx > 0:
                    # Close any popup windows created by the previous pass
                    for extra_pg in list(context.pages):
                        if extra_pg != page:
                            try:
                                extra_pg.close()
                            except Exception:  # noqa: BLE001
                                pass

                    # If filter form was replaced on the same page, return to it
                    has_ref_select = _find_select_by_hints(
                        context.pages,
                        label_hints=["referencia", "ref."],
                        name_hints=["referencia", "ref", "classe", "qualidade"],
                        option_hint=ref_value,
                    )
                    if not has_ref_select:
                        try:
                            page.go_back(wait_until="domcontentloaded")
                            _wait_quiet(page, 1400)
                        except Exception:  # noqa: BLE001
                            pass
                        has_ref_select = _find_select_by_hints(
                            context.pages,
                            label_hints=["referencia", "ref."],
                            name_hints=["referencia", "ref", "classe", "qualidade"],
                            option_hint=ref_value,
                        )
                        if not has_ref_select:
                            _select_estoque_report(context, page, settings)

                filter_specs = [
                    (
                        "Referencia",
                        ["referencia", "ref."],
                        ["referencia", "ref", "classe", "qualidade"],
                        ref_value,
                    ),
                    (
                        "Tamanho",
                        ["tamanho", "formato"],
                        ["tamanho", "tam", "formato"],
                        settings.filter_tamanho,
                    ),
                    (
                        "Marca",
                        ["marca", "linha"],
                        ["marca", "fab", "brand"],
                        settings.filter_marca,
                    ),
                ]

                ref_applied = True
                for label, label_hints, name_hints, desired_val in filter_specs:
                    if not desired_val:
                        continue
                    found = _find_select_by_hints(
                        context.pages,
                        label_hints=label_hints,
                        name_hints=name_hints,
                        option_hint=desired_val,
                    )
                    if not found:
                        logger.warning("Filtro '%s' não encontrado para valor '%s'", label, desired_val)
                        if label == "Referencia":
                            ref_applied = False
                        continue
                    f_frame, f_sel = found
                    ok = _select_option_smart(f_frame, f_sel, desired_val)
                    if not ok:
                        if label == "Referencia" and len(referencias) > 1:
                            logger.warning(
                                "Opção '%s' não disponível no filtro Referencia; pulando esta referência.",
                                desired_val,
                            )
                            ref_applied = False
                            break
                        _save_debug_snapshot(page, "last_error")
                        raise PortalScrapeError(
                            f"Não foi possível selecionar '{desired_val}' no filtro '{label}'."
                        )
                    logger.info("Filtro %s = %s aplicado", label, desired_val)
                    _wait_quiet(page, 900)

                if not ref_applied:
                    ref_counts[ref_label or ref_value] = 0
                    continue

                # Optional Produto text filter
                if settings.filter_produto:
                    for pg in context.pages:
                        for fr in pg.frames:
                            prod_input = fr.locator(
                                'input[name*="prod" i], input[id*="prod" i]'
                            )
                            if prod_input.count() > 0 and prod_input.first.is_visible():
                                prod_input.first.fill(settings.filter_produto)
                                break

                pages_before = len(context.pages)
                logger.info("Clicando em 'Gerar Relatório' (Referência=%s)...", ref_value)
                if not _click_generate_button(context.pages):
                    _save_debug_snapshot(page, "last_error")
                    raise PortalScrapeError(
                        "Botão 'Gerar Relatório' não encontrado. Veja data/debug/last_error.png."
                    )

                # Wait for report table to render / update (same-page iframe or popup)
                _wait_quiet(page, 2500)
                parsed = _extract_best_report_from_pages(context.pages)
                cur_sig = _report_signature(parsed)

                if (
                    (not parsed["raw_items"] and pass_idx == 0)
                    or (
                        pass_idx > 0
                        and prev_signature is not None
                        and cur_sig == prev_signature
                        and len(context.pages) == pages_before
                    )
                ):
                    _wait_quiet(page, 4000)
                    parsed = _extract_best_report_from_pages(context.pages)
                    cur_sig = _report_signature(parsed)

                # Avoid duplicating previous pass data if portal frame failed to refresh
                if (
                    pass_idx > 0
                    and prev_signature is not None
                    and cur_sig == prev_signature
                    and len(context.pages) == pages_before
                    and parsed["raw_items"]
                ):
                    logger.warning(
                        "Tabela para Referência=%s permaneceu idêntica à anterior; ignorando duplicata.",
                        ref_value,
                    )
                    ref_counts[ref_label or ref_value] = 0
                    continue

                prev_signature = cur_sig
                if parsed["representante"] and not representante:
                    representante = parsed["representante"]
                if parsed["headers"] and not headers:
                    headers = parsed["headers"]

                pass_items = parsed["raw_items"]
                for item in pass_items:
                    item["referencia"] = infer_referencia(
                        ref_value, item.get("qualidade", "")
                    )
                all_raw_items.extend(pass_items)
                ref_counts[ref_label or ref_value] = len(pass_items)
                logger.info(
                    "Referência %s coletada: %d linhas brutas",
                    ref_value,
                    len(pass_items),
                )

            if not all_raw_items:
                _save_debug_snapshot(page, "last_error")
                raise PortalScrapeError(
                    "Relatório gerado, mas nenhuma linha de estoque foi encontrada na tabela. "
                    "Verifique os filtros ou inspecione data/debug/last_error.png."
                )

            # Cache unique ceramic tile preview images while authenticated session is active
            _cache_product_images(context, all_raw_items)

            # Save headers diagnostic (no sensitive info)
            try:
                DEBUG_DIR.mkdir(parents=True, exist_ok=True)
                (DEBUG_DIR / "last_run_meta.json").write_text(
                    json.dumps(
                        {
                            "representante": representante,
                            "headers": headers,
                            "raw_rows": len(all_raw_items),
                            "references": ref_counts,
                            "elapsed_sec": round(time.monotonic() - started, 2),
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    encoding="utf-8",
                )
            except Exception:  # noqa: BLE001
                pass

            processed, raw_count, merged_duplicates = process_stock_rows(all_raw_items)
            logger.info(
                "Coleta concluída em %.1fs: %d linhas brutas -> %d linhas tratadas (%d somadas) | refs=%s",
                time.monotonic() - started,
                raw_count,
                len(processed),
                merged_duplicates,
                ref_counts,
            )

            return {
                "representante": representante,
                "headers": headers,
                "items": processed,
                "raw_rows": raw_count,
                "merged_duplicates": merged_duplicates,
            }
        except PortalScrapeError:
            raise
        except Exception as exc:  # noqa: BLE001
            _save_debug_snapshot(page, "last_error")
            raise PortalScrapeError(f"Erro inesperado ao raspar portal: {exc}") from exc
        finally:
            context.close()
            browser.close()
