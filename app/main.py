from __future__ import annotations

import csv
import io
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from pydantic import BaseModel

from app.config import ENV_PATH, IMAGES_DIR, load_settings, save_credentials
from app.database import (
    get_latest_run_any,
    get_latest_valid_run,
    get_product_summary_for_run,
    get_stock_items_for_run,
    get_sync_history,
    init_db,
)
from app.scheduler import sync_manager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    sync_manager.start()
    yield
    sync_manager.stop()


app = FastAPI(
    title="Painel de Estoque — Grupo Incopisos",
    version="1.0.0",
    lifespan=lifespan,
)

IMAGES_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.mount("/images", StaticFiles(directory=IMAGES_DIR), name="images")


@app.get("/", include_in_schema=False)
def serve_dashboard() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/status")
def api_status() -> dict[str, Any]:
    settings = load_settings()
    latest_valid = get_latest_valid_run()
    last_attempt = get_latest_run_any()
    return {
        "is_syncing": sync_manager.is_syncing,
        "has_credentials": settings.has_credentials,
        "portal_user": settings.portal_user,
        "env_path": str(ENV_PATH),
        "portal_url": settings.portal_url,
        "portal_sistema": settings.portal_sistema,
        "interval_minutes": settings.refresh_interval_minutes,
        "next_sync_at": sync_manager.next_run_iso(),
        "filters": {
            "relatorio": settings.filter_relatorio,
            "referencia": settings.filter_referencia,
            "tamanho": settings.filter_tamanho,
            "marca": settings.filter_marca,
            "produto": settings.filter_produto,
        },
        "latest_run": latest_valid,
        "last_attempt": last_attempt,
    }


@app.get("/api/stock")
def api_stock(
    search: str = Query(default="", description="Busca por código, produto, dimensão (ex: 74x74), EAN, lote, tonalidade ou data"),
    previsao: str = Query(default="all", pattern="^(all|ready|forecast)$"),
    referencia: str = Query(default="all", description="Filtro de referência: all, EXTRA, COMERCIAL"),
    dimensao: str = Query(default="all", description="Filtro de dimensão: all ou valor exato"),
    sort_by: str = Query(default="produto"),
    sort_dir: str = Query(default="asc", pattern="^(asc|desc)$"),
) -> dict[str, Any]:
    latest = get_latest_valid_run()
    if not latest:
        return {
            "run": None,
            "items": [],
            "reference_counts": {"all": 0, "EXTRA": 0, "COMERCIAL": 0},
            "dimension_counts": {},
            "filtered_summary": {
                "rows": 0,
                "unique_products": 0,
                "total_metragem": 0.0,
                "ready_metragem": 0.0,
                "forecast_metragem": 0.0,
                "forecast_rows": 0,
            },
        }

    items = get_stock_items_for_run(
        latest["id"],
        search=search,
        previsao_filter=previsao,
        referencia_filter=referencia,
        dimensao_filter=dimensao,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )

    total_m2 = round(sum(i["metragem"] for i in items), 2)
    forecast_items = [i for i in items if i["tem_previsao"]]
    forecast_m2 = round(sum(i["metragem"] for i in forecast_items), 2)
    ready_m2 = round(total_m2 - forecast_m2, 2)
    unique_skus = len({i["codigo"] for i in items if i["codigo"]})

    # Full run items for reference/dimension counts & overall unique SKU count
    all_items = (
        items
        if (not search.strip() and previsao == "all" and referencia.lower() == "all" and dimensao.lower() == "all")
        else get_stock_items_for_run(latest["id"])
    )
    run_unique_skus = len({i["codigo"] for i in all_items if i["codigo"]})
    ref_counts: dict[str, int] = {"all": len(all_items), "EXTRA": 0, "COMERCIAL": 0}
    dim_counts: dict[str, int] = {}
    for row in all_items:
        ref_key = (row.get("referencia") or "").upper()
        if ref_key:
            ref_counts[ref_key] = ref_counts.get(ref_key, 0) + 1
        dim_key = (row.get("dimensao") or "").strip()
        if dim_key:
            dim_counts[dim_key] = dim_counts.get(dim_key, 0) + 1

    return {
        "run": {**latest, "unique_products": run_unique_skus},
        "items": items,
        "reference_counts": ref_counts,
        "dimension_counts": dim_counts,
        "filtered_summary": {
            "rows": len(items),
            "unique_products": unique_skus,
            "total_metragem": total_m2,
            "ready_metragem": ready_m2,
            "forecast_metragem": forecast_m2,
            "forecast_rows": len(forecast_items),
        },
    }


