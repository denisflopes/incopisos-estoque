from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from app.config import DATA_DIR, DB_PATH
from app.processor import dimensao_search_variants, format_dimensao, infer_referencia


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def init_db(db_path: Path = DB_PATH) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sync_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                status TEXT NOT NULL,           -- running, success, error, demo
                source TEXT NOT NULL DEFAULT 'portal', -- portal, demo
                raw_rows INTEGER NOT NULL DEFAULT 0,
                grouped_rows INTEGER NOT NULL DEFAULT 0,
                merged_duplicates INTEGER NOT NULL DEFAULT 0,
                total_metragem REAL NOT NULL DEFAULT 0,
                forecast_rows INTEGER NOT NULL DEFAULT 0,
                forecast_metragem REAL NOT NULL DEFAULT 0,
                representante TEXT DEFAULT '',
                filters_json TEXT DEFAULT '{}',
                headers_json TEXT DEFAULT '[]',
                error_message TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS stock_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sync_run_id INTEGER NOT NULL,
                codigo TEXT NOT NULL DEFAULT '',
                produto TEXT NOT NULL DEFAULT '',
                ean TEXT NOT NULL DEFAULT '',
                dimensao TEXT NOT NULL DEFAULT '',
                previsao_producao TEXT NOT NULL DEFAULT '',
                previsao_iso TEXT NOT NULL DEFAULT '',
                tem_previsao INTEGER NOT NULL DEFAULT 0,
                observacao_previsao TEXT NOT NULL DEFAULT '',
                referencia TEXT NOT NULL DEFAULT '',
                qualidade TEXT NOT NULL DEFAULT '',
                bitola TEXT NOT NULL DEFAULT '',
                tonalidade TEXT NOT NULL DEFAULT '',
                lote TEXT NOT NULL DEFAULT '',
                metragem REAL NOT NULL DEFAULT 0,
                linhas_agrupadas INTEGER NOT NULL DEFAULT 1,
                image_url TEXT NOT NULL DEFAULT '',
                produto_url TEXT NOT NULL DEFAULT '',
                extra_json TEXT NOT NULL DEFAULT '{}',
                FOREIGN KEY (sync_run_id) REFERENCES sync_runs(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_stock_sync_run ON stock_items(sync_run_id);
            CREATE INDEX IF NOT EXISTS idx_stock_codigo ON stock_items(codigo);
            CREATE INDEX IF NOT EXISTS idx_stock_previsao ON stock_items(tem_previsao);
            """
        )
        # Safe additive migration for existing SQLite databases
        existing_cols = {
            row[1]
            for row in conn.execute("PRAGMA table_info(stock_items)").fetchall()
        }
        if "referencia" not in existing_cols:
            conn.execute("ALTER TABLE stock_items ADD COLUMN referencia TEXT NOT NULL DEFAULT ''")
        if "dimensao" not in existing_cols:
            conn.execute("ALTER TABLE stock_items ADD COLUMN dimensao TEXT NOT NULL DEFAULT ''")
        if "image_url" not in existing_cols:
            conn.execute("ALTER TABLE stock_items ADD COLUMN image_url TEXT NOT NULL DEFAULT ''")
        if "produto_url" not in existing_cols:
            conn.execute("ALTER TABLE stock_items ADD COLUMN produto_url TEXT NOT NULL DEFAULT ''")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_stock_referencia ON stock_items(referencia)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_stock_dimensao ON stock_items(dimensao)"
        )
        conn.commit()


@contextmanager
def get_conn(db_path: Path = DB_PATH) -> Iterator[sqlite3.Connection]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def create_sync_run(
    *,
    source: str,
    filters: dict[str, str],
    db_path: Path = DB_PATH,
) -> int:
    with get_conn(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO sync_runs (started_at, status, source, filters_json)
            VALUES (?, 'running', ?, ?)
            """,
            (utc_now_iso(), source, json.dumps(filters, ensure_ascii=False)),
        )
        conn.commit()
        return int(cur.lastrowid)


