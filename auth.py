"""
Модуль аутентификации.
Пользователи хранятся в data/users.json.

Иерархия ролей:
  superadmin — может всё: одобрять заявки, менять роли любых пользователей
  admin      — может одобрять/отклонять заявки на регистрацию
  user       — обычный пользователь без прав управления
"""
import hashlib
import json
import logging
import secrets
import time
from pathlib import Path

USERS_FILE  = Path("data/users.json")
SESSION_TTL = 10 * 365 * 24 * 3600   # ~10 лет — выход только по кнопке

# Статусы
STATUS_ACTIVE  = "active"
STATUS_PENDING = "pending"

# Роли (по убыванию привилегий)
ROLE_SUPERADMIN = "superadmin"
ROLE_ADMIN      = "admin"
ROLE_USER       = "user"

ROLE_LABELS = {
    ROLE_SUPERADMIN: "Супер-админ",
    ROLE_ADMIN:      "Администратор",
    ROLE_USER:       "Пользователь",
}

_SESSIONS: dict[str, dict] = {}
log = logging.getLogger("auth")


# ── Пароли ────────────────────────────────────────────────────────────────────

def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    h = hashlib.sha256(f"{salt}{password}".encode("utf-8")).hexdigest()
    return f"{salt}:{h}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, h = stored.split(":", 1)
        return hashlib.sha256(f"{salt}{password}".encode("utf-8")).hexdigest() == h
    except Exception:
        return False


# ── Пользователи ──────────────────────────────────────────────────────────────

def load_users() -> dict:
    if USERS_FILE.exists():
        try:
            return json.loads(USERS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_users(users: dict):
    Path("data").mkdir(exist_ok=True)
    USERS_FILE.write_text(
        json.dumps(users, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _get_status(user: dict) -> str:
    return user.get("status", STATUS_ACTIVE)


def get_role(username: str) -> str:
    users = load_users()
    return users.get(username, {}).get("role", ROLE_USER)


def is_admin(username: str) -> bool:
    """True для admin и superadmin."""
    return get_role(username) in (ROLE_ADMIN, ROLE_SUPERADMIN)


def is_superadmin(username: str) -> bool:
    """True только для superadmin."""
    return get_role(username) == ROLE_SUPERADMIN


def set_role(username: str, new_role: str) -> bool:
    """Меняет роль пользователя. Возвращает False если пользователь не найден."""
    if new_role not in (ROLE_SUPERADMIN, ROLE_ADMIN, ROLE_USER):
        return False
    users = load_users()
    if username not in users:
        return False
    users[username]["role"] = new_role
    save_users(users)
    log.info("Роль «%s» изменена на «%s»", username, new_role)
    return True


def authenticate(username: str, password: str) -> tuple[bool, str]:
    users = load_users()
    user  = users.get(username)
    if not user:
        return False, "wrong"
    if not verify_password(password, user["password_hash"]):
        return False, "wrong"
    if _get_status(user) == STATUS_PENDING:
        return False, "pending"
    return True, "ok"


def register_user(username: str, display_name: str, password: str) -> tuple[bool, str]:
    users = load_users()
    if username in users:
        return False, "exists"

    users[username] = {
        "password_hash": hash_password(password),
        "display_name":  display_name or username,
        "status":        STATUS_PENDING,
        "role":          ROLE_USER,
    }
    save_users(users)

    log.warning("=" * 55)
    log.warning("  НОВАЯ ЗАЯВКА НА РЕГИСТРАЦИЮ")
    log.warning("  Email: %s", username)
    log.warning("  Имя:   %s", display_name or username)
    log.warning("  Войдите в Настройки → Пользователи для одобрения")
    log.warning("=" * 55)

    return True, "ok"


def approve_user(username: str) -> bool:
    users = load_users()
    if username not in users:
        return False
    users[username]["status"] = STATUS_ACTIVE
    save_users(users)
    log.info("Пользователь «%s» одобрен", username)
    return True


def reject_user(username: str) -> bool:
    users = load_users()
    if username not in users:
        return False
    del users[username]
    save_users(users)
    log.info("Заявка «%s» отклонена и удалена", username)
    return True


def get_pending_users() -> list[dict]:
    users = load_users()
    return [
        {"username": u, "display_name": d.get("display_name", u)}
        for u, d in users.items()
        if _get_status(d) == STATUS_PENDING
    ]


def get_all_users() -> list[dict]:
    users = load_users()
    return [
        {
            "username":     u,
            "display_name": d.get("display_name", u),
            "status":       _get_status(d),
            "role":         d.get("role", ROLE_USER),
        }
        for u, d in users.items()
    ]


def get_display_name(username: str) -> str:
    return load_users().get(username, {}).get("display_name") or username


# ── Сессии ────────────────────────────────────────────────────────────────────

def create_session(username: str) -> str:
    token = secrets.token_urlsafe(32)
    _SESSIONS[token] = {"username": username, "expires": time.time() + SESSION_TTL}
    return token


def get_session_user(token: str) -> str | None:
    session = _SESSIONS.get(token)
    if not session:
        return None
    if time.time() > session["expires"]:
        del _SESSIONS[token]
        return None
    return session["username"]


def delete_session(token: str):
    _SESSIONS.pop(token, None)
