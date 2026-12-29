from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup

DATE_BR_RE = re.compile(r"^(\d{2})/(\d{2})/(\d{2,4})$")
DATE_ISO_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
EAN_RE = re.compile(r"^\d{8,14}$")

FORECAST_NOTICE_PREFIX = "PREVISÃO DE PRODUÇÃO"
FORECAST_DISCLAIMER = "Produto sujeito a alterações diárias sem aviso prévio."


def fix_mojibake(text: str) -> str:
    """Fixes common UTF-8-as-Latin1 mojibake (e.g. 'CÃ³digo' -> 'Código')."""
    if "Ã" in text or "Â" in text:
        try:
            fixed = text.encode("latin-1").decode("utf-8")
            return fixed
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return text


def normalize_text(value: Any) -> str:
    if value is None:
        return ""
    text = fix_mojibake(str(value)).replace("\xa0", " ").strip()
    return " ".join(text.split())


def strip_accents(text: str) -> str:
    return "".join(
        ch
        for ch in unicodedata.normalize("NFD", text)
        if unicodedata.category(ch) != "Mn"
    )


def safe_code_slug(codigo: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "", normalize_text(codigo)).upper()
    return cleaned or "SEM_CODIGO"


def format_dimensao(value: Any) -> str:
    """
    Normalizes portal size/dimension labels (e.g. 'Tamanho: 74,50 x 74,50 PR' -> '74,5 x 74,5 PR',
    '90,00 x 90,00' -> '90 x 90') for clean display while preserving PR/RT suffixes.
    """
    text = normalize_text(value)
    if not text:
        return ""
    m_prefix = re.match(r"^tamanho\s*:\s*(.+)$", text, flags=re.IGNORECASE)
    if m_prefix:
        text = m_prefix.group(1).strip()
    if text.lower() in {"todos", "todas", "-", "--"}:
        return ""

    def _clean_num(match: re.Match[str]) -> str:
        whole, frac = match.group(1), match.group(2)
        trimmed = frac.rstrip("0")
        return f"{whole},{trimmed}" if trimmed else whole

    cleaned = re.sub(r"\b(\d+)[,.](\d+)\b", _clean_num, text)
    cleaned = re.sub(r"\s*[xX×]\s*", " x ", cleaned)
    return " ".join(cleaned.split())


def dimensao_search_variants(dimensao: str) -> list[str]:
    """
    Produces friendly search aliases for a dimension string so queries like
    '74x74', '74,5x74,5', '74.5 x 74.5', '74x74 PR' all match '74,5 x 74,5 PR'.
    """
    norm = format_dimensao(dimensao)
    if not norm:
        return []
    low = norm.lower()
    variants = {
        low,
        low.replace(" x ", "x"),
        low.replace(",", "."),
        low.replace(",", ".").replace(" x ", "x"),
    }
    m = re.match(r"^(\d+)(?:,\d+)?\s*x\s*(\d+)(?:,\d+)?(?:\s+(.*))?$", low)
    if m:
        w, h, suffix = m.group(1), m.group(2), (m.group(3) or "").strip()
        variants.add(f"{w}x{h}")
        variants.add(f"{w} x {h}")
        if suffix:
            variants.add(f"{w}x{h} {suffix}")
            variants.add(f"{w} x {h} {suffix}")
    return sorted(variants)


def infer_referencia(referencia: Any = "", qualidade: Any = "") -> str:
    """
    Normalizes the commercial reference class (e.g. EXTRA, COMERCIAL).
    Uses explicit `referencia` when available, otherwise infers from the report's
    `Ref` (`qualidade`) column (A -> EXTRA, C/B/COM -> COMERCIAL).
    """
    ref = strip_accents(normalize_text(referencia)).upper()
    if ref and ref != "TODOS":
        if "COM" in ref or "CIAL" in ref or ref in {"C", "B"}:
            return "COMERCIAL"
        if "EXTRA" in ref or ref == "A":
            return "EXTRA"
        return ref

    qual = strip_accents(normalize_text(qualidade)).upper()
    if qual in {"A", "EXTRA", "EXT"}:
        return "EXTRA"
    if qual in {"C", "B", "COM", "CIAL", "COMERCIAL"} or "COM" in qual or "CIAL" in qual:
        return "COMERCIAL"
    return qual