def complete_sync_run_success(
    run_id: int,
    *,
    items: list[dict[str, Any]],
    raw_rows: int,
    merged_duplicates: int,
    representante: str,
    headers: list[str],
    status: str = "success",
    db_path: Path = DB_PATH,
) -> None:
    total_metragem = round(sum(float(i["metragem"]) for i in items), 2)
    forecast_items = [i for i in items if i["tem_previsao"]]
    forecast_rows = len(forecast_items)
    forecast_metragem = round(sum(float(i["metragem"]) for i in forecast_items), 2)

    with get_conn(db_path) as conn:
        conn.executemany(
            """
            INSERT INTO stock_items (
                sync_run_id, codigo, produto, ean, dimensao,
                previsao_producao, previsao_iso, tem_previsao, observacao_previsao,
                referencia, qualidade, bitola, tonalidade, lote,
                metragem, linhas_agrupadas, image_url, produto_url, extra_json
            )
            VALUES (
                :sync_run_id, :codigo, :produto, :ean, :dimensao,
                :previsao_producao, :previsao_iso, :tem_previsao, :observacao_previsao,
                :referencia, :qualidade, :bitola, :tonalidade, :lote,
                :metragem, :linhas_agrupadas, :image_url, :produto_url, :extra_json
            )
            """,
            [
                {
                    "sync_run_id": run_id,
                    "codigo": item["codigo"],
                    "produto": item["produto"],
                    "ean": item["ean"],
                    "dimensao": format_dimensao(item.get("dimensao", "")),
                    "previsao_producao": item["previsao_producao"],
                    "previsao_iso": item["previsao_iso"],
                    "tem_previsao": 1 if item["tem_previsao"] else 0,
                    "observacao_previsao": item["observacao_previsao"],
                    "referencia": infer_referencia(
                        item.get("referencia", ""), item.get("qualidade", "")
                    ),
                    "qualidade": item["qualidade"],
                    "bitola": item["bitola"],
                    "tonalidade": item["tonalidade"],
                    "lote": item["lote"],
                    "metragem": float(item["metragem"]),
                    "linhas_agrupadas": int(item.get("linhas_agrupadas", 1)),
                    "image_url": item.get("image_url", ""),
                    "produto_url": item.get("produto_url", ""),
                    "extra_json": json.dumps(item.get("extra", {}), ensure_ascii=False),
                }
                for item in items
            ],
        )

        conn.execute(
            """
            UPDATE sync_runs
            SET finished_at = ?,
                status = ?,
                raw_rows = ?,
                grouped_rows = ?,
                merged_duplicates = ?,
                total_metragem = ?,
                forecast_rows = ?,
                forecast_metragem = ?,
                representante = ?,
                headers_json = ?
            WHERE id = ?
            """,
            (
                utc_now_iso(),
                status,
                raw_rows,
                len(items),
                merged_duplicates,
                total_metragem,
                forecast_rows,
                forecast_metragem,
                representante,
                json.dumps(headers, ensure_ascii=False),
                run_id,
            ),
        )

        # Keep only the latest 30 snapshots' items to keep SQLite compact
        conn.execute(
            """
            DELETE FROM stock_items
            WHERE sync_run_id NOT IN (
                SELECT id FROM sync_runs
                WHERE status IN ('success', 'demo')
                ORDER BY id DESC
                LIMIT 30
            )
            """
        )
        conn.commit()


def complete_sync_run_error(
    run_id: int,
    error_message: str,
    db_path: Path = DB_PATH,
) -> None:
    with get_conn(db_path) as conn:
        conn.execute(
            """
            UPDATE sync_runs
            SET finished_at = ?,
                status = 'error',
                error_message = ?
            WHERE id = ?
            """,
            (utc_now_iso(), error_message[:2000], run_id),
        )
        conn.commit()


def get_latest_valid_run(db_path: Path = DB_PATH) -> dict[str, Any] | None:
    with get_conn(db_path) as conn:
        row = conn.execute(
            """
            SELECT * FROM sync_runs
            WHERE status IN ('success', 'demo')
            ORDER BY id DESC
            LIMIT 1
            """
        ).fetchone()
        return _hydrate_run(row) if row else None


def get_latest_run_any(db_path: Path = DB_PATH) -> dict[str, Any] | None:
    with get_conn(db_path) as conn:
        row = conn.execute(
            """
            SELECT * FROM sync_runs
            ORDER BY id DESC
            LIMIT 1
            """
        ).fetchone()
        return _hydrate_run(row) if row else None


