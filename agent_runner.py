"""
Ядро универсального агента.
Используется как auto_agent_universal.py (отдельный процесс),
так и из main.py (фоновый поток при ручном запуске).
"""
import io
import json
import logging
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import requests
from sqlalchemy import delete

from database import SessionLocal
from models import AgentConfig, PriceItem
from parsers import apply_mapping, autodetect_mapping, read_file

log = logging.getLogger("agent_runner")


# ── Скачивание файла ──────────────────────────────────────────────────────────

def download_file(url: str, auth_type: str = "none",
                  auth_login: str = "", auth_pass: str = "",
                  auth_token: str = "") -> tuple[bytes, str]:
    """Скачивает файл по URL с опциональной авторизацией.
    Возвращает (bytes, filename)."""
    headers = {"User-Agent": "Mozilla/5.0"}
    auth = None

    if auth_type == "basic":
        auth = (auth_login, auth_pass)
    elif auth_type == "bearer":
        headers["Authorization"] = f"Bearer {auth_token}"

    r = requests.get(url, headers=headers, auth=auth, timeout=120)
    r.raise_for_status()

    # Определяем имя файла
    filename = url.split("?")[0].split("/")[-1] or "file"
    cd = r.headers.get("Content-Disposition", "")
    if "filename=" in cd:
        m = re.search(r'filename=["\']?([^"\';\r\n]+)', cd)
        if m:
            filename = m.group(1).strip().strip('"\'')

    return r.content, filename


# ── Распаковка архивов ────────────────────────────────────────────────────────

def extract_zip(file_bytes: bytes) -> tuple[bytes, str]:
    """Извлекает первый Excel/CSV файл из ZIP-архива."""
    with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
        for name in zf.namelist():
            if any(name.lower().endswith(ext) for ext in (".xlsx", ".xls", ".csv")):
                return zf.read(name), name
    raise ValueError("В ZIP-архиве не найден файл прайса (xlsx/xls/csv)")


# ── Парсинг по типу источника ─────────────────────────────────────────────────

def parse_excel_csv(file_bytes: bytes, filename: str, config: AgentConfig,
                    uploaded_at: str) -> list[dict]:
    """Excel / CSV / HTML-таблица → список записей."""
    from parsers import detect_currency
    sheets_data = read_file(file_bytes, filename)
    records = []

    for sheet_name, df in sheets_data.items():
        # Если выбран конкретный лист — пропускаем остальные
        if config.sheet_name and sheet_name and sheet_name != config.sheet_name:
            continue

        columns = df.columns.tolist()

        # Маппинг: из конфига или автодетект
        if config.col_name or config.col_article or config.col_price:
            mapping = {
                "name":         config.col_name or "",
                "article":      config.col_article or "",
                "price":        config.col_price or "",
                "quantity":     config.col_quantity or "",
                "retail_price": config.col_retail_price or "",
            }
        else:
            mapping = autodetect_mapping(columns)

        is_multi = len(sheets_data) > 1
        db_supplier = (f"{config.supplier_name} / {sheet_name}"
                       if is_multi and sheet_name else config.supplier_name)

        recs = apply_mapping(df, mapping, db_supplier, uploaded_at)

        # Если валюта не определилась по названию колонки — применяем дефолтную
        default_cur = (config.default_currency or "").strip().upper() or None
        if default_cur:
            for r in recs:
                if not r.get("currency"):
                    r["currency"] = default_cur

        records.extend(recs)

    return records


def parse_yml(file_bytes: bytes, config: AgentConfig, uploaded_at: str) -> list[dict]:
    """YML / XML фид (Яндекс.Маркет и совместимые) → список записей."""
    root = ET.fromstring(file_bytes)
    shop = root.find("shop")
    if shop is None:
        raise ValueError("Не найден тег <shop> в YML")

    offers_el = shop.find("offers")
    if offers_el is None:
        raise ValueError("Не найден тег <offers> в YML")

    records = []
    for offer in offers_el.findall("offer"):
        def txt(tag):
            el = offer.find(tag)
            return el.text.strip() if el is not None and el.text else ""

        def flt(val):
            if not val:
                return None
            try:
                return float(val.replace(",", ".").replace(" ", "").replace("\xa0", ""))
            except (ValueError, AttributeError):
                return None

        article = offer.get("id", "").strip()
        name    = txt("name") or txt("model") or txt("description")
        price   = flt(txt("price"))

        qty_str = txt("quantity") or txt("count") or txt("stock")
        qty = flt(qty_str)
        if qty is None:
            avail = offer.get("available", "").lower()
            if avail == "true":
                qty = 1.0
            elif avail == "false":
                qty = 0.0

        currency_id = offer.get("currencyId", "").upper().strip()
        currency = currency_id if currency_id in ("USD", "KZT", "RUB", "EUR") else None
        # Фоллбэк на дефолтную валюту агента
        if not currency:
            currency = (config.default_currency or "").strip().upper() or None

        if not (article or name):
            continue
        if qty is not None and qty <= 0:
            continue

        records.append({
            "supplier":     config.supplier_name,
            "article":      article,
            "name":         name,
            "price":        price,
            "retail_price": None,
            "quantity":     qty,
            "currency":     currency,
            "uploaded_at":  uploaded_at,
        })

    return records