def parse_br_decimal(value: Any) -> Decimal | None:
    text = normalize_text(value)
    if not text:
        return None
    text = re.sub(r"(?i)\bm[²2]\b", "", text).strip()
    text = text.replace(" ", "")
    if not text:
        return None

    if "," in text:
        cleaned = text.replace(".", "").replace(",", ".")
    else:
        if re.match(r"^-?\d{1,3}(?:\.\d{3})+$", text):
            cleaned = text.replace(".", "")
        else:
            cleaned = text

    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def parse_forecast_date(value: Any) -> tuple[str, str, bool, str]:
    """
    Returns (display_date_br, iso_date, has_forecast, highlight_observation).
    """
    text = normalize_text(value)
    if not text or text in {"-", "--", "00/00/0000", "00/00/00"}:
        return "", "", False, ""

    m_br = DATE_BR_RE.match(text)
    if m_br:
        day, month, year = m_br.groups()
        if len(year) == 2:
            year = f"20{year}"
        display = f"{day}/{month}/{year}"
        iso = f"{year}-{month}-{day}"
        obs = f"{FORECAST_NOTICE_PREFIX}: {display} — {FORECAST_DISCLAIMER}"
        return display, iso, True, obs

    m_iso = DATE_ISO_RE.match(text)
    if m_iso:
        year, month, day = m_iso.groups()
        display = f"{day}/{month}/{year}"
        iso = f"{year}-{month}-{day}"
        obs = f"{FORECAST_NOTICE_PREFIX}: {display} — {FORECAST_DISCLAIMER}"
        return display, iso, True, obs

    obs = f"{FORECAST_NOTICE_PREFIX}: {text} — {FORECAST_DISCLAIMER}"
    return text, "", True, obs


def _classify_header(header: str) -> str | None:
    h = strip_accents(normalize_text(header)).lower().strip(" .:")
    if not h:
        return None
    # IMPORTANT: Check 'prev' / 'data' BEFORE 'prod' because
    # "Previsão de Produção" contains "prod"!
    if any(k in h for k in ("prev", "data", "disp")):
        return "previsao_producao"
    if any(k in h for k in ("cod", "sku")):
        return "codigo"
    if h in {"ref", "ref.", "referencia"} or any(
        k in h for k in ("qual", "tipo", "classe", "cls")
    ):
        return "qualidade"
    if any(k in h for k in ("prod", "desc", "item", "nome")):
        return "produto"
    if any(k in h for k in ("ean", "barra", "gtin")):
        return "ean"
    if any(k in h for k in ("bit", "cal", "tam")):
        return "bitola"
    if any(k in h for k in ("ton", "cor")):
        return "tonalidade"
    if "lote" in h:
        return "lote"
    if any(k in h for k in ("metr", "m2", "m²", "estoq", "saldo", "qtd", "quant")):
        return "metragem"
    return None


def _is_likely_header_row(cells: list[str]) -> bool:
    if len(cells) < 5:
        return False
    if parse_br_decimal(cells[-1]) is not None:
        return False
    matched = sum(1 for c in cells if _classify_header(c) is not None)
    return matched >= 2


def _is_summary_or_footer_row(cells: list[str]) -> bool:
    joined = strip_accents(" ".join(cells)).lower()
    if not joined.strip():
        return True
    if "previsao de producao" in joined and "sujeitos a alteracoes" in joined:
        return True
    first = strip_accents(cells[0]).lower()
    if first.startswith("total") or first.startswith("subtotal"):
        return True
    if "relatorio:" in joined and "representante:" in joined:
        return True
    return False