@app.get("/api/products")
def api_products(
    search: str = Query(default=""),
    referencia: str = Query(default="all"),
    previsao: str = Query(default="all", pattern="^(all|ready|forecast)$"),
    dimensao: str = Query(default="all"),
) -> dict[str, Any]:
    latest = get_latest_valid_run()
    if not latest:
        return {"run": None, "products": []}
    products = get_product_summary_for_run(
        latest["id"],
        search=search,
        referencia_filter=referencia,
        previsao_filter=previsao,
        dimensao_filter=dimensao,
    )
    return {"run": latest, "products": products}


@app.get("/api/history")
def api_history(limit: int = Query(default=25, ge=1, le=100)) -> dict[str, Any]:
    return {"runs": get_sync_history(limit=limit)}


class CredentialsPayload(BaseModel):
    portal_user: str
    portal_password: str = ""
    portal_sistema: str = "PED"
    sync_now: bool = True


@app.post("/api/credentials")
def api_save_credentials(payload: CredentialsPayload) -> JSONResponse:
    user = payload.portal_user.strip()
    if not user:
        raise HTTPException(status_code=400, detail="Informe o usuário do portal.")

    current = load_settings()
    if not payload.portal_password and not current.portal_password:
        raise HTTPException(status_code=400, detail="Informe a senha do portal.")

    updated = save_credentials(
        portal_user=user,
        portal_password=payload.portal_password or None,
        portal_sistema=payload.portal_sistema or "PED",
    )

    sync_started = False
    if payload.sync_now and updated.has_credentials:
        sync_started = sync_manager.trigger_async_sync()

    return JSONResponse(
        status_code=200,
        content={
            "status": "saved",
            "has_credentials": updated.has_credentials,
            "sync_started": sync_started,
            "message": (
                "Credenciais salvas localmente no .env e atualização iniciada!"
                if sync_started
                else "Credenciais salvas localmente no .env!"
            ),
        },
    )


@app.post("/api/sync")
def api_trigger_sync() -> JSONResponse:
    settings = load_settings()
    if not settings.has_credentials:
        raise HTTPException(
            status_code=400,
            detail=(
                "Credenciais não configuradas. Edite o arquivo .env preenchendo "
                "PORTAL_USER e PORTAL_PASSWORD e clique em Atualizar Agora novamente."
            ),
        )
    started = sync_manager.trigger_async_sync()
    if not started:
        return JSONResponse(
            status_code=409,
            content={"status": "already_running", "message": "Já existe uma atualização em andamento."},
        )
    return JSONResponse(
        status_code=202,
        content={"status": "started", "message": "Atualização iniciada em segundo plano."},
    )


def _format_br(value: float) -> str:
    return f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


@app.get("/api/export/csv")
def api_export_csv(
    search: str = Query(default=""),
    previsao: str = Query(default="all", pattern="^(all|ready|forecast)$"),
    referencia: str = Query(default="all"),
    dimensao: str = Query(default="all"),
) -> StreamingResponse:
    latest = get_latest_valid_run()
    if not latest:
        raise HTTPException(status_code=404, detail="Nenhum dado de estoque disponível para exportação.")

    items = get_stock_items_for_run(
        latest["id"],
        search=search,
        previsao_filter=previsao,
        referencia_filter=referencia,
        dimensao_filter=dimensao,
    )

    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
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
            "Linhas Agrupadas",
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
                _format_br(item["metragem"]),
                item["linhas_agrupadas"],
            ]
        )

    filename = f"estoque_incopisos_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
    content = ("\ufeff" + buf.getvalue()).encode("utf-8")
    return StreamingResponse(
        io.BytesIO(content),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/export/xlsx")
def api_export_xlsx(
    search: str = Query(default=""),
    previsao: str = Query(default="all", pattern="^(all|ready|forecast)$"),
    referencia: str = Query(default="all"),
    dimensao: str = Query(default="all"),
) -> StreamingResponse:
    latest = get_latest_valid_run()
    if not latest:
        raise HTTPException(status_code=404, detail="Nenhum dado de estoque disponível para exportação.")

    items = get_stock_items_for_run(
        latest["id"],
        search=search,
        previsao_filter=previsao,
        referencia_filter=referencia,
        dimensao_filter=dimensao,
    )
    products = get_product_summary_for_run(
        latest["id"],
        search=search,
        referencia_filter=referencia,
        previsao_filter=previsao,
        dimensao_filter=dimensao,
    )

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
                item["metragem"],
                item["linhas_agrupadas"],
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
    widths = [14, 36, 18, 16, 14, 18, 48, 8, 9, 12, 12, 16, 14]
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(row=1, column=idx).column_letter].width = width

    # Second tab: product summary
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

    out = io.BytesIO()
    wb.save(out)
    out.seek(0)
    filename = f"estoque_incopisos_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return StreamingResponse(
        out,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