def parse_json(file_bytes: bytes, config: AgentConfig, uploaded_at: str) -> list[dict]:
    """JSON-фид → список записей."""
    data = json.loads(file_bytes.decode("utf-8-sig"))

    # Поддерживаем {items:[...]} и просто [...]
    if isinstance(data, dict):
        for key in ("items", "products", "offers", "data", "results"):
            if key in data and isinstance(data[key], list):
                data = data[key]
                break

    if not isinstance(data, list):
        raise ValueError("JSON не содержит список товаров")

    # Маппинг
    mapping = {
        "name":         config.col_name or "",
        "article":      config.col_article or "",
        "price":        config.col_price or "",
        "quantity":     config.col_quantity or "",
        "retail_price": config.col_retail_price or "",
    }
    if not any(mapping.values()) and data:
        mapping = autodetect_mapping(list(data[0].keys()))

    def gv(obj, field):
        if not field:
            return ""
        v = obj.get(field)
        return str(v).strip() if v is not None else ""

    def gf(obj, field):
        raw = gv(obj, field)
        if not raw:
            return None
        try:
            return float(raw.replace(",", ".").replace(" ", "").replace("\xa0", ""))
        except (ValueError, AttributeError):
            return None

    records = []
    for obj in data:
        name    = gv(obj, mapping.get("name", ""))
        article = gv(obj, mapping.get("article", ""))
        if not name and not article:
            continue
        qty = gf(obj, mapping.get("quantity", ""))
        if qty is not None and qty <= 0:
            continue  # нет в наличии
        default_cur = (config.default_currency or "").strip().upper() or None
        records.append({
            "supplier":     config.supplier_name,
            "name":         name,
            "article":      article,
            "price":        gf(obj, mapping.get("price", "")),
            "quantity":     qty,
            "retail_price": gf(obj, mapping.get("retail_price", "")),
            "currency":     default_cur,
            "uploaded_at":  uploaded_at,
        })

    return records


# ── Основная функция запуска одного агента ────────────────────────────────────