def _map_row_cells(
    cells: list[str],
    headers: list[str],
    *,
    image_src: str = "",
    produto_url: str = "",
    dimensao: str = "",
) -> dict[str, Any] | None:
    if len(cells) < 4 or _is_summary_or_footer_row(cells):
        return None

    mapped: dict[str, Any] = {
        "codigo": "",
        "produto": "",
        "ean": "",
        "dimensao": format_dimensao(dimensao),
        "previsao_producao": "",
        "qualidade": "",
        "bitola": "",
        "tonalidade": "",
        "lote": "",
        "metragem": None,
        "image_src": image_src,
        "image_url": "",
        "produto_url": produto_url,
        "extra": {},
    }

    header_map: dict[int, str] = {}
    if headers and len(headers) == len(cells):
        used_fields: set[str] = set()
        for idx, h in enumerate(headers):
            field = _classify_header(h)
            if field and field not in used_fields:
                header_map[idx] = field
                used_fields.add(field)

    if len(header_map) >= 4 and "metragem" in header_map.values():
        for idx, val in enumerate(cells):
            field = header_map.get(idx)
            if field == "metragem":
                mapped["metragem"] = parse_br_decimal(val)
            elif field:
                mapped[field] = val
            else:
                col_name = (
                    headers[idx]
                    if idx < len(headers) and headers[idx]
                    else f"col_{idx + 1}"
                )
                if val:
                    mapped["extra"][col_name] = val
    elif len(cells) == 9:
        mapped["codigo"] = cells[0]
        mapped["produto"] = cells[1]
        mapped["ean"] = cells[2]
        mapped["previsao_producao"] = cells[3]
        mapped["qualidade"] = cells[4]
        mapped["bitola"] = cells[5]
        mapped["tonalidade"] = cells[6]
        mapped["lote"] = cells[7]
        mapped["metragem"] = parse_br_decimal(cells[8])
    else:
        metragem = parse_br_decimal(cells[-1])
        if metragem is None:
            return None
        mapped["codigo"] = cells[0]
        mapped["produto"] = cells[1]
        mapped["metragem"] = metragem
        middle = cells[2:-1]
        remaining: list[tuple[int, str]] = []
        for idx, val in enumerate(middle, start=2):
            if not mapped["ean"] and EAN_RE.match(val):
                mapped["ean"] = val
            elif not mapped["previsao_producao"] and (
                DATE_BR_RE.match(val) or DATE_ISO_RE.match(val)
            ):
                mapped["previsao_producao"] = val
            else:
                remaining.append((idx, val))
        positional_targets = ["qualidade", "bitola", "tonalidade", "lote"]
        for pos, (orig_idx, val) in enumerate(remaining):
            if pos < len(positional_targets):
                mapped[positional_targets[pos]] = val
            else:
                col_name = (
                    headers[orig_idx]
                    if orig_idx < len(headers) and headers[orig_idx]
                    else f"col_{orig_idx + 1}"
                )
                if val:
                    mapped["extra"][col_name] = val

    if mapped["metragem"] is None:
        return None
    if not mapped["codigo"] and not mapped["produto"]:
        return None

    return mapped


