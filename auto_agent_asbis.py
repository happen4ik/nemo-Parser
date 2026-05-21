"""
Агент автоматической загрузки прайса Asbis.
Запуск: python auto_agent_asbis.py
"""
import json
import logging
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests

# ═══════════════════════════════════════
#  КОНФИГУРАЦИЯ
# ═══════════════════════════════════════
FEED_URL      = "https://services.it4profit.com/product/ru/720/PriceAvail.xml?USERNAME=v.popov@nemo.kz&PASSWORD=Nemo2026!"
SUPPLIER_NAME = "Asbis"
API_BASE      = "http://localhost:8000"
INTERVAL_MIN  = 90
# ═══════════════════════════════════════

STATUS_FILE = Path("data/agent_asbis_status.json")
LOG_FILE    = Path("logs/agent_asbis.log")

Path("data").mkdir(exist_ok=True)
Path("logs").mkdir(exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger("agent_asbis")


def write_status(status: str, message: str, next_run: datetime | None = None):
    existing = {}
    if STATUS_FILE.exists():
        try:
            existing = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    existing.update({
        "last_run":     datetime.now(timezone.utc).isoformat(),
        "last_status":  status,
        "last_message": message,
        "next_run":     next_run.isoformat() if next_run else None,
        "runs_total":   existing.get("runs_total", 0) + (1 if status in ("ok", "error") else 0),
        "runs_failed":  existing.get("runs_failed", 0) + (1 if status == "error" else 0),
    })
    STATUS_FILE.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")


def fetch_and_parse() -> list[dict]:
    log.info("Скачиваю: %s", FEED_URL.split("?")[0])
    r = requests.get(
        FEED_URL,
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=120,
    )
    r.raise_for_status()
    log.info("Скачано: %.1f КБ", len(r.content) / 1024)

    root = ET.fromstring(r.content)

    items = []
    for price in root.iter("PRICE"):
        def txt(tag):
            el = price.find(tag)
            return el.text.strip() if el is not None and el.text else ""

        article = txt("WIC")
        name    = txt("DESCRIPTION")
        if not article and not name:
            continue

        raw_price = txt("MY_PRICE")
        try:
            p = float(raw_price) if raw_price else None
        except ValueError:
            p = None

        raw_retail = txt("RETAIL_PRICE")
        try:
            rp = float(raw_retail) if raw_retail else None
        except ValueError:
            rp = None

        raw_avail = txt("AVAIL")
        try:
            q = float(raw_avail) if raw_avail else None
        except ValueError:
            q = None

        # пропускаем позиции с нулевым остатком
        if q is not None and q == 0:
            continue

        items.append({
            "article":      article,
            "name":         name,
            "price":        p,
            "retail_price": rp,
            "quantity":     q,
            "currency":     "USD",
        })

    log.info("Распарсено позиций: %d", len(items))
    return items


def import_items(items: list[dict]) -> int:
    from database import SessionLocal
    from models import PriceItem
    from sqlalchemy import delete as sa_delete

    uploaded_at = datetime.now(timezone.utc).isoformat()
    records = [
        {
            "supplier":     SUPPLIER_NAME,
            "article":      it.get("article", ""),
            "name":         it.get("name", ""),
            "price":        it.get("price"),
            "retail_price": it.get("retail_price"),
            "quantity":     it.get("quantity"),
            "currency":     it.get("currency"),
            "uploaded_at":  uploaded_at,
        }
        for it in items
        if it.get("article") or it.get("name")
    ]
    db = SessionLocal()
    try:
        db.execute(sa_delete(PriceItem).where(PriceItem.supplier == SUPPLIER_NAME))
        db.bulk_insert_mappings(PriceItem, records)
        db.commit()
    finally:
        db.close()
    return len(records)


def run_once() -> str:
    items    = fetch_and_parse()
    imported = import_items(items)
    return f"Импортировано {imported:,} позиций ({SUPPLIER_NAME})"


def main():
    interval_sec = INTERVAL_MIN * 60
    log.info("=" * 55)
    log.info("Агент IT4Profit запущен")
    log.info("Интервал: %d мин", INTERVAL_MIN)
    log.info("=" * 55)

    while True:
        next_run = datetime.now(timezone.utc) + timedelta(seconds=interval_sec)
        write_status("running", "Выполняется загрузка...", next_run)

        try:
            msg = run_once()
            log.info(msg)
            write_status("ok", msg, next_run)
        except requests.HTTPError as e:
            err = f"HTTP {e.response.status_code}: {e.response.text[:200]}"
            log.error("Ошибка HTTP: %s", err)
            write_status("error", err, next_run)
        except Exception as e:
            log.error("Ошибка: %s", e)
            write_status("error", str(e), next_run)

        log.info("Следующий запуск через %d мин. (%s)",
                 INTERVAL_MIN, next_run.strftime("%H:%M:%S"))
        time.sleep(interval_sec)


if __name__ == "__main__":
    import sys as _sys
    if "--once" in _sys.argv:
        # Однократный запуск (вызов из веб-интерфейса)
        try:
            msg = run_once()
            log.info(msg)
            print(msg)
        except Exception as e:
            log.error("Ошибка: %s", e)
            print(f"Ошибка: {e}", file=_sys.stderr)
            _sys.exit(1)
    else:
        main()
