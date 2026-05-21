"""
Универсальный агент-планировщик.
Читает настройки из таблицы agent_configs (БД),
при старте сразу запускает все активные агенты,
далее каждые 60 с проверяет, у кого истёк интервал, и запускает их.
"""
import logging
import time
from datetime import datetime, timezone

from database import SessionLocal, init_db
from models import AgentConfig
from agent_runner import run_one

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-7s  %(name)s — %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("universal_agent")

TICK = 60  # секунд между проверками


def get_active_agents() -> list[int]:
    """Возвращает ID всех активных агентов."""
    db = SessionLocal()
    try:
        rows = (db.query(AgentConfig.id)
                  .filter(AgentConfig.active == 1)
                  .all())
        return [r.id for r in rows]
    finally:
        db.close()


def should_run(agent_id: int) -> bool:
    """Проверяет, истёк ли интервал для агента."""
    db = SessionLocal()
    try:
        cfg = db.get(AgentConfig, agent_id)
        if not cfg or not cfg.active:
            return False
        if cfg.last_status == "running":
            return False  # уже выполняется
        if not cfg.last_run_at:
            return True   # ни разу не запускался

        try:
            last = datetime.fromisoformat(cfg.last_run_at)
            if last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            elapsed = (datetime.now(timezone.utc) - last).total_seconds() / 60
            return elapsed >= (cfg.interval_min or 30)
        except (ValueError, TypeError):
            return True
    finally:
        db.close()


def check_failures():
    """Логирует предупреждения об агентах с 3+ ошибками подряд."""
    db = SessionLocal()
    try:
        bad = (db.query(AgentConfig)
                 .filter(AgentConfig.active == 1,
                         AgentConfig.fail_count >= 3)
                 .all())
        for cfg in bad:
            log.warning(
                "⚠  Агент #%d «%s»: %d ошибок подряд! Последняя: %s",
                cfg.id, cfg.supplier_name, cfg.fail_count, cfg.last_message,
            )
    finally:
        db.close()


def main():
    log.info("═══ Универсальный агент запущен ═══")
    init_db()

    # ── Запуск всех агентов при старте ───────────────────────────────────────
    ids = get_active_agents()
    log.info("Активных агентов: %d — запускаем сразу", len(ids))
    for aid in ids:
        try:
            run_one(aid)
        except Exception as exc:
            log.error("Ошибка при старте агента #%d: %s", aid, exc)

    # ── Основной цикл ─────────────────────────────────────────────────────────
    while True:
        time.sleep(TICK)
        ids = get_active_agents()
        for aid in ids:
            if should_run(aid):
                try:
                    run_one(aid)
                except Exception as exc:
                    log.error("Ошибка агента #%d: %s", aid, exc)
        check_failures()


if __name__ == "__main__":
    main()