def run_one(agent_id: int, force: bool = False):
    """Запускает один агент по его ID. Обновляет статус в БД.
    force=True — запустить даже если агент неактивен (ручной запуск)."""
    db = SessionLocal()
    try:
        config = db.get(AgentConfig, agent_id)
        if not config or (not config.active and not force):
            return

        log.info("▶  Агент #%d «%s» (%s)", config.id, config.supplier_name, config.source_type)

        config.last_run_at = datetime.now(timezone.utc).isoformat()
        config.last_status = "running"
        db.commit()

        uploaded_at = datetime.now(timezone.utc).isoformat()
        source = config.source_type

        # ── Кастомный скрипт ──────────────────────────────────────────────────
        if source == "custom_script":
            script = (config.script_name or "").strip()
            if not script:
                config.last_status  = "error"
                config.last_message = "Не указано имя скрипта (script_name)"
                db.commit()
                return

            script_path = Path(script)
            if not script_path.is_absolute():
                script_path = Path(__file__).parent / script_path

            if not script_path.exists():
                config.last_status  = "error"
                config.last_message = f"Скрипт не найден: {script_path}"
                db.commit()
                return

            log.info("   Запускаю скрипт: %s", script_path.name)
            config.last_status  = "running"
            config.last_message = f"Запущен скрипт {script_path.name}..."
            db.commit()
            db.close()  # освобождаем соединение до завершения скрипта

            try:
                result = subprocess.run(
                    [sys.executable, str(script_path), "--once"],
                    capture_output=True,
                    text=True,
                    timeout=600,          # максимум 10 минут на одну итерацию
                    cwd=str(Path(__file__).parent),
                )
                stdout = result.stdout.strip()[-400:] if result.stdout else ""
                stderr = result.stderr.strip()[-400:] if result.stderr else ""
                msg = stdout or stderr or "Скрипт завершён"

                # Обновляем статус в новом соединении
                db2 = SessionLocal()
                try:
                    cfg2 = db2.get(AgentConfig, agent_id)
                    if cfg2:
                        if result.returncode == 0:
                            cfg2.last_status  = "ok"
                            cfg2.last_message = msg
                            cfg2.fail_count   = 0
                        else:
                            cfg2.last_status  = "error"
                            cfg2.last_message = f"Код {result.returncode}: {stderr or stdout}"
                            cfg2.fail_count   = (cfg2.fail_count or 0) + 1
                        db2.commit()
                finally:
                    db2.close()

            except subprocess.TimeoutExpired:
                db2 = SessionLocal()
                try:
                    cfg2 = db2.get(AgentConfig, agent_id)
                    if cfg2:
                        cfg2.last_status  = "error"
                        cfg2.last_message = "Таймаут: скрипт выполнялся более 10 минут"
                        cfg2.fail_count   = (cfg2.fail_count or 0) + 1
                        db2.commit()
                finally:
                    db2.close()
            return

        file_bytes, filename = download_file(
            config.url,
            config.auth_type, config.auth_login,
            config.auth_pass, config.auth_token,
        )
        log.info("   Скачано: %.1f КБ (%s)", len(file_bytes) / 1024, filename)

        # ── Распаковываем ZIP ──────────────────────────────────────────────────
        if source == "url_zip" or filename.lower().endswith(".zip"):
            file_bytes, filename = extract_zip(file_bytes)
            log.info("   Извлечено из ZIP: %s", filename)

        # ── Парсим ────────────────────────────────────────────────────────────
        if source in ("url_excel", "url_csv", "url_zip"):
            records = parse_excel_csv(file_bytes, filename, config, uploaded_at)
        elif source == "url_yml":
            records = parse_yml(file_bytes, config, uploaded_at)
        elif source == "url_json":
            records = parse_json(file_bytes, config, uploaded_at)
        else:
            raise ValueError(f"Неизвестный тип источника: {source}")

        # ── Сохраняем в БД ────────────────────────────────────────────────────
        db.execute(delete(PriceItem).where(PriceItem.supplier == config.supplier_name))
        db.bulk_insert_mappings(PriceItem, records)

        config.last_status  = "ok"
        config.last_message = f"Импортировано {len(records):,} позиций"
        config.fail_count   = 0
        db.commit()

        log.info("   ✓ %s: %d позиций", config.supplier_name, len(records))

    except Exception as exc:
        log.error("   ✗ Агент #%d: %s", agent_id, exc)
        try:
            config = db.get(AgentConfig, agent_id)
            if config:
                config.last_status  = "error"
                config.last_message = str(exc)[:500]
                config.fail_count   = (config.fail_count or 0) + 1
                db.commit()
        except Exception:
            pass
    finally:
        db.close()


# ── Preview URL (используется API-эндпоинтом) ─────────────────────────────────

def preview_url(url: str, source_type: str,
                auth_type: str = "none", auth_login: str = "",
                auth_pass: str = "", auth_token: str = "") -> dict:
    """Скачивает файл и возвращает заголовки + автодетект колонок."""
    file_bytes, filename = download_file(url, auth_type, auth_login, auth_pass, auth_token)

    # ZIP
    if source_type == "url_zip" or filename.lower().endswith(".zip"):
        file_bytes, filename = extract_zip(file_bytes)

    if source_type in ("url_excel", "url_csv", "url_zip"):
        sheets_data = read_file(file_bytes, filename)
        sheets = []
        for sheet_name, df in sheets_data.items():
            columns  = df.columns.tolist()
            detected = autodetect_mapping(columns)
            sample   = df.head(3).fillna("").astype(str).to_dict(orient="records")
            sheets.append({
                "sheet": sheet_name, "columns": columns,
                "detected": detected, "sample": sample,
                "rows_total": len(df),
            })
        return {"ok": True, "sheets": sheets, "filename": filename}

    elif source_type == "url_yml":
        root = ET.fromstring(file_bytes)
        shop = root.find("shop")
        count = 0
        if shop is not None:
            offers = shop.find("offers")
            if offers is not None:
                count = len(offers.findall("offer"))
        return {"ok": True, "sheets": [], "yml_offers": count, "filename": filename}

    elif source_type == "url_json":
        data = json.loads(file_bytes.decode("utf-8-sig"))
        if isinstance(data, dict):
            for key in ("items", "products", "offers", "data", "results"):
                if key in data and isinstance(data[key], list):
                    data = data[key]
                    break
        columns  = list(data[0].keys()) if data and isinstance(data, list) else []
        detected = autodetect_mapping(columns)
        return {
            "ok": True,
            "sheets": [{"sheet": "", "columns": columns, "detected": detected,
                        "sample": [], "rows_total": len(data) if isinstance(data, list) else 0}],
            "filename": filename,
        }

    return {"ok": True, "sheets": [], "filename": filename}