def get_sync_history(limit: int = 25, db_path: Path = DB_PATH) -> list[dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM sync_runs
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [_hydrate_run(r) for r in rows]


def _append_referencia_clause(
    clauses: list[str], params: list[Any], referencia_filter: str
) -> None:
    ref_norm = (referencia_filter or "all").strip().upper()
    if not ref_norm or ref_norm == "ALL":
        return
    if ref_norm == "EXTRA":
        clauses.append(
            "(UPPER(referencia) = 'EXTRA' OR (referencia = '' AND UPPER(qualidade) IN ('A', 'EXTRA', 'EXT')))"
        )
    elif ref_norm == "COMERCIAL":
        clauses.append(
            "(UPPER(referencia) = 'COMERCIAL' OR (referencia = '' AND UPPER(qualidade) IN ('C', 'B', 'COM', 'CIAL', 'COMERCIAL')))"
        )
    else:
        clauses.append("UPPER(referencia) = ?")
        params.append(ref_norm)


def _matches_search_query(item: dict[str, Any], query: str) -> bool:
    q = " ".join(query.strip().lower().split())
    if not q:
        return True
    q_compact = q.replace(" x ", "x").replace(",", ".")
    parts = [
        item.get("codigo", ""),
        item.get("produto", ""),
        item.get("ean", ""),
        item.get("dimensao", ""),
        *dimensao_search_variants(item.get("dimensao", "")),
        item.get("referencia", ""),
        item.get("qualidade", ""),
        item.get("lote", ""),
        item.get("tonalidade", ""),
        item.get("bitola", ""),
        item.get("previsao_producao", ""),
    ]
    hay = " ".join(str(p) for p in parts if p).lower()
    return q in hay or q_compact in hay


def get_stock_items_for_run(
    run_id: int,
    *,
    search: str = "",
    previsao_filter: str = "all",
    referencia_filter: str = "all",
    dimensao_filter: str = "all",
    sort_by: str = "produto",
    sort_dir: str = "asc",
    db_path: Path = DB_PATH,
) -> list[dict[str, Any]]:
    allowed_sort = {
        "codigo": "codigo",
        "produto": "produto",
        "ean": "ean",
        "dimensao": "dimensao",
        "previsao_producao": "CASE WHEN previsao_iso = '' THEN '9999-12-31' ELSE previsao_iso END",
        "referencia": "referencia",
        "qualidade": "qualidade",
        "bitola": "bitola",
        "tonalidade": "tonalidade",
        "lote": "lote",
        "metragem": "metragem",
        "linhas_agrupadas": "linhas_agrupadas",
    }
    sort_expr = allowed_sort.get(sort_by, "produto")
    direction = "DESC" if sort_dir.lower() == "desc" else "ASC"

    clauses = ["sync_run_id = ?"]
    params: list[Any] = [run_id]

    if previsao_filter == "forecast":
        clauses.append("tem_previsao = 1")
    elif previsao_filter == "ready":
        clauses.append("tem_previsao = 0")

    _append_referencia_clause(clauses, params, referencia_filter)

    dim_norm = (dimensao_filter or "all").strip()
    if dim_norm and dim_norm.lower() != "all":
        clauses.append("LOWER(dimensao) = ?")
        params.append(format_dimensao(dim_norm).lower())

    where_sql = " AND ".join(clauses)
    query = f"""
        SELECT * FROM stock_items
        WHERE {where_sql}
        ORDER BY {sort_expr} {direction}, codigo ASC, lote ASC
    """

    with get_conn(db_path) as conn:
        rows = conn.execute(query, params).fetchall()
        result = [
            {
                "id": r["id"],
                "codigo": r["codigo"],
                "produto": r["produto"],
                "ean": r["ean"],
                "dimensao": r["dimensao"] or "",
                "previsao_producao": r["previsao_producao"],
                "previsao_iso": r["previsao_iso"],
                "tem_previsao": bool(r["tem_previsao"]),
                "observacao_previsao": r["observacao_previsao"],
                "referencia": infer_referencia(r["referencia"], r["qualidade"]),
                "qualidade": r["qualidade"],
                "bitola": r["bitola"],
                "tonalidade": r["tonalidade"],
                "lote": r["lote"],
                "metragem": round(float(r["metragem"]), 2),
                "linhas_agrupadas": int(r["linhas_agrupadas"]),
                "image_url": r["image_url"] or "",
                "produto_url": r["produto_url"] or "",
                "extra": json.loads(r["extra_json"] or "{}"),
            }
            for r in rows
        ]
    if search.strip():
        result = [item for item in result if _matches_search_query(item, search)]
    return result


def get_product_summary_for_run(
    run_id: int,
    *,
    search: str = "",
    referencia_filter: str = "all",
    previsao_filter: str = "all",
    dimensao_filter: str = "all",
    db_path: Path = DB_PATH,
) -> list[dict[str, Any]]:
    clauses = ["sync_run_id = ?"]
    params: list[Any] = [run_id]

    if previsao_filter == "forecast":
        clauses.append("tem_previsao = 1")
    elif previsao_filter == "ready":
        clauses.append("tem_previsao = 0")

    _append_referencia_clause(clauses, params, referencia_filter)

    dim_norm = (dimensao_filter or "all").strip()
    if dim_norm and dim_norm.lower() != "all":
        clauses.append("LOWER(dimensao) = ?")
        params.append(format_dimensao(dim_norm).lower())

    where_sql = " AND ".join(clauses)
    query = f"""
        SELECT
            codigo,
            produto,
            ean,
            MAX(dimensao) AS dimensao,
            referencia,
            MAX(qualidade) AS qualidade,
            COUNT(*) AS qtd_lotes,
            SUM(metragem) AS metragem_total,
            SUM(CASE WHEN tem_previsao = 0 THEN metragem ELSE 0 END) AS metragem_pronta,
            SUM(CASE WHEN tem_previsao = 1 THEN metragem ELSE 0 END) AS metragem_previsao,
            SUM(CASE WHEN tem_previsao = 1 THEN 1 ELSE 0 END) AS lotes_com_previsao,
            GROUP_CONCAT(DISTINCT CASE WHEN previsao_producao != '' THEN previsao_producao END) AS datas_previsao,
            MAX(image_url) AS image_url,
            MAX(produto_url) AS produto_url
        FROM stock_items
        WHERE {where_sql}
        GROUP BY codigo, produto, ean, referencia
        ORDER BY metragem_total DESC, produto ASC
    """

    with get_conn(db_path) as conn:
        rows = conn.execute(query, params).fetchall()
        products = [
            {
                "codigo": r["codigo"],
                "produto": r["produto"],
                "ean": r["ean"],
                "dimensao": r["dimensao"] or "",
                "referencia": infer_referencia(r["referencia"], r["qualidade"]),
                "qualidade": r["qualidade"] or "",
                "qtd_lotes": int(r["qtd_lotes"]),
                "metragem_total": round(float(r["metragem_total"] or 0), 2),
                "metragem_pronta": round(float(r["metragem_pronta"] or 0), 2),
                "metragem_previsao": round(float(r["metragem_previsao"] or 0), 2),
                "lotes_com_previsao": int(r["lotes_com_previsao"] or 0),
                "datas_previsao": [
                    d.strip()
                    for d in (r["datas_previsao"] or "").split(",")
                    if d.strip()
                ],
                "image_url": r["image_url"] or "",
                "produto_url": r["produto_url"] or "",
            }
            for r in rows
        ]
    if search.strip():
        products = [p for p in products if _matches_search_query(p, search)]
    return products


def _hydrate_run(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "status": row["status"],
        "source": row["source"],
        "raw_rows": int(row["raw_rows"]),
        "grouped_rows": int(row["grouped_rows"]),
        "merged_duplicates": int(row["merged_duplicates"]),
        "total_metragem": round(float(row["total_metragem"]), 2),
        "forecast_rows": int(row["forecast_rows"]),
        "forecast_metragem": round(float(row["forecast_metragem"]), 2),
        "ready_metragem": round(
            float(row["total_metragem"]) - float(row["forecast_metragem"]), 2
        ),
        "representante": row["representante"] or "",
        "filters": json.loads(row["filters_json"] or "{}"),
        "headers": json.loads(row["headers_json"] or "[]"),
        "error_message": row["error_message"] or "",
    }