def parse_report_html(html: str, base_url: str = "") -> dict[str, Any]:
    """
    Parses the HTML returned by Portal Grupo Incopisos Estoque report.
    Also extracts product preview image URLs (<span class="imagem-preview"><img src=...>)
    and external product catalog links (<a class="produto-link" href=...>).
    """
    soup = BeautifulSoup(html, "html.parser")
    full_text = normalize_text(soup.get_text(" "))

    representante = ""
    m_rep = re.search(
        r"REPRESENTANTE:\s*([^\n\r|]+?)(?:\s+Referencia:|\s+Tamanho:|\s+Marca:|$)",
        full_text,
        flags=re.IGNORECASE,
    )
    if m_rep:
        representante = normalize_text(m_rep.group(1))

    best_items: list[dict[str, Any]] = []
    best_headers: list[str] = []

    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if not rows:
            continue

        headers: list[str] = []
        parsed_rows: list[dict[str, Any]] = []
        current_dimensao = ""

        for tr in rows:
            direct_cells = tr.find_all(["th", "td"], recursive=False)
            if not direct_cells:
                continue

            # Extract cell texts cleanly (ignoring hidden preview spans if any text exists)
            cell_texts: list[str] = []
            for c in direct_cells:
                cell_texts.append(normalize_text(c.get_text(" ")))

            # Detect group banner rows like "Tamanho: 74,50 x 74,50 PR"
            non_empty_cells = [t for t in cell_texts if t]
            if len(non_empty_cells) == 1:
                m_dim = re.match(r"^tamanho\s*:\s*(.+)$", non_empty_cells[0], flags=re.IGNORECASE)
                if m_dim:
                    current_dimensao = format_dimensao(m_dim.group(1))
                    continue

            if all(c.name == "th" for c in direct_cells) and len(cell_texts) >= 4:
                headers = cell_texts
                continue

            if not parsed_rows and _is_likely_header_row(cell_texts):
                headers = cell_texts
                continue

            # Extract hover preview image URL & official product link from the row
            img_tag = tr.select_one("span.imagem-preview img[src], img[src*='produto_imagem']")
            raw_img_src = (img_tag.get("src") or "").strip() if img_tag else ""
            resolved_img_src = urljoin(base_url, raw_img_src) if (raw_img_src and base_url) else raw_img_src

            link_tag = tr.select_one("a.produto-link[href], a[href*='incopisos.com.br']")
            produto_url = (link_tag.get("href") or "").strip() if link_tag else ""

            row_obj = _map_row_cells(
                cell_texts,
                headers,
                image_src=resolved_img_src,
                produto_url=produto_url,
                dimensao=current_dimensao,
            )
            if row_obj is not None:
                parsed_rows.append(row_obj)

        if len(parsed_rows) > len(best_items):
            best_items = parsed_rows
            best_headers = headers

    return {
        "representante": representante,
        "headers": best_headers,
        "raw_items": best_items,
    }


def process_stock_rows(
    raw_items: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int, int]:
    """
    Applies the business rules:
    1. Groups and sums `metragem` ONLY when ALL other columns are identical.
    2. Preserves items with production forecast date and attaches a highlighted
       observation for that date.
    3. Preserves cached `image_url` and `produto_url` metadata.
    """
    grouped: dict[tuple[Any, ...], dict[str, Any]] = {}
    raw_count = len(raw_items)
    merged_duplicates = 0

    for raw in raw_items:
        codigo = normalize_text(raw.get("codigo"))
        produto = normalize_text(raw.get("produto"))
        ean = normalize_text(raw.get("ean"))
        dimensao = format_dimensao(raw.get("dimensao"))
        prev_br, prev_iso, tem_prev, obs_prev = parse_forecast_date(
            raw.get("previsao_producao")
        )
        qualidade = normalize_text(raw.get("qualidade"))
        referencia = infer_referencia(raw.get("referencia"), qualidade)
        bitola = normalize_text(raw.get("bitola"))
        tonalidade = normalize_text(raw.get("tonalidade"))
        lote = normalize_text(raw.get("lote"))
        image_url = normalize_text(raw.get("image_url"))
        produto_url = normalize_text(raw.get("produto_url"))

        extra_raw = raw.get("extra") or {}
        extra_clean = {
            normalize_text(k): normalize_text(v)
            for k, v in extra_raw.items()
            if normalize_text(k)
        }

        metragem_val = raw.get("metragem")
        if isinstance(metragem_val, Decimal):
            metragem = metragem_val
        elif isinstance(metragem_val, (int, float)):
            metragem = Decimal(str(metragem_val))
        else:
            parsed = parse_br_decimal(metragem_val)
            if parsed is None:
                continue
            metragem = parsed

        # Exact equality key across EVERY data column except metragem
        key = (
            codigo,
            produto,
            ean,
            dimensao,
            prev_br,
            referencia,
            qualidade,
            bitola,
            tonalidade,
            lote,
            tuple(sorted(extra_clean.items())),
        )

        if key in grouped:
            grouped[key]["_metragem_dec"] += metragem
            grouped[key]["linhas_agrupadas"] += 1
            if not grouped[key]["image_url"] and image_url:
                grouped[key]["image_url"] = image_url
            if not grouped[key]["produto_url"] and produto_url:
                grouped[key]["produto_url"] = produto_url
            merged_duplicates += 1
        else:
            grouped[key] = {
                "codigo": codigo,
                "produto": produto,
                "ean": ean,
                "dimensao": dimensao,
                "previsao_producao": prev_br,
                "previsao_iso": prev_iso,
                "tem_previsao": tem_prev,
                "observacao_previsao": obs_prev,
                "referencia": referencia,
                "qualidade": qualidade,
                "bitola": bitola,
                "tonalidade": tonalidade,
                "lote": lote,
                "_metragem_dec": metragem,
                "linhas_agrupadas": 1,
                "image_url": image_url,
                "produto_url": produto_url,
                "extra": extra_clean,
            }

    processed: list[dict[str, Any]] = []
    for entry in grouped.values():
        dec_val: Decimal = entry.pop("_metragem_dec")
        entry["metragem"] = float(dec_val.quantize(Decimal("0.01")))
        processed.append(entry)

    return processed, raw_count, merged_duplicates


