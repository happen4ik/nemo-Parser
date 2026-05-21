"""
Утилита управления пользователями системы Price Sandbox.
Запуск: python create_user.py

Команды:
  add     — добавить нового пользователя
  passwd  — изменить пароль
  delete  — удалить пользователя
  list    — список пользователей
"""
import json
import sys
from pathlib import Path

# Добавляем корень проекта в путь чтобы импортировать auth
sys.path.insert(0, str(Path(__file__).parent))
from auth import hash_password, load_users, save_users, USERS_FILE


def _get_password(prompt: str = "Пароль: ") -> str:
    """Ввод пароля со звёздочками — работает в CMD, PowerShell и любом терминале Windows."""
    if sys.platform == "win32":
        import msvcrt
        print(prompt, end="", flush=True)
        chars = []
        while True:
            ch = msvcrt.getwch()
            if ch in ("\r", "\n"):          # Enter
                print()
                break
            elif ch == "\x03":              # Ctrl+C
                print()
                raise KeyboardInterrupt
            elif ch in ("\x08", "\x7f"):    # Backspace
                if chars:
                    chars.pop()
                    print("\b \b", end="", flush=True)
            elif ch == "\x00" or ch == "\xe0":  # служебные коды (стрелки и т.п.)
                msvcrt.getwch()             # пропускаем второй байт
            else:
                chars.append(ch)
                print("*", end="", flush=True)
        return "".join(chars)
    else:
        import getpass
        return getpass.getpass(prompt)


def cmd_list():
    users = load_users()
    if not users:
        print("Пользователей нет. Создайте первого через команду 'add'.")
        return
    print(f"\n{'Email':<30} {'Имя':<25} {'Роль':<10} {'Статус'}")
    print("-" * 75)
    for username, data in users.items():
        display = data.get("display_name") or "—"
        r = data.get("role", "user")
        role    = {"superadmin": "👑 superadmin", "admin": "🔑 admin", "user": "   user"}.get(r, r)
        status  = data.get("status", "active")
        print(f"{username:<30} {display:<25} {role:<10} {status}")
    print()


def cmd_add():
    print("\n=== Добавить пользователя ===")
    users = load_users()

    while True:
        username = input("Email: ").strip().lower()
        if not username:
            print("Email не может быть пустым.")
            continue
        if "@" not in username or "." not in username.split("@")[-1]:
            print("Введите корректный email адрес.")
            continue
        if username in users:
            print(f"Пользователь «{username}» уже существует.")
            overwrite = input("Перезаписать? (y/n): ").strip().lower()
            if overwrite != "y":
                return
        break

    display_name = input("Имя (отображаемое): ").strip()

    while True:
        password = _get_password("Пароль: ")
        if len(password) < 4:
            print("Пароль слишком короткий (минимум 4 символа).")
            continue
        confirm = _get_password("Подтвердите пароль: ")
        if password != confirm:
            print("Пароли не совпадают.")
            continue
        break

    users[username] = {
        "password_hash": hash_password(password),
        "display_name":  display_name or username,
        "status":        "active",       # создан через консоль — сразу активен
        "role":          "superadmin",   # создан через консоль — супер-администратор
    }
    save_users(users)
    print(f"\n✓ Пользователь «{username}» создан.")
    print(f"  Файл: {USERS_FILE.resolve()}\n")


def cmd_passwd():
    print("\n=== Изменить пароль ===")
    users = load_users()
    if not users:
        print("Нет пользователей.")
        return

    username = input("Email: ").strip().lower()
    if username not in users:
        print(f"Email «{username}» не найден.")
        return

    while True:
        password = _get_password("Новый пароль: ")
        if len(password) < 4:
            print("Пароль слишком короткий (минимум 4 символа).")
            continue
        confirm = _get_password("Подтвердите пароль: ")
        if password != confirm:
            print("Пароли не совпадают.")
            continue
        break

    users[username]["password_hash"] = hash_password(password)
    save_users(users)
    print(f"\n✓ Пароль для «{username}» изменён.\n")


def cmd_delete():
    print("\n=== Удалить пользователя ===")
    users = load_users()
    if not users:
        print("Нет пользователей.")
        return

    username = input("Email: ").strip().lower()
    if username not in users:
        print(f"Email «{username}» не найден.")
        return

    confirm = input(f"Удалить «{username}»? (y/n): ").strip().lower()
    if confirm == "y":
        del users[username]
        save_users(users)
        print(f"\n✓ Пользователь «{username}» удалён.\n")
    else:
        print("Отменено.")


def cmd_role():
    print("\n=== Изменить роль пользователя ===")
    users = load_users()
    if not users:
        print("Нет пользователей.")
        return

    # Показываем список с текущими ролями
    print(f"\n{'Email':<30} {'Имя':<25} {'Роль'}")
    print("-" * 65)
    for u, d in users.items():
        role = d.get("role", "user")
        status = d.get("status", "active")
        role_label = {"superadmin": "👑 superadmin", "admin": "🔑 admin", "user": "   user"}.get(role, role)
        status_label = "" if status == "active" else f" [{status}]"
        print(f"{u:<30} {d.get('display_name', u):<25} {role_label}{status_label}")
    print()

    username = input("Email пользователя: ").strip().lower()
    if username not in users:
        print(f"Email «{username}» не найден.")
        return

    current = users[username].get("role", "user")
    print(f"Текущая роль: {current}")
    print("  1 — superadmin (супер-администратор)")
    print("  2 — admin      (администратор)")
    print("  3 — user       (обычный пользователь)")
    choice = input("Выберите роль (1/2/3): ").strip()

    if choice == "1":
        new_role = "superadmin"
    elif choice == "2":
        new_role = "admin"
    elif choice == "3":
        new_role = "user"
    else:
        print("Отменено.")
        return

    users[username]["role"] = new_role
    # Если пользователь pending — сразу активируем при повышении роли
    if new_role in ("admin", "superadmin") and users[username].get("status") == "pending":
        users[username]["status"] = "active"
        print(f"  (статус изменён с pending на active)")

    save_users(users)
    print(f"\n✓ Роль «{username}» изменена на «{new_role}».\n")


COMMANDS = {
    "add":    cmd_add,
    "passwd": cmd_passwd,
    "delete": cmd_delete,
    "role":   cmd_role,
    "list":   cmd_list,
}

MENU = """
╔══════════════════════════════════════╗
║   Price Sandbox — Управление юзерами ║
╠══════════════════════════════════════╣
║  add     — добавить пользователя     ║
║  passwd  — изменить пароль           ║
║  delete  — удалить пользователя      ║
║  role    — изменить роль             ║
║  list    — список пользователей      ║
║  exit    — выйти                     ║
╚══════════════════════════════════════╝
"""

def main():
    print(MENU)

    # Если передан аргумент — выполнить сразу
    if len(sys.argv) > 1:
        cmd = sys.argv[1].lower()
        if cmd in COMMANDS:
            COMMANDS[cmd]()
        else:
            print(f"Неизвестная команда: {cmd}")
            print("Доступные: " + ", ".join(COMMANDS))
        return

    # Интерактивное меню
    while True:
        try:
            cmd = input("Команда: ").strip().lower()
        except (KeyboardInterrupt, EOFError):
            print("\nВыход.")
            break

        if cmd in ("exit", "quit", "q"):
            break
        elif cmd in COMMANDS:
            COMMANDS[cmd]()
        elif cmd == "":
            print(MENU)
        else:
            print(f"Неизвестная команда. Введите one of: {', '.join(COMMANDS)} или exit")


if __name__ == "__main__":
    main()
