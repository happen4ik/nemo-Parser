"""
Агент загрузки прайсов из электронной почты.
Запуск: python auto_agent_email.py

Как работает:
  - Подключается к почте по IMAP каждые 60 минут
  - Ищет НЕПРОЧИТАННЫЕ письма с вложениями .xlsx / .xls / .csv
  - Определяет поставщика по email отправителя (см. SENDER_MAP ниже)
  - Импортирует прайс напрямую в БД (без HTTP API)
  - Помечает письмо как прочитанное после обработки
"""
import email
import imaplib
import json
import logging
import re
import ssl
import time
from datetime import datetime, timezone, timedelta
from email.header import decode_header
from pathlib import Path

# ═══════════════════════════════════════
#  КОНФИГУРАЦИЯ
# ═══════════════════════════════════════
IMAP_HOST     = "imap.yandex.ru"
IMAP_PORT     = 993
EMAIL_ADDR    = "v.popov@nemo.kz"
EMAIL_PASS    = "wiiorznswuwrbmge"
SKIP_FOLDERS  = {"Spam", "Trash", "Drafts", "Sent", "spam", "trash",
                 "Корзина", "Черновики", "Отправленные", "Спам"}
INTERVAL_MIN  = 60            # интервал проверки (минуты)

# Маппинг: часть email отправителя → имя поставщика
# Добавляйте сюда адреса по мере появления писем
SENDER_MAP = {
    # "example@supplier.com": "Название поставщика",
    # "price@lenovo.com":     "Lenovo",
    # "@al-style":            "Al-Style",
}
# ═══════════════════════════════════════

STATUS_FILE   = Path("data/agent_email_status.json")
LOG_FILE      = Path("logs/agent_email.log")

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
log = logging.getLogger("agent_email")

SUPPORTED_EXT = (".xlsx", ".xls", ".csv")


# ── Helpers ───────────────────────────────────────────────────────────────────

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



def decode_str(value: str) -> str:
    """Декодирует заголовки письма (RFC2047)."""
    parts = decode_header(value or "")
    result = []
    for part, enc in parts:
        if isinstance(part, bytes):
            result.append(part.decode(enc or "utf-8", errors="replace"))
        else:
            result.append(part)
    return "".join(result)


def guess_supplier(from_addr: str, subject: str) -> str:
    """Определяет имя поставщика по отправителю или теме письма."""
    from_lower = from_addr.lower()

    # Проверяем SENDER_MAP (приоритет)
    for pattern, name in SENDER_MAP.items():
        if pattern.lower() in from_lower:
            return name

    # Извлекаем display name из поля From: "Имя <email@domain.com>"
    display = ""
    if "<" in from_addr:
        display = from_addr.split("<")[0].strip().strip('"').strip()

    # Если display содержит " | " — берём последнюю часть
    # Пример: "Alina Pasechnikova | SDC" → "SDC"
    if " | " in display:
        display = display.split(" | ")[-1].strip()

    if display:
        return display

    # Берём домен отправителя
    try:
        domain = from_addr.split("@")[1].split(">")[0].strip()
        name = domain.split(".")[0]
        skip = {"mail", "smtp", "noreply", "no-reply", "info", "sales", "price", "prices"}
        if name.lower() in skip and len(domain.split(".")) > 1:
            name = domain.split(".")[1]
        return name.capitalize()
    except Exception:
        return "Email"


# ── Прямой импорт в БД (без HTTP API) ────────────────────────────────────────

def import_to_db(file_bytes: bytes, filename: str, supplier: str) -> int:
    """Читает файл через parsers, применяет автодетект и пишет напрямую в БД."""
    import sys
    import os
    # Добавляем папку проекта в путь, если запускаем из другого места
    project_dir = Path(__file__).parent
    if str(project_dir) not in sys.path:
        sys.path.insert(0, str(project_dir))
    os.chdir(project_dir)

    from parsers import read_file, autodetect_mapping, apply_mapping
    from database import SessionLocal
    from models import PriceItem
    from sqlalchemy import delete as sa_delete

    uploaded_at = datetime.now(timezone.utc).isoformat()

    sheets_data = read_file(file_bytes, filename)

    is_multi = len(sheets_data) > 1
    global_seen: set[str] = set()
    all_records: list[dict] = []

    for sheet_name, df in sheets_data.items():
        cols = list(df.columns)
        mapping = autodetect_mapping(cols)
        db_supplier = f"{supplier} / {sheet_name}" if is_multi and sheet_name else supplier

        records = apply_mapping(df, mapping, db_supplier, uploaded_at)

        # Дедупликация между листами
        if is_multi:
            unique = []
            for r in records:
                key = (r["article"].strip().lower() if r["article"]
                       else r["name"].strip().lower())
                if key and key not in global_seen:
                    global_seen.add(key)
                    unique.append(r)
                elif not key:
                    unique.append(r)
            records = unique

        all_records.extend(records)

    if not all_records:
        log.warning("  Нет позиций для импорта в файле %s", filename)
        return 0

    db = SessionLocal()
    try:
        # Удаляем старые данные поставщика
        base_supplier = supplier
        db.execute(
            sa_delete(PriceItem).where(
                PriceItem.supplier.like(f"{base_supplier}%")
            )
        )
        db.bulk_insert_mappings(PriceItem, all_records)
        db.commit()
    finally:
        db.close()

    return len(all_records)