def get_demo_dataset() -> dict[str, Any]:
    """
    Sample dataset modeled directly on the Incopisos Estoque report screenshot
    so the user can inspect the dashboard before configuring real .env credentials.
    """
    sample_rows = [
        ("IAC991010A", "PISO GRAY STONE IAC 991010", "7899896547866", "21/01/2027", "A", "30", "107", "0006-26", "46,55"),
        ("IAC991012A", "PISO POEME IAC 991012", "7899896551252", "", "A", "30", "105", "0005-26", "1.352,40"),
        ("IAC991012A", "PISO POEME IAC 991012", "7899896551252", "", "A", "30", "106", "0006-26", "5.000,00"),
        ("IPR990008A", "PISO CLASSIC IPR 990008", "7899896547835", "", "A", "30", "105", "0003-26", "5.000,00"),
        ("IPR990008A", "PISO CLASSIC IPR 990008", "7899896547835", "", "A", "30", "104", "0003-26", "3.780,35"),
        ("IPR990009A", "PISO DENVER IPR 990009", "7899896549273", "", "A", "30", "107", "0004-26", "4.329,15"),
        ("IPR990009A", "PISO DENVER IPR 990009", "7899896549273", "", "A", "30", "109", "0005-26", "5.000,00"),
        ("IPR990010A", "PISO POEME IPR 990010", "7899896551283", "", "A", "30", "103", "0003-26", "5.000,00"),
        ("IPR990010A", "PISO POEME IPR 990010", "7899896551283", "", "A", "30", "102", "0003-26", "267,05"),
        ("IRU991009A", "PISO GRAY STONE IRU 991009", "7899896546814", "", "A", "30", "140", "0006-26", "73,50"),
        ("IRU991009A", "PISO GRAY STONE IRU 991009", "7899896546814", "", "A", "30", "141", "0006-26", "88,20"),
        ("IRU991009A", "PISO GRAY STONE IRU 991009", "7899896546814", "", "A", "30", "143", "0006-26", "4.542,30"),
        ("MAC591002A", "PISO MANHATTAN GRIGIO MAC 591002", "7899896537898", "", "A", "30", "125", "0019-26", "3.376,10"),
        ("MAC591002A", "PISO MANHATTAN GRIGIO MAC 591002", "7899896537898", "", "A", "30", "124", "0018-26", "17,15"),
        ("MAC591004A", "PISO MUNICH MAC 591004", "7899896538109", "13/01/2027", "A", "30", "109", "0008-26", "36,75"),
        ("MAC591004A", "PISO MUNICH MAC 591004", "7899896538109", "13/01/2027", "A", "30", "105", "0004-24", "56,35"),
        ("MAC591006A", "PISO CHICAGO GRIS MAC 591006", "7899896546104", "16/01/2027", "A", "30", "127", "0010-26", "409,15"),
        ("MAC591006A", "PISO CHICAGO GRIS MAC 591006", "7899896546104", "16/01/2027", "A", "30", "128", "0017-26", "34,30"),
        ("MAC591006A", "PISO CHICAGO GRIS MAC 591006", "7899896546104", "16/01/2027", "A", "30", "129", "0017-26", "105,35"),
        ("MAC591008A", "PISO PUGLIA GRIGIO MAC 591008", "7899896548498", "", "A", "30", "107", "0005-26", "4.848,55"),
        ("MAC591010A", "PISO LANCELOT GRAY MAC 591010", "7899896548764", "15/01/2027", "A", "30", "106", "0006-26", "80,85"),
        ("MAC591011A", "PISO CHICAGO CARAMEL MAC 591011", "7899896548795", "", "A", "30", "114", "0009-26", "5.000,00"),
        ("MAC591013A", "PISO LANCELOT NUDE MAC 591013", "7899896551375", "08/01/2027", "A", "30", "102", "0003-26", "100,45"),
        ("MAC591013A", "PISO LANCELOT NUDE MAC 591013", "7899896551375", "08/01/2027", "A", "30", "103", "0004-26", "41,65"),
        ("MRU591007A", "PISO PUGLIA GRIGIO MRU 591007", "7899896546845", "", "A", "30", "123", "0009-25", "80,85"),
        ("MRU591007A", "PISO PUGLIA GRIGIO MRU 591007", "7899896546845", "", "A", "30", "138", "0015-26", "3.263,40"),
        ("MRU591007A", "PISO PUGLIA GRIGIO MRU 591007", "7899896546845", "", "A", "30", "120", "0009-25", "859,95"),
        ("MRU591014A", "PISO PUGLIA CREMA MRU 591014", "7899896551436", "", "A", "30", "111", "0005-26", "4.233,60"),
        ("MRU591014A", "PISO PUGLIA CREMA MRU 591014", "7899896551436", "", "A", "30", "103", "0004-26", "2.555,35"),
        ("MRU591014A", "PISO PUGLIA CREMA MRU 591014", "7899896551436", "", "A", "30", "112", "0005-26", "5.000,00"),
        # Exemplos de referência COMERCIAL
        ("IAC991012C", "PISO POEME IAC 991012", "7899896551269", "", "C", "30", "105", "0005-26", "1.180,50"),
        ("IPR990008C", "PISO CLASSIC IPR 990008", "7899896547842", "", "C", "30", "104", "0003-26", "2.410,00"),
        ("MAC591002C", "PISO MANHATTAN GRIGIO MAC 591002", "7899896537904", "", "C", "30", "125", "0019-26", "945,25"),
        ("MAC591006C", "PISO CHICAGO GRIS MAC 591006", "7899896546111", "18/01/2027", "C", "30", "127", "0010-26", "320,60"),
        ("MRU591014C", "PISO PUGLIA CREMA MRU 591014", "7899896551443", "", "C", "30", "111", "0005-26", "1.640,80"),
    ]
    raw_items = [
        {
            "codigo": r[0],
            "produto": r[1],
            "ean": r[2],
            "dimensao": (
                "90 x 90"
                if "991" in r[0] or "990" in r[0]
                else "74,5 x 74,5 PR"
                if "591" in r[0]
                else "75,5 x 75,5 RT"
            ),
            "previsao_producao": r[3],
            "referencia": "COMERCIAL" if r[4] == "C" else "EXTRA",
            "qualidade": r[4],
            "bitola": r[5],
            "tonalidade": r[6],
            "lote": r[7],
            "metragem": r[8],
            "image_url": "",
            "produto_url": "",
            "extra": {},
        }
        for r in sample_rows
    ]
    return {
        "representante": "DADOS DE DEMONSTRAÇÃO (exemplo do relatório)",
        "headers": [
            "Código",
            "Produto",
            "EAN",
            "Previsão Produção",
            "Ref",
            "Bit.",
            "Ton.",
            "Lote",
            "Saldo(M²)",
        ],
        "raw_items": raw_items,
    }
