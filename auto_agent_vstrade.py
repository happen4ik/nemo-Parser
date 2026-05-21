"""
Агент автоматической загрузки прайса VS Trade.
Запуск: python auto_agent_vstrade.py
"""
import json
import logging
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))

# ═══════════════════════════════════════
#  КОНФИГУРАЦИЯ
# ═══════════════════════════════════════
FILE_URL      = "https://vstrade.kz/t/price.php"
SUPPLIER_NAME = "VS Trade"
API_BASE      = "http://localhost:8000"
INTERVAL_MIN  = 90   # интервал обновления (минуты)
# ═══════════════════════════════════════

STATUS_FILE = Path("data/agent_vstrade_status.json")
LOG_FILE    = Path("logs/agent_vstrade.log")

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
log = logging.getLogger("agent_vstrade")


# ── Status ────────────────────────────────────────────────────────────────────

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


# ── Download ──────────────────────────────────────────────────────────────────

def download_file() -> tuple[bytes, str]:
    log.info("Скачиваю: %s", FILE_URL)
    r = requests.get(
        FILE_URL,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        timeout=60,
        allow_redirects=True,
    )
    r.raise_for_status()

    ct = r.headers.get("Content-Type", "")
    if "html" in ct.lower():
        raise RuntimeError("Сервер вернул HTML — возможно, требуется авторизация")

    # Определяем формат по первым байтам (надёжнее чем Content-Type)
    magic = r.content[:4]
    if magic[:2] == b'PK':
        filename = "price.xlsx"          # ZIP → xlsx
    elif magic[:8] == b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1':
        filename = "price.xls"           # OLE2 → xls
    else:
        filename = "price.csv"           # всё остальное → CSV (включая UTF-8 BOM)

    log.info("Скачано: %s (%.1f КБ, Content-Type: %s)", filename, len(r.content) / 1024, ct)
    return r.content, filename


# ── Parse & import ───────────────────────────────────────────────────────────

def parse_file(file_bytes: bytes, filename: str) -> list[dict]:
    from parsers import read_file, autodetect_mapping

    sheets = read_file(file_bytes, filename)
    items = []

    for sheet_name, df in sheets.items():
        mapping = autodetect_mapping(df.columns.tolist())
        missing = [k for k, v in mapping.items() if not v]
        if missing:
            log.warning("Лист «%s»: не определены колонки: %s", sheet_name or "CSV", missing)

        col_name = mapping.get("name", "")
        col_art  = mapping.get("article", "")
        col_prc  = mapping.get("price", "")
        col_qty  = mapping.get("quantity", "")

        from parsers import detect_currency
        currency = detect_currency(col_prc) if col_prc else None

        for _, row in df.iterrows():
            def get(col):
                if col and col in row:
                    v = row[col]
                    return "" if str(v).lower() in ("nan", "") else str(v).strip()
                return ""

            def get_float(col):
                raw = get(col)
                if not raw:
                    return None
                raw = raw.replace(",", ".").replace(" ", "").replace("\xa0", "")
                try:
                    return float(raw)
                except ValueError:
                    return None

            name    = get(col_name)
            article = get(col_art)
            if not name and not article:
                continue

            qty = get_float(col_qty)
            # пропускаем позиции с нулевым остатком
            if qty is not None and qty == 0:
                continue

            items.append({
                "article":  article,
                "name":     name,
                "price":    get_float(col_prc),
                "quantity": qty,
                "currency": currency,
            })

    log.info("Разобрано позиций: %d (без нулевых остатков)", len(items))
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


# ── One cycle ─────────────────────────────────────────────────────────────────

def run_once() -> str:
    file_bytes, filename = download_file()
    items    = parse_file(file_bytes, filename)
    imported = import_items(items)
    msg = f"Импортировано {imported:,} позиций ({SUPPLIER_NAME})"
    log.info(msg)
    return msg


# ── Main loop ─────────────────────────────────────────────────────────────────

def main():
    interval_sec = INTERVAL_MIN * 60
    log.info("=" * 55)
    log.info("Агент VS Trade запущен")
    log.info("URL: %s", FILE_URL)
    log.info("Интервал: %d мин", INTERVAL_MIN)
    log.info("=" * 55)

    while True:
        next_run = datetime.now(timezone.utc) + timedelta(seconds=interval_sec)
        write_status("running", "Выполняется загрузка...", next_run)

        try:
            msg = run_once()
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
