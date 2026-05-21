"""
Агент автоматической загрузки прайса Marcom.
Запуск: python auto_agent_marcom.py

Скачивает RAR-архив, извлекает XLS и импортирует в систему.
Структура файла: первые 10 строк — шапка компании, строка 10 — заголовки,
колонки: 'Полное наименование' (артикул+название), 'Цена, тн.' (цена).
"""
import io
import json
import logging
import re
import time
import rarfile

rarfile.UNRAR_TOOL = r"C:\Program Files\WinRAR\UnRAR.exe"

import pandas as pd
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests

# ═══════════════════════════════════════
#  КОНФИГУРАЦИЯ
# ═══════════════════════════════════════
FILE_URL      = "http://db.marcom-dc.com:8080/Outbox/Price.rar"
SUPPLIER_NAME = "Marcom"
API_BASE      = "http://localhost:8000"
INTERVAL_MIN  = 90

# Строка с заголовками (0-based). В файле Marcom — строка 10.
HEADER_ROW    = 10
# ═══════════════════════════════════════

STATUS_FILE = Path("data/agent_marcom_status.json")
LOG_FILE    = Path("logs/agent_marcom.log")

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
log = logging.getLogger("agent_marcom")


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


def download_and_extract() -> tuple[bytes, str]:
    """Скачивает RAR и извлекает XLS/XLSX/CSV файл."""
    log.info("Скачиваю: %s", FILE_URL)
    r = requests.get(FILE_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=60)
    r.raise_for_status()
    log.info("Скачано: %.1f КБ", len(r.content) / 1024)

    rf = rarfile.RarFile(io.BytesIO(r.content))
    for info in rf.infolist():
        if any(info.filename.lower().endswith(ext) for ext in (".xlsx", ".xls", ".csv")):
            data = rf.read(info.filename)
            log.info("Извлечено: %s (%.1f КБ)", info.filename, len(data) / 1024)
            return data, info.filename

    raise RuntimeError("В архиве не найден файл прайса")


def parse_float(val) -> float | None:
    """Конвертирует значение ячейки в float."""
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    s = str(val).replace(",", ".").replace(" ", "").replace("\xa0", "").strip()
    try:
        return float(s)
    except (ValueError, TypeError):
        return None


def split_article_name(cell: str) -> tuple[str, str]:
    """
    Разбивает ячейку вида 'HP 623H7ET HP EliteDesk 800 G9...' на артикул и название.
    Артикул — первое слово+код (до второго пробела), остальное — название.
    Пример: 'HP 623H7ET HP EliteDesk...' → article='HP 623H7ET', name='HP EliteDesk...'
    """
    cell = cell.strip()
    if not cell:
        return "", ""

    # Ищем паттерн: слово (бренд) + буквенно-цифровой код
    m = re.match(r'^(\S+\s+\S+)\s+(.+)$', cell)
    if m:
        possible_art = m.group(1)
        rest = m.group(2)
        # Артикул если вторая часть содержит цифры (типичный код товара)
        if re.search(r'\d', possible_art):
            return possible_art, rest

    # Если паттерн не найден — всё название, артикул пустой
    return "", cell


def parse_sheet(xf: pd.ExcelFile, sheet_name: str) -> list[dict]:
    """Парсит один лист прайса Marcom."""
    try:
        df = pd.read_excel(
            xf,
            sheet_name=sheet_name,
            header=HEADER_ROW,
            dtype=str,
        )
    except Exception as e:
        log.warning("Не удалось прочитать лист «%s»: %s", sheet_name, e)
        return []

    log.info("Лист «%s»: %d строк, колонки: %s", sheet_name, len(df), df.columns.tolist()[:6])

    # Находим колонки по ключевым словам
    col_fullname = None
    col_price    = None
    col_name     = None

    for col in df.columns:
        c = str(col).lower().strip()
        if "полное" in c and "наименование" in c:
            col_fullname = col
        elif "наименование" in c and col_fullname != col:
            col_name = col
        elif "цена" in c or "price" in c or "стоимость" in c:
            col_price = col

    # Определяем валюту по названию колонки цены
    from parsers import detect_currency
    currency = detect_currency(str(col_price)) if col_price else None

    if not col_fullname and not col_name:
        log.warning("  Не найдены колонки наименования в листе «%s»", sheet_name)
        return []

    items = []
    for _, row in df.iterrows():
        full = str(row.get(col_fullname, "") or "").strip() if col_fullname else ""
        short = str(row.get(col_name, "") or "").strip() if col_name else ""

        # Пропускаем пустые строки и строки-разделители
        if not full and not short:
            continue
        if full.lower() in ("nan", "") and short.lower() in ("nan", ""):
            continue

        price = parse_float(row.get(col_price)) if col_price else None

        if full and full.lower() not in ("nan",):
            article, name = split_article_name(full)
        else:
            article, name = "", short

        if not name and not article:
            continue

        items.append({
            "article":      article,
            "name":         name,
            "price":        price,
            "retail_price": None,
            "quantity":     None,
            "currency":     currency,
        })

    log.info("  Разобрано позиций: %d", len(items))
    return items


def import_items(items: list[dict], supplier: str) -> int:
    from database import SessionLocal
    from models import PriceItem
    from sqlalchemy import delete as sa_delete

    uploaded_at = datetime.now(timezone.utc).isoformat()
    records = [
        {
            "supplier":     supplier,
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
        db.execute(sa_delete(PriceItem).where(PriceItem.supplier == supplier))
        db.bulk_insert_mappings(PriceItem, records)
        db.commit()
    finally:
        db.close()
    return len(records)


def run_once() -> str:
    xls_bytes, filename = download_and_extract()
    xf = pd.ExcelFile(io.BytesIO(xls_bytes), engine="xlrd")
    log.info("Листов в файле: %d (%s)", len(xf.sheet_names), xf.sheet_names)

    total = 0
    suppliers = []

    for sheet_name in xf.sheet_names:
        items = parse_sheet(xf, sheet_name)
        if not items:
            continue

        # Имя поставщика: "Marcom" для одного листа, "Marcom / Лист" для нескольких
        if len(xf.sheet_names) > 1:
            db_supplier = f"{SUPPLIER_NAME} / {sheet_name}"
        else:
            db_supplier = SUPPLIER_NAME

        imported = import_items(items, db_supplier)
        total += imported
        suppliers.append(f"{db_supplier} ({imported})")

    return f"Импортировано {total:,} позиций: {', '.join(suppliers)}"


def main():
    interval_sec = INTERVAL_MIN * 60
    log.info("=" * 55)
    log.info("Агент Marcom запущен")
    log.info("URL: %s", FILE_URL)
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
