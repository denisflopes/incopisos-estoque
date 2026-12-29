from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.config import IMAGES_DIR, load_settings
from app.http_scraper import scrape_incopisos_stock_http
from app.processor import get_demo_dataset, infer_referencia, process_stock_rows

STATIC_DIR = ROOT_DIR / "app" / "static"


def _format_br(value: float) -> str:
    return f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _build_product_summary(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_sku: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for item in items:
        ref = infer_referencia(item.get("referencia", ""), item.get("qualidade", ""))
        key = (item["codigo"], item["produto"], item["ean"], ref)
        entry = by_sku.get(key)
        if entry is None:
            entry = {
                "codigo": item["codigo"],
                "produto": item["produto"],
                "ean": item["ean"],
                "dimensao": item.get("dimensao", ""),
                "referencia": ref,
                "qualidade": item.get("qualidade", ""),
                "qtd_lotes": 0,
                "metragem_total": 0.0,
                "metragem_pronta": 0.0,
                "metragem_previsao": 0.0,
                "lotes_com_previsao": 0,
                "_dates": set(),
                "image_url": "",
                "produto_url": "",
            }
            by_sku[key] = entry

        if not entry["dimensao"] and item.get("dimensao"):
            entry["dimensao"] = item["dimensao"]

        m2 = float(item["metragem"])
        entry["qtd_lotes"] += 1
        entry["metragem_total"] += m2
        if item["tem_previsao"]:
            entry["metragem_previsao"] += m2
            entry["lotes_com_previsao"] += 1
            if item["previsao_producao"]:
                entry["_dates"].add(item["previsao_producao"])
        else:
            entry["metragem_pronta"] += m2

        if not entry["image_url"] and item.get("image_url"):
            entry["image_url"] = item["image_url"]
        if not entry["produto_url"] and item.get("produto_url"):
            entry["produto_url"] = item["produto_url"]

    products: list[dict[str, Any]] = []
    for entry in by_sku.values():
        dates = sorted(entry.pop("_dates"))
        entry["metragem_total"] = round(entry["metragem_total"], 2)
        entry["metragem_pronta"] = round(entry["metragem_pronta"], 2)
        entry["metragem_previsao"] = round(entry["metragem_previsao"], 2)
        entry["datas_previsao"] = dates
        products.append(entry)

    products.sort(key=lambda p: (-p["metragem_total"], p["produto"]))
    return products


def _write_csv(items: list[dict[str, Any]], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(
            [
                "Código",
                "Produto",
                "Dimensão",
                "EAN",
                "Referência",
                "Previsão Produção",
                "Observação Previsão",
                "Classe",
                "Bitola",
                "Tonalidade",
                "Lote",
                "Metragem (m²)",
                "Linhas Somadas",
            ]
        )
        for item in items:
            writer.writerow(
                [
                    item["codigo"],
                    item["produto"],
                    item.get("dimensao", ""),
                    item["ean"],
                    item.get("referencia", ""),
                    item["previsao_producao"],
                    item["observacao_previsao"],
                    item["qualidade"],
                    item["bitola"],
                    item["tonalidade"],
                    item["lote"],
                    _format_br(float(item["metragem"])),
                    item.get("linhas_agrupadas", 1),
                ]
            )


def _write_xlsx(
    items: list[dict[str, Any]],
    products: list[dict[str, Any]],
    out_path: Path,
) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "Estoque Tratado"

    header_fill = PatternFill(start_color="1B365D", end_color="1B365D", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    forecast_fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
    forecast_font = Font(color="92400E", bold=True)

    headers = [
        "Código",
        "Produto",
        "Dimensão",
        "EAN",
        "Referência",
        "Previsão Produção",
        "Observação em Destaque",
        "Classe",
        "Bitola",
        "Tonalidade",
        "Lote",
        "Metragem (m²)",
        "Linhas Somadas",
    ]
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for row_idx, item in enumerate(items, start=2):
        ws.append(
            [
                item["codigo"],
                item["produto"],
                item.get("dimensao", ""),
                item["ean"],
                item.get("referencia", ""),
                item["previsao_producao"],
                item["observacao_previsao"],
                item["qualidade"],
                item["bitola"],
                item["tonalidade"],
                item["lote"],
                float(item["metragem"]),
                int(item.get("linhas_agrupadas", 1)),
            ]
        )
        ws.cell(row=row_idx, column=12).number_format = "#,##0.00"
        if item["tem_previsao"]:
            for col_idx in range(1, len(headers) + 1):
                c = ws.cell(row=row_idx, column=col_idx)
                c.fill = forecast_fill
                if col_idx in (6, 7):
                    c.font = forecast_font

    ws.freeze_panes = "A2"
    for idx, width in enumerate([14, 36, 18, 16, 14, 18, 48, 8, 9, 12, 12, 16, 14], start=1):
        ws.column_dimensions[ws.cell(row=1, column=idx).column_letter].width = width

    ws2 = wb.create_sheet("Resumo por Produto")
    p_headers = [
        "Código",
        "Produto",
        "Dimensão",
        "EAN",
        "Referência",
        "Qtd. Lotes",
        "Pronta Entrega (m²)",
        "Com Previsão (m²)",
        "Total Geral (m²)",
        "Datas de Previsão",
    ]
    ws2.append(p_headers)
    for col_idx in range(1, len(p_headers) + 1):
        cell = ws2.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
    for r_idx, prod in enumerate(products, start=2):
        ws2.append(
            [
                prod["codigo"],
                prod["produto"],
                prod.get("dimensao", ""),
                prod["ean"],
                prod.get("referencia", ""),
                prod["qtd_lotes"],
                prod["metragem_pronta"],
                prod["metragem_previsao"],
                prod["metragem_total"],
                ", ".join(prod["datas_previsao"]),
            ]
        )
        for c_num in (7, 8, 9):
            ws2.cell(row=r_idx, column=c_num).number_format = "#,##0.00"
    ws2.freeze_panes = "A2"
    for idx, width in enumerate([14, 38, 18, 16, 14, 12, 20, 20, 20, 24], start=1):
        ws2.column_dimensions[ws2.cell(row=1, column=idx).column_letter].width = width

    wb.save(out_path)


def _to_relative_image_url(url: str) -> str:
    if not url:
        return ""
    if url.startswith("/images/"):
        return "." + url
    return url


def build_static_site(
    out_dir: Path,
    *,
    from_db: bool = False,
    demo: bool = False,
    scraper_mode: str | None = None,
    scraped_data: dict[str, Any] | None = None,
    images_dir: Path | None = None,
    remote_existing_images: set[str] | None = None,
) -> dict[str, Any]:
    """
    Produces a completely static, credential-free bundle inside `out_dir`
    suitable for GitHub Pages, Cloudflare Pages, or AWS Lambda deployment.
    """
    settings = load_settings()
    now_iso = datetime.now(timezone.utc).isoformat()
    filters = {
        "relatorio": settings.filter_relatorio,
        "referencia": settings.filter_referencia,
        "tamanho": settings.filter_tamanho,
        "marca": settings.filter_marca,
        "produto": settings.filter_produto,
    }
    target_images_dir = images_dir or IMAGES_DIR

    if demo:
        demo_data = get_demo_dataset()
        items, raw_count, merged = process_stock_rows(demo_data["raw_items"])
        products = _build_product_summary(items)
        total_m2 = round(sum(float(i["metragem"]) for i in items), 2)
        forecast_items = [i for i in items if i["tem_previsao"]]
        forecast_m2 = round(sum(float(i["metragem"]) for i in forecast_items), 2)
        run_meta = {
            "id": int(datetime.now(timezone.utc).timestamp()),
            "finished_at": now_iso,
            "status": "demo",
            "source": "static",
            "raw_rows": raw_count,
            "grouped_rows": len(items),
            "merged_duplicates": merged,
            "total_metragem": total_m2,
            "ready_metragem": round(total_m2 - forecast_m2, 2),
            "forecast_rows": len(forecast_items),
            "forecast_metragem": forecast_m2,
            "unique_products": len({i["codigo"] for i in items if i["codigo"]}),
            "representante": demo_data["representante"],
            "filters": filters,
        }
    elif from_db:
        from app.database import (
            get_latest_valid_run,
            get_product_summary_for_run,
            get_stock_items_for_run,
            init_db,
        )

        init_db()
        latest = get_latest_valid_run()
        if not latest:
            raise RuntimeError("Nenhum dado salvo no SQLite para exportar.")
        items = get_stock_items_for_run(latest["id"])
        products = get_product_summary_for_run(latest["id"])
        run_meta = {
            "id": latest["id"],
            "finished_at": latest["finished_at"] or now_iso,
            "status": "success",
            "source": "static",
            "raw_rows": latest["raw_rows"],
            "grouped_rows": latest["grouped_rows"],
            "merged_duplicates": latest["merged_duplicates"],
            "total_metragem": latest["total_metragem"],
            "ready_metragem": latest["ready_metragem"],
            "forecast_rows": latest["forecast_rows"],
            "forecast_metragem": latest["forecast_metragem"],
            "unique_products": len({i["codigo"] for i in items if i["codigo"]}),
            "representante": latest["representante"],
            "filters": latest["filters"] or filters,
        }
    else:
        if scraped_data is not None:
            scraped = scraped_data
        else:
            mode = (scraper_mode or settings.scraper_mode or "http").strip().lower()
            if mode == "playwright":
                from app.scraper import scrape_incopisos_stock

                scraped = scrape_incopisos_stock(settings)
            else:
                scraped = scrape_incopisos_stock_http(
                    settings,
                    images_dir=target_images_dir,
                    remote_existing_images=remote_existing_images,
                )

        items = scraped["items"]
        products = _build_product_summary(items)
        total_m2 = round(sum(float(i["metragem"]) for i in items), 2)
        forecast_items = [i for i in items if i["tem_previsao"]]
        forecast_m2 = round(sum(float(i["metragem"]) for i in forecast_items), 2)
        run_meta = {
            "id": int(datetime.now(timezone.utc).timestamp()),
            "finished_at": now_iso,
            "status": "success",
            "source": "static",
            "raw_rows": scraped["raw_rows"],
            "grouped_rows": len(items),
            "merged_duplicates": scraped["merged_duplicates"],
            "total_metragem": total_m2,
            "ready_metragem": round(total_m2 - forecast_m2, 2),
            "forecast_rows": len(forecast_items),
            "forecast_metragem": forecast_m2,
            "unique_products": len({i["codigo"] for i in items if i["codigo"]}),
            "representante": scraped["representante"],
            "filters": filters,
        }

    # Normalize image paths to relative "./images/..." for subpath hosting (e.g. GitHub Pages)
    clean_items = [
        {
            "codigo": i["codigo"],
            "produto": i["produto"],
            "ean": i["ean"],
            "dimensao": i.get("dimensao", ""),
            "previsao_producao": i["previsao_producao"],
            "previsao_iso": i["previsao_iso"],
            "tem_previsao": bool(i["tem_previsao"]),
            "observacao_previsao": i["observacao_previsao"],
            "referencia": infer_referencia(i.get("referencia", ""), i.get("qualidade", "")),
            "qualidade": i["qualidade"],
            "bitola": i["bitola"],
            "tonalidade": i["tonalidade"],
            "lote": i["lote"],
            "metragem": round(float(i["metragem"]), 2),
            "linhas_agrupadas": int(i.get("linhas_agrupadas", 1)),
            "image_url": _to_relative_image_url(i.get("image_url", "")),
            "produto_url": i.get("produto_url", ""),
        }
        for i in items
    ]

    clean_products = [
        {
            **p,
            "image_url": _to_relative_image_url(p.get("image_url", "")),
        }
        for p in products
    ]

    # Rebuild dist directory cleanly
    if out_dir.exists():
        shutil.rmtree(out_dir)
    (out_dir / "static").mkdir(parents=True, exist_ok=True)
    (out_dir / "data").mkdir(parents=True, exist_ok=True)
    (out_dir / "images").mkdir(parents=True, exist_ok=True)

    # Copy static frontend assets
    for fname in ("styles.css", "app.js", "gadia-logo.png"):
        shutil.copy2(STATIC_DIR / fname, out_dir / "static" / fname)

    # Generate static index.html with relative paths & data-mode="static"
    index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    index_html = index_html.replace("<body>", '<body data-mode="static">', 1)
    index_html = index_html.replace('href="/static/', 'href="./static/')
    index_html = index_html.replace('src="/static/', 'src="./static/')
    (out_dir / "index.html").write_text(index_html, encoding="utf-8")

    # Add .nojekyll so GitHub Pages serves everything cleanly
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")

    # Copy cached product images present locally in target_images_dir
    copied_images = 0
    if target_images_dir.exists():
        for img_file in target_images_dir.iterdir():
            if img_file.is_file() and img_file.suffix.lower() in {
                ".jpg",
                ".jpeg",
                ".png",
                ".webp",
                ".gif",
            }:
                shutil.copy2(img_file, out_dir / "images" / img_file.name)
                copied_images += 1

    # Write static JSON snapshot
    payload = {
        "generated_at": now_iso,
        "interval_minutes": settings.refresh_interval_minutes,
        "run": run_meta,
        "items": clean_items,
        "products": clean_products,
    }
    json_text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    # Defense-in-depth: guarantee credentials NEVER leak into exported JSON
    for secret_val in (settings.portal_password, settings.gh_token):
        if secret_val and len(secret_val) >= 4 and secret_val in json_text:
            raise RuntimeError("ABORTADO: valor sensível detectado no JSON de saída!")

    (out_dir / "data" / "stock.json").write_text(json_text, encoding="utf-8")

    # Pre-generate static Excel and CSV downloads
    _write_csv(clean_items, out_dir / "data" / "estoque.csv")
    _write_xlsx(clean_items, clean_products, out_dir / "data" / "estoque.xlsx")

    print(
        f"Build estático concluído em {out_dir}: "
        f"{len(clean_items)} linhas, {len(clean_products)} SKUs, {copied_images} imagens locais."
    )
    return {
        "out_dir": str(out_dir),
        "rows": len(clean_items),
        "unique_skus": len(clean_products),
        "copied_images": copied_images,
        "run": run_meta,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Gera site estático seguro (sem credenciais) para GitHub Pages."
    )
    parser.add_argument("--out", default="dist", help="Pasta de saída (padrão: dist)")
    parser.add_argument(
        "--from-db",
        action="store_true",
        help="Usa a última coleta salva no SQLite local em vez de raspar o portal novamente",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Gera um bundle estático usando o dataset de demonstração (EXTRA + COMERCIAL)",
    )
    parser.add_argument(
        "--scraper",
        choices=["http", "playwright"],
        default=None,
        help="Motor de coleta (padrão: http, sem navegador)",
    )
    args = parser.parse_args()
    build_static_site(
        Path(args.out).resolve(),
        from_db=args.from_db,
        demo=args.demo,
        scraper_mode=args.scraper,
    )


if __name__ == "__main__":
    main()
