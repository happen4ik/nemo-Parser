"""
Фоновый IMAP-поллинг.
Проверяет почту для каждого пользователя у кого настроен email_settings.
Новые письма сохраняет в таблицу email_notifications.
"""
import imaplib
import email
import logging
import threading
import time
from datetime import datetime, timezone
from email.header import decode_header as _decode_header

from database import SessionLocal
from models import EmailNotification, UserEmailSettings

log = logging.getLogger("email_checker")

POLL_INTERVAL = 60  # секунд между проверками


# ── Декодирование заголовков письма ──────────────────────────────────────────

def _decode(value: str | bytes | None) -> str:
    if value is None:
        return ""
    parts = _decode_header(value) if isinstance(value, str) else _decode_header(value.decode("utf-8", errors="replace"))
    result = []
    for part, enc in parts:
        if isinstance(part, bytes):
            result.append(part.decode(enc or "utf-8", errors="replace"))
        else:
            result.append(str(part))
    return " ".join(result).strip()


# ── Проверка одного аккаунта ──────────────────────────────────────────────────

def _check_account(settings: UserEmailSettings):
    db = SessionLocal()
    try:
        last_uid = int(settings.last_uid or "0")

        mail = imaplib.IMAP4_SSL(settings.imap_host, settings.imap_port)
        mail.login(settings.email_addr, settings.app_password)
        mail.select("INBOX")

        # Ищем все письма после last_uid
        status, data = mail.uid("search", None, "ALL")
        if status != "OK" or not data[0]:
            mail.logout()
            return

        all_uids = data[0].split()
        # Фильтруем только новые (uid > last_uid)
        new_uids = [u for u in all_uids if int(u) > last_uid]

        if not new_uids:
            mail.logout()
            return

        log.info("📬 %s: %d новых писем", settings.email_addr, len(new_uids))

        for uid_bytes in new_uids[-50:]:  # максимум 50 за раз
            uid_str = uid_bytes.decode()
            uid_int = int(uid_str)

            # Проверяем нет ли уже в БД
            exists = db.query(EmailNotification).filter_by(
                username=settings.username,
                msg_uid=uid_str,
            ).first()
            if exists:
                continue

            # Читаем заголовки
            status2, msg_data = mail.uid("fetch", uid_bytes, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
            if status2 != "OK" or not msg_data or not msg_data[0]:
                continue

            raw = msg_data[0][1] if isinstance(msg_data[0], tuple) else None
            if not raw:
                continue

            msg = email.message_from_bytes(raw)
            from_addr = _decode(msg.get("From", ""))
            subject   = _decode(msg.get("Subject", "(без темы)"))
            date_str  = msg.get("Date", "")

            # Парсим дату
            try:
                from email.utils import parsedate_to_datetime
                received_at = parsedate_to_datetime(date_str).astimezone(timezone.utc).isoformat()
            except Exception:
                received_at = datetime.now(timezone.utc).isoformat()

            db.add(EmailNotification(
                username    = settings.username,
                msg_uid     = uid_str,
                from_addr   = from_addr[:500],
                subject     = subject[:500],
                received_at = received_at,
                is_read     = 0,
            ))

            if uid_int > last_uid:
                last_uid = uid_int

        db.commit()

        # Обновляем last_uid
        if last_uid > int(settings.last_uid or "0"):
            s = db.get(UserEmailSettings, settings.username)
            if s:
                s.last_uid = str(last_uid)
                db.commit()

        mail.logout()

    except imaplib.IMAP4.error as e:
        log.error("IMAP ошибка (%s): %s", settings.email_addr, e)
    except Exception as e:
        log.error("Ошибка проверки почты (%s): %s", settings.email_addr, e)
    finally:
        db.close()


# ── Основной цикл ────────────────────────────────────────────────────────────

def _poll_loop():
    log.info("Email-поллинг запущен (интервал %d сек)", POLL_INTERVAL)
    while True:
        db = SessionLocal()
        try:
            settings_list = db.query(UserEmailSettings).filter_by(enabled=1).all()
        finally:
            db.close()

        for s in settings_list:
            try:
                _check_account(s)
            except Exception as e:
                log.error("Ошибка для %s: %s", s.username, e)

        time.sleep(POLL_INTERVAL)


def start_email_poller():
    """Запускает фоновый поток. Вызывать один раз при старте приложения."""
    t = threading.Thread(target=_poll_loop, daemon=True, name="email-poller")
    t.start()
    return t