# ── Core logic ────────────────────────────────────────────────────────────────

def list_folders(imap: imaplib.IMAP4_SSL) -> list[str]:
    """Возвращает список всех папок почтового ящика (кроме пропускаемых)."""
    _, folder_data = imap.list()
    folders = []
    for item in folder_data:
        if not item:
            continue
        line = item.decode("utf-8", errors="replace")

        m = re.search(r'"([^"]+)"\s*$', line)
        if m:
            name = m.group(1)
        else:
            m = re.search(r'"\S+"\s+(.+)$', line)
            if m:
                name = m.group(1).strip()
            else:
                continue

        name = name.strip()
        if not name:
            continue

        short_name = name.split("|")[-1].split("/")[-1].split("\\")[-1]
        if short_name in SKIP_FOLDERS:
            continue

        folders.append(name)
    return folders


def check_folder(imap: imaplib.IMAP4_SSL, folder: str) -> int:
    """Проверяет одну папку на непрочитанные письма с прайсами."""
    imported_count = 0
    try:
        status, _ = imap.select(f'"{folder}"')
        if status != "OK":
            return 0
    except Exception as e:
        log.warning("Не удалось открыть папку «%s»: %s", folder, e)
        return 0

    # Только непрочитанные письма
    _, data = imap.search(None, "UNSEEN")
    uids = data[0].split()
    if not uids:
        return 0

    log.info("Папка «%s»: %d непрочитанных", folder, len(uids))

    for uid in uids:
        try:
            _, msg_data = imap.fetch(uid, "(RFC822)")
            raw = msg_data[0][1]
            msg = email.message_from_bytes(raw)

            subject  = decode_str(msg.get("Subject", ""))
            from_raw = decode_str(msg.get("From", ""))
            log.info("  Письмо от: %s | Тема: %s", from_raw, subject)

            # Ищем вложения с нужными расширениями
            attachments = []
            for part in msg.walk():
                if part.get_content_disposition() not in ("attachment", "inline"):
                    continue
                filename = decode_str(part.get_filename() or "")
                if not filename:
                    continue
                if not any(filename.lower().endswith(ext) for ext in SUPPORTED_EXT):
                    log.info("    Пропускаю вложение (не прайс): %s", filename)
                    continue
                attachments.append((filename, part.get_payload(decode=True)))

            if not attachments:
                log.info("    Нет подходящих вложений — пропускаю")
                # Помечаем прочитанным чтобы не проверять повторно
                imap.store(uid, "+FLAGS", "\\Seen")
                continue

            supplier = guess_supplier(from_raw, subject)
            log.info("    Поставщик: %s | Вложений: %d", supplier, len(attachments))

            for filename, file_bytes in attachments:
                try:
                    imported = import_to_db(file_bytes, filename, supplier)
                    log.info("    ✓ %s → импортировано %d позиций", filename, imported)
                    imported_count += 1
                except Exception as e:
                    log.error("    ✗ %s → ошибка: %s", filename, e)

            # Помечаем как прочитанное
            imap.store(uid, "+FLAGS", "\\Seen")

        except Exception as e:
            log.error("  Ошибка письма %s: %s", uid.decode(), e)

    return imported_count


def check_mail() -> int:
    """Проверяет все папки на непрочитанные письма с прайсами."""
    total = 0

    ctx = ssl.create_default_context()
    with imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT, ssl_context=ctx) as imap:
        imap.login(EMAIL_ADDR, EMAIL_PASS)

        folders = list_folders(imap)
        log.info("Найдено папок: %d (%s)", len(folders), ", ".join(folders))

        for folder in folders:
            total += check_folder(imap, folder)

    if total == 0:
        log.info("Новых прайсов нет")
    return total


# ── Main loop ─────────────────────────────────────────────────────────────────

def main():
    interval_sec = INTERVAL_MIN * 60
    log.info("=" * 55)
    log.info("Агент Email запущен")
    log.info("Почта: %s | Сервер: %s", EMAIL_ADDR, IMAP_HOST)
    log.info("Интервал: %d мин", INTERVAL_MIN)
    log.info("=" * 55)

    while True:
        next_run = datetime.now(timezone.utc) + timedelta(seconds=interval_sec)
        write_status("running", "Проверка почты...", next_run)

        try:
            count = check_mail()
            msg = f"Обработано писем: {count}" if count else "Новых прайсов нет"
            log.info(msg)
            write_status("ok", msg, next_run)
        except Exception as e:
            log.error("Ошибка: %s", e)
            write_status("error", str(e), next_run)

        log.info("Следующая проверка через %d мин. (%s)",
                 INTERVAL_MIN, next_run.strftime("%H:%M:%S"))
        time.sleep(interval_sec)


if __name__ == "__main__":
    import sys as _sys
    if "--once" in _sys.argv:
        try:
            count = check_mail()
            msg = f"Обработано писем с прайсами: {count}" if count else "Новых прайсов нет"
            log.info(msg)
            print(msg)
        except Exception as e:
            log.error("Ошибка: %s", e)
            print(f"Ошибка: {e}", file=_sys.stderr)
            _sys.exit(1)
    else:
        main()
