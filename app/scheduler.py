from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.config import load_settings
from app.database import (
    complete_sync_run_error,
    complete_sync_run_success,
    create_sync_run,
    get_latest_valid_run,
    init_db,
)
from app.processor import get_demo_dataset, process_stock_rows
from app.scraper import PortalScrapeError, scrape_incopisos_stock

logger = logging.getLogger("incopisos.scheduler")

JOB_ID = "incopisos_stock_sync"


class SyncManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._is_syncing = False
        self._scheduler = BackgroundScheduler(timezone="UTC")
        self._started = False

    @property
    def is_syncing(self) -> bool:
        return self._is_syncing

    def start(self) -> None:
        if self._started:
            return
        init_db()
        settings = load_settings()

        # Seed demo snapshot once if database is empty and credentials are not yet set
        if get_latest_valid_run() is None and not settings.has_credentials:
            self.seed_demo_data()

        self._scheduler.add_job(
            self.run_sync,
            trigger=IntervalTrigger(minutes=settings.refresh_interval_minutes),
            id=JOB_ID,
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        self._scheduler.start()
        self._started = True
        logger.info(
            "Agendador iniciado: atualização automática a cada %d minutos.",
            settings.refresh_interval_minutes,
        )

        # If credentials are already configured, trigger an initial sync in background
        if settings.has_credentials:
            self.trigger_async_sync()

    def stop(self) -> None:
        if self._started:
            self._scheduler.shutdown(wait=False)
            self._started = False

    def next_run_iso(self) -> str | None:
        if not self._started:
            return None
        job = self._scheduler.get_job(JOB_ID)
        if not job or not job.next_run_time:
            return None
        return job.next_run_time.astimezone(timezone.utc).isoformat()

    def seed_demo_data(self) -> int:
        settings = load_settings()
        filters = {
            "relatorio": settings.filter_relatorio,
            "referencia": settings.filter_referencia,
            "tamanho": settings.filter_tamanho,
            "marca": settings.filter_marca,
            "produto": settings.filter_produto,
        }
        demo = get_demo_dataset()
        processed, raw_count, merged = process_stock_rows(demo["raw_items"])
        run_id = create_sync_run(source="demo", filters=filters)
        complete_sync_run_success(
            run_id,
            items=processed,
            raw_rows=raw_count,
            merged_duplicates=merged,
            representante=demo["representante"],
            headers=demo["headers"],
            status="demo",
        )
        logger.info("Base de demonstração carregada (%d linhas).", len(processed))
        return run_id

    def trigger_async_sync(self) -> bool:
        if self._is_syncing:
            return False
        t = threading.Thread(target=self.run_sync, name="manual-sync", daemon=True)
        t.start()
        return True

    def run_sync(self) -> dict[str, Any]:
        if not self._lock.acquire(blocking=False):
            logger.info("Sincronização já está em andamento; ignorando chamada concorrente.")
            return {"status": "already_running"}

        self._is_syncing = True
        settings = load_settings()
        filters = {
            "relatorio": settings.filter_relatorio,
            "referencia": settings.filter_referencia,
            "tamanho": settings.filter_tamanho,
            "marca": settings.filter_marca,
            "produto": settings.filter_produto,
        }

        try:
            if not settings.has_credentials:
                logger.info(
                    "Credenciais ausentes no .env — aguardando preenchimento de PORTAL_USER e PORTAL_PASSWORD."
                )
                return {
                    "status": "missing_credentials",
                    "message": "Preencha PORTAL_USER e PORTAL_PASSWORD no arquivo .env.",
                }

            run_id = create_sync_run(source="portal", filters=filters)
            try:
                result = scrape_incopisos_stock(settings)
                complete_sync_run_success(
                    run_id,
                    items=result["items"],
                    raw_rows=result["raw_rows"],
                    merged_duplicates=result["merged_duplicates"],
                    representante=result["representante"],
                    headers=result["headers"],
                    status="success",
                )
                return {
                    "status": "success",
                    "run_id": run_id,
                    "grouped_rows": len(result["items"]),
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            except PortalScrapeError as exc:
                logger.error("Erro na coleta do portal: %s", exc)
                complete_sync_run_error(run_id, str(exc))
                return {"status": "error", "run_id": run_id, "error": str(exc)}
            except Exception as exc:  # noqa: BLE001
                logger.exception("Erro inesperado durante a sincronização")
                complete_sync_run_error(run_id, str(exc))
                return {"status": "error", "run_id": run_id, "error": str(exc)}
        finally:
            self._is_syncing = False
            self._lock.release()


sync_manager = SyncManager()
