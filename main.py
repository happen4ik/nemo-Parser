import io
import json
from datetime import datetime, timezone

import pandas as pd
from fastapi import FastAPI, Depends, File, Form, HTTPException, UploadFile, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import delete, func
from sqlalchemy.orm import Session
from starlette.middleware.base import BaseHTTPMiddleware

import auth
from database import get_db, init_db
from models import PriceItem, SupplierMapping, SupplierSettings, AgentConfig, EmailNotification, UserEmailSettings
from parsers import apply_mapping, autodetect_mapping, read_file

app = FastAPI(title="Price Sandbox")


def _dedup_price_items():
    """Удаляет дубли артикулов от одного базового поставщика. Запускается при старте."""
    import logging as _log
    from sqlalchemy import text as _text
    from database import SessionLocal as _SL
    log = _log.getLogger("dedup")
    db = _SL()
    try:
        rows = db.execute(
            _text("SELECT id, LOWER(TRIM(article)), supplier FROM price_items WHERE article != ''")
        ).fetchall()

        from collections import defaultdict
        groups = defaultdict(list)
        for id_, art, sup in rows:
            base = sup.split(" / ")[0].lower().strip()
            groups[(base, art)].append(id_)

        to_delete = []
        for ids in groups.values():
            if len(ids) > 1:
                to_delete.extend(sorted(ids)[1:])

        if to_delete:
            db.execute(_text(f"DELETE FROM price_items WHERE id IN ({','.join(map(str, to_delete))})"))
            db.commit()
            log.info("Дедупликация: удалено %d дублей", len(to_delete))
    except Exception as e:
        log.error("Ошибка дедупликации: %s", e)
    finally:
        db.close()


@app.on_event("startup")
def on_startup():
    """Выполняется при старте сервера (в т.ч. через uvicorn --reload)."""
    init_db()
    _dedup_price_items()

    # Настройка email для v.popov@nemo.kz (если ещё нет)
    from database import SessionLocal as _SL
    _db = _SL()
    try:
        _s = _db.get(UserEmailSettings, "v.popov@nemo.kz")
        if not _s:
            _db.add(UserEmailSettings(
                username     = "v.popov@nemo.kz",
                imap_host    = "imap.yandex.ru",
                imap_port    = 993,
                email_addr   = "v.popov@nemo.kz",
                app_password = "wiiorznswuwrbmge",
                enabled      = 1,
                last_uid     = "0",
            ))
            _db.commit()
    finally:
        _db.close()

    # Запускаем IMAP-поллинг в фоне
    from email_checker import start_email_poller
    start_email_poller()


# ── Auth middleware ───────────────────────────────────────────────────────────

# Пути доступные без авторизации
_PUBLIC = {"/login", "/api/login", "/register", "/api/register",
           "/api/import-direct", "/api/run-agent"}
_PUBLIC_PREFIXES = ("/style.css", "/app.js", "/favicon")

class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path

        # Публичные маршруты
        if path in _PUBLIC or any(path.startswith(p) for p in _PUBLIC_PREFIXES):
            return await call_next(request)

        # Проверяем сессию
        token = request.cookies.get("session")
        user = auth.get_session_user(token) if token else None

        if not user:
            if path.startswith("/api/"):
                return JSONResponse({"detail": "Unauthorized"}, status_code=401)
            return RedirectResponse("/login", status_code=302)

        return await call_next(request)

app.add_middleware(AuthMiddleware)


# ── Login / Logout ────────────────────────────────────────────────────────────

@app.get("/login", response_class=HTMLResponse)
def login_page():
    from pathlib import Path as _P
    return HTMLResponse(_P("static/login.html").read_text(encoding="utf-8"))


@app.post("/api/login")
async def api_login(request: Request):
    form = await request.form()
    username = str(form.get("username", "")).strip()
    password = str(form.get("password", ""))

    ok, reason = auth.authenticate(username, password)

    if reason == "pending":
        return RedirectResponse("/login?error=pending", status_code=303)
    if not ok:
        return RedirectResponse("/login?error=1", status_code=303)

    token = auth.create_session(username)
    resp = RedirectResponse("/", status_code=303)
    resp.set_cookie(
        key="session",
        value=token,
        httponly=True,
        max_age=auth.SESSION_TTL,
        samesite="lax",
    )
    return resp


@app.get("/api/logout")
def api_logout(request: Request):
    token = request.cookies.get("session")
    if token:
        auth.delete_session(token)
    resp = RedirectResponse("/login", status_code=302)
    resp.delete_cookie("session")
    return resp


@app.get("/api/me")
def api_me(request: Request):
    token = request.cookies.get("session")
    username = auth.get_session_user(token) if token else None
    if not username:
        raise HTTPException(401, "Unauthorized")
    return {
        "username":     username,
        "display_name": auth.get_display_name(username),
        "role":         auth.get_role(username),
        "is_admin":     auth.is_admin(username),
        "is_superadmin": auth.is_superadmin(username),
    }


def _require_admin(request: Request) -> str:
    """Доступ для admin и superadmin. Возвращает username."""
    token = request.cookies.get("session")
    username = auth.get_session_user(token) if token else None
    if not username or not auth.is_admin(username):
        raise HTTPException(403, "Доступ только для администраторов")
    return username


def _require_superadmin(request: Request) -> str:
    """Доступ только для superadmin. Возвращает username."""
    token = request.cookies.get("session")
    username = auth.get_session_user(token) if token else None
    if not username or not auth.is_superadmin(username):
        raise HTTPException(403, "Доступ только для супер-администраторов")
    return username


# ── Register ──────────────────────────────────────────────────────────────────

@app.get("/register", response_class=HTMLResponse)
def register_page():
    from pathlib import Path as _P
    return HTMLResponse(_P("static/register.html").read_text(encoding="utf-8"))


@app.post("/api/register")
async def api_register(request: Request):
    import re as _re
    form = await request.form()
    username     = str(form.get("username", "")).strip().lower()
    display_name = str(form.get("display_name", "")).strip()
    password     = str(form.get("password", ""))
    confirm      = str(form.get("confirm", ""))

    if not username or not display_name or not password:
        return RedirectResponse("/register?error=empty", status_code=303)
    if not _re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", username):
        return RedirectResponse("/register?error=email", status_code=303)
    if len(password) < 4:
        return RedirectResponse("/register?error=short", status_code=303)
    if password != confirm:
        return RedirectResponse("/register?error=mismatch", status_code=303)

    ok, reason = auth.register_user(username, display_name, password)
    if reason == "exists":
        return RedirectResponse("/register?error=exists", status_code=303)

    return RedirectResponse("/login?registered=1", status_code=303)


# ── Users management (admin) ──────────────────────────────────────────────────

@app.get("/api/users")
def get_users(request: Request):
    _require_admin(request)
    return auth.get_all_users()


@app.get("/api/users/pending")
def get_pending(request: Request):
    _require_admin(request)
    return auth.get_pending_users()


@app.post("/api/users/{username}/approve")
def approve_user(username: str, request: Request):
    _require_admin(request)
    if not auth.approve_user(username):
        raise HTTPException(404, "Пользователь не найден")
    return {"approved": username}


@app.post("/api/users/{username}/reject")
def reject_user(username: str, request: Request):
    _require_admin(request)
    if not auth.reject_user(username):
        raise HTTPException(404, "Пользователь не найден")
    return {"rejected": username}


@app.post("/api/users/{username}/role")
def change_role(username: str, body: dict, request: Request):
    actor = _require_superadmin(request)
    new_role = body.get("role", "")
    if new_role not in ("superadmin", "admin", "user"):
        raise HTTPException(400, "Недопустимая роль")
    if username == actor and new_role != "superadmin":
        raise HTTPException(400, "Нельзя понизить собственную роль")
    if not auth.set_role(username, new_role):
        raise HTTPException(404, "Пользователь не найден")
    return {"username": username, "role": new_role}


# ── Startup ───────────────────────────────────────────────────────────────────

@app.on_event("startup")
def on_startup():
    init_db()


def _supplier_key(supplier: str, sheet: str) -> str:
    """Key used to store mapping per supplier+sheet."""
    return f"{supplier}::{sheet}" if sheet else supplier


# ── Upload: preview ──────────────────────────────────────────────────────────

@app.post("/api/upload/preview")
async def upload_preview(
    file: UploadFile = File(...),
    supplier: str = Form(...),
    db: Session = Depends(get_db),
):
    raw = await file.read()
    try:
        sheets_data = read_file(raw, file.filename)
    except Exception as e:
        raise HTTPException(400, str(e))

    result = []
    for sheet_name, df in sheets_data.items():
        columns = df.columns.tolist()
        detected = autodetect_mapping(columns)

        key = _supplier_key(supplier, sheet_name)
        saved = db.get(SupplierMapping, key)
        if saved:
            detected = {
                "name": saved.col_name or detected["name"],
                "article": saved.col_article or detected["article"],
                "price": saved.col_price or detected["price"],
                "retail_price": (saved.col_retail_price or "") if saved.col_retail_price is not None else detected.get("retail_price", ""),
                "quantity": saved.col_quantity or detected["quantity"],
            }

        sample = df.head(5).fillna("").astype(str).to_dict(orient="records")
        result.append({
            "sheet": sheet_name,
            "columns": columns,
            "detected": detected,
            "sample": sample,
            "rows_total": len(df),
        })

    return {"sheets": result}


# ── Upload: import ───────────────────────────────────────────────────────────

@app.post("/api/upload/import")
async def upload_import(
    file: UploadFile = File(...),
    supplier: str = Form(...),
    mappings_json: str = Form(...),  # JSON: [{sheet, col_name, col_article, col_price, col_retail_price, col_quantity}]
    db: Session = Depends(get_db),
):
    raw = await file.read()
    try:
        sheets_data = read_file(raw, file.filename)
    except Exception as e:
        raise HTTPException(400, str(e))

    try:
        mappings = json.loads(mappings_json)
    except Exception:
        raise HTTPException(400, "Некорректный формат mappings_json")

    uploaded_at = datetime.now(timezone.utc).isoformat()
    total_imported = 0
    supplier_names = []
    diagnostics = []

    # Глобальный реестр артикулов/наименований для дедупликации между листами
    global_seen: set[str] = set()

    for m in mappings:
        sheet_name = m.get("sheet", "")
        df = sheets_data.get(sheet_name)
        if df is None:
            continue

        mapping = {
            "name": m.get("col_name", ""),
            "article": m.get("col_article", ""),
            "price": m.get("col_price", ""),
            "retail_price": m.get("col_retail_price", ""),
            "quantity": m.get("col_quantity", ""),
        }

        # supplier name in DB: "Lenovo / NB" for multi-sheet, "Lenovo" for single/CSV
        is_multi = len(sheets_data) > 1
        db_supplier = f"{supplier} / {sheet_name}" if is_multi and sheet_name else supplier

        rows_in_file = len(df)
        records = apply_mapping(df, mapping, db_supplier, uploaded_at)

        # Дедупликация между листами: убираем артикулы уже встреченные на других листах
        if is_multi:
            unique_records = []
            for r in records:
                key = (r["article"].strip().lower() if r["article"]
                       else r["name"].strip().lower())
                if key and key not in global_seen:
                    global_seen.add(key)
                    unique_records.append(r)
                elif not key:
                    unique_records.append(r)
            records = unique_records

        db.execute(delete(PriceItem).where(PriceItem.supplier == db_supplier))
        db.bulk_insert_mappings(PriceItem, records)

        # save mapping
        key = _supplier_key(supplier, sheet_name)
        saved = db.get(SupplierMapping, key)
        if saved:
            saved.col_name = mapping["name"]
            saved.col_article = mapping["article"]
            saved.col_price = mapping["price"]
            saved.col_retail_price = mapping["retail_price"]
            saved.col_quantity = mapping["quantity"]
        else:
            db.add(SupplierMapping(
                supplier=key,
                col_name=mapping["name"],
                col_article=mapping["article"],
                col_price=mapping["price"],
                col_retail_price=mapping["retail_price"],
                col_quantity=mapping["quantity"],
            ))

        total_imported += len(records)
        supplier_names.append(db_supplier)
        diagnostics.append({
            "sheet": sheet_name,
            "rows_in_file": rows_in_file,
            "rows_imported": len(records),
            "mapping": mapping,
        })

    db.commit()
    return {"imported": total_imported, "suppliers": supplier_names, "diagnostics": diagnostics}


# ── Items list ───────────────────────────────────────────────────────────────

@app.get("/api/items")
def get_items(
    search: str = "",
    suppliers: str = "",
    sort_by: str = "name",
    sort_dir: str = "asc",
    page: int = 1,
    page_size: int = 100,
    db: Session = Depends(get_db),
):
    q = db.query(PriceItem)

    if search:
        for word in search.split():
            w = word.casefold()
            like = f"%{w}%"
            q = q.filter(
                func.py_lower(PriceItem.article).like(like) |
                func.py_lower(PriceItem.name).like(like)
            )

    if suppliers:
        supplier_list = [s.strip() for s in suppliers.split(",") if s.strip()]
        if supplier_list:
            q = q.filter(PriceItem.supplier.in_(supplier_list))

    sort_col_map = {
        "name": PriceItem.name,
        "supplier": PriceItem.supplier,
        "article": PriceItem.article,
        "price": PriceItem.price,
        "retail_price": PriceItem.retail_price,
        "quantity": PriceItem.quantity,
    }
    col = sort_col_map.get(sort_by, PriceItem.name)
    q = q.order_by(col.asc() if sort_dir == "asc" else col.desc())

    total = q.count()
    total_all = db.query(PriceItem).count()
    items = q.offset((page - 1) * page_size).limit(page_size).all()

    return {
        "total": total,
        "total_all": total_all,
        "page": page,
        "page_size": page_size,
        "items": [
            {
                "id": i.id,
                "supplier": i.supplier,
                "name": i.name,
                "article": i.article,
                "price": i.price,
                "retail_price": i.retail_price,
                "quantity": i.quantity,
                "currency": i.currency,
            }
            for i in items
        ],
    }


# ── Suppliers list ───────────────────────────────────────────────────────────

@app.get("/api/suppliers")
def get_suppliers(db: Session = Depends(get_db)):
    rows = (
        db.query(PriceItem.supplier, func.count(PriceItem.id).label("cnt"))
        .group_by(PriceItem.supplier)
        .order_by(PriceItem.supplier)
        .all()
    )
    return [{"name": r.supplier, "count": r.cnt} for r in rows]


# ── Price comparison ─────────────────────────────────────────────────────────

@app.get("/api/compare")
def compare(article: str = "", db: Session = Depends(get_db)):
    if not article:
        return []
    like = f"%{article.casefold()}%"
    rows = (
        db.query(PriceItem)
        .filter(func.py_lower(PriceItem.article).like(like))
        .order_by(PriceItem.price.asc().nulls_last())
        .all()
    )
    return [
        {
            "supplier": r.supplier,
            "name": r.name,
            "article": r.article,
            "price": r.price,
            "retail_price": r.retail_price,
            "quantity": r.quantity,
            "currency": r.currency,
        }
        for r in rows
    ]


# ── Export Excel ─────────────────────────────────────────────────────────────

@app.get("/api/export")
def export_excel(
    search: str = "",
    suppliers: str = "",
    sort_by: str = "name",
    sort_dir: str = "asc",
    db: Session = Depends(get_db),
):
    q = db.query(PriceItem)

    if search:
        for word in search.split():
            w = word.casefold()
            like = f"%{w}%"
            q = q.filter(
                func.py_lower(PriceItem.article).like(like) |
                func.py_lower(PriceItem.name).like(like)
            )

    if suppliers:
        supplier_list = [s.strip() for s in suppliers.split(",") if s.strip()]
        if supplier_list:
            q = q.filter(PriceItem.supplier.in_(supplier_list))

    sort_col_map = {
        "name": PriceItem.name,
        "supplier": PriceItem.supplier,
        "article": PriceItem.article,
        "price": PriceItem.price,
        "quantity": PriceItem.quantity,
    }
    col = sort_col_map.get(sort_by, PriceItem.name)
    q = q.order_by(col.asc() if sort_dir == "asc" else col.desc())

    rows = q.all()
    data = [
        {
            "Поставщик": r.supplier,
            "Наименование": r.name,
            "Артикул": r.article,
            "Цена": r.price,
            "РРЦ": r.retail_price,
            "Количество": r.quantity,
        }
        for r in rows
    ]

    df = pd.DataFrame(data)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Прайсы")
    buf.seek(0)

    filename = f"prices_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ── Delete supplier ──────────────────────────────────────────────────────────

@app.delete("/api/suppliers/{supplier_name:path}")
def delete_supplier(supplier_name: str, db: Session = Depends(get_db)):
    db.execute(delete(PriceItem).where(PriceItem.supplier == supplier_name))
    saved = db.get(SupplierMapping, supplier_name)
    if saved:
        db.delete(saved)
    db.commit()
    return {"deleted": supplier_name}


# ── Rename supplier ───────────────────────────────────────────────────────────

class RenameBody(BaseModel):
    new_name: str

@app.post("/api/suppliers/{supplier_name:path}/rename")
def rename_supplier(supplier_name: str, body: RenameBody, db: Session = Depends(get_db)):
    new_name = body.new_name.strip()
    if not new_name:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Новое имя не может быть пустым")
    if new_name == supplier_name:
        return {"renamed": False, "supplier": new_name}

    # Переименовываем все записи прайса
    db.execute(
        PriceItem.__table__.update()
        .where(PriceItem.supplier == supplier_name)
        .values(supplier=new_name)
    )

    # Обновляем маппинг колонок (PK меняется — удаляем старый, создаём новый)
    old_mapping = db.get(SupplierMapping, supplier_name)
    if old_mapping:
        new_mapping = db.get(SupplierMapping, new_name)
        if not new_mapping:
            new_mapping = SupplierMapping(
                supplier=new_name,
                col_name=old_mapping.col_name,
                col_article=old_mapping.col_article,
                col_price=old_mapping.col_price,
                col_retail_price=old_mapping.col_retail_price,
                col_quantity=old_mapping.col_quantity,
            )
            db.add(new_mapping)
        db.delete(old_mapping)

    # Обновляем настройки наценки
    old_settings = db.get(SupplierSettings, supplier_name)
    if old_settings:
        new_settings = db.get(SupplierSettings, new_name)
        if not new_settings:
            new_settings = SupplierSettings(
                supplier=new_name,
                markup_percent=old_settings.markup_percent,
            )
            db.add(new_settings)
        db.delete(old_settings)

    db.commit()
    return {"renamed": True, "old": supplier_name, "supplier": new_name}


# ── Direct JSON import (used by auto_agent for YML feeds) ────────────────────

class DirectItem(BaseModel):
    article: str = ""
    name: str = ""
    price: float | None = None
    retail_price: float | None = None
    quantity: float | None = None
    currency: str | None = None

class DirectImportBody(BaseModel):
    supplier: str
    items: list[DirectItem]

@app.post("/api/import-direct")
def import_direct(body: DirectImportBody, db: Session = Depends(get_db)):
    uploaded_at = datetime.now(timezone.utc).isoformat()
    records = [
        {
            "supplier": body.supplier,
            "article":  it.article,
            "name":     it.name,
            "price":    it.price,
            "retail_price": it.retail_price,
            "quantity": it.quantity,
            "currency": it.currency,
            "uploaded_at": uploaded_at,
        }
        for it in body.items
        if it.article or it.name
    ]
    db.execute(delete(PriceItem).where(PriceItem.supplier == body.supplier))
    db.bulk_insert_mappings(PriceItem, records)
    db.commit()
    return {"imported": len(records), "supplier": body.supplier}


# ── Supplier settings ────────────────────────────────────────────────────────

@app.get("/api/settings")
def get_settings(db: Session = Depends(get_db)):
    """Return list of {supplier, markup_percent, col_name, col_article, col_price, col_retail_price, col_quantity}"""
    # Все поставщики из прайсов (включая загруженных агентами)
    all_suppliers = [
        r.supplier for r in
        db.query(PriceItem.supplier).distinct().order_by(PriceItem.supplier).all()
    ]

    mappings_map = {m.supplier: m for m in db.query(SupplierMapping).all()}
    settings_map = {s.supplier: s for s in db.query(SupplierSettings).all()}

    result = []
    for supplier in all_suppliers:
        m = mappings_map.get(supplier)
        s = settings_map.get(supplier)
        result.append({
            "supplier": supplier,
            "markup_percent": s.markup_percent if s else None,
            "col_name":         m.col_name         if m else "",
            "col_article":      m.col_article       if m else "",
            "col_price":        m.col_price         if m else "",
            "col_retail_price": m.col_retail_price  if m else "",
            "col_quantity":     m.col_quantity      if m else "",
        })
    return result


@app.post("/api/settings/{supplier_name:path}")
def save_settings(supplier_name: str, body: dict, db: Session = Depends(get_db)):
    """Save markup_percent for supplier"""
    markup_percent = body.get("markup_percent")
    existing = db.get(SupplierSettings, supplier_name)
    if existing:
        existing.markup_percent = markup_percent
    else:
        db.add(SupplierSettings(supplier=supplier_name, markup_percent=markup_percent))
    db.commit()
    return {"supplier": supplier_name, "markup_percent": markup_percent}


# ── Agent status ─────────────────────────────────────────────────────────────

@app.get("/api/agent/status")
def agent_status():
    import pathlib, json as _json
    f = pathlib.Path("data/agent_status.json")
    if not f.exists():
        return {"last_status": "never"}
    try:
        return _json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return {"last_status": "error", "last_message": "Не удалось прочитать статус"}


@app.get("/api/agent/status/{agent_id}")
def agent_status_by_id(agent_id: str):
    import pathlib, json as _json, re
    # allow only safe filenames
    if not re.match(r'^[a-z0-9_]+$', agent_id):
        raise HTTPException(400, "Invalid agent id")
    f = pathlib.Path(f"data/agent_{agent_id}_status.json")
    if not f.exists():
        return {"last_status": "never"}
    try:
        return _json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return {"last_status": "error", "last_message": "Не удалось прочитать статус"}


# ── Currency rate ────────────────────────────────────────────────────────────

_CURRENCY_FILE = "data/currency.json"

def _load_currency() -> dict:
    from pathlib import Path as _P
    f = _P(_CURRENCY_FILE)
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"usd_kzt": None, "updated_at": None, "source": None}

def _save_currency(data: dict):
    from pathlib import Path as _P
    _P("data").mkdir(exist_ok=True)
    _P(_CURRENCY_FILE).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

def _fetch_nbk_rate() -> float:
    """Получает курс USD/KZT через официальный JSON API data.nationalbank.kz.

    Endpoint: https://data.nationalbank.kz/ru/rates/official?output=json
    Возвращает массив объектов вида:
        [{"ISO": "USD", "RATE": "471.77", ...}, ...]
    """
    import requests as _req

    url = "https://data.nationalbank.kz/ru/rates/official?output=json"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "application/json",
    }
    r = _req.get(url, headers=headers, timeout=20)
    r.raise_for_status()
    data = r.json()

    # Ищем USD в массиве
    for item in data:
        iso  = str(item.get("ISO", "") or item.get("iso", "")).upper()
        code = str(item.get("TITLE", "") or item.get("title", "")).upper()
        if iso == "USD" or "ДОЛЛАР" in code:
            rate_raw = item.get("RATE") or item.get("rate")
            if rate_raw:
                return float(str(rate_raw).replace(",", "."))

    raise ValueError(f"USD не найден в ответе API. Ключи первого элемента: {list(data[0].keys()) if data else 'пусто'}")

@app.get("/api/currency")
def get_currency():
    return _load_currency()

@app.post("/api/currency")
def set_currency(body: dict, request: Request):
    _require_admin(request)
    rate = body.get("usd_kzt")
    if rate is None or float(rate) <= 0:
        raise HTTPException(400, "Некорректный курс")
    data = {
        "usd_kzt": float(rate),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "source": "manual",
    }
    _save_currency(data)
    return data

def _build_currency_data(new_rate: float, source: str = "nbk") -> dict:
    """Строит словарь для сохранения курса.
    prev_usd_kzt и change обновляются ТОЛЬКО если курс реально изменился."""
    old       = _load_currency()
    old_rate  = old.get("usd_kzt")
    new_rate  = round(new_rate, 4)

    if old_rate and round(old_rate, 4) != new_rate:
        # Курс изменился — сдвигаем prev
        prev_rate = round(old_rate, 4)
        change    = round(new_rate - prev_rate, 4)
    else:
        # Курс тот же — сохраняем прежние prev и change
        prev_rate = old.get("prev_usd_kzt")
        change    = old.get("change")

    return {
        "usd_kzt":      new_rate,
        "prev_usd_kzt": prev_rate,
        "change":       change,
        "updated_at":   datetime.now(timezone.utc).isoformat(),
        "source":       source,
    }

@app.post("/api/currency/refresh")
def refresh_currency(request: Request):
    """Автоматически получает курс с сайта НБК и сохраняет."""
    try:
        rate = _fetch_nbk_rate()
    except Exception as e:
        raise HTTPException(502, f"Ошибка получения курса с НБК: {e}")
    data = _build_currency_data(rate)
    _save_currency(data)
    return data


# ── Автообновление курса НБК (фоновый поток) ─────────────────────────────────

def _currency_needs_refresh() -> bool:
    """True если курс не загружен или старше 6 часов."""
    from pathlib import Path as _P
    f = _P(_CURRENCY_FILE)
    if not f.exists():
        return True
    try:
        saved = json.loads(f.read_text(encoding="utf-8"))
        upd = saved.get("updated_at")
        if not upd or not saved.get("usd_kzt"):
            return True
        age_h = (datetime.now(timezone.utc) - datetime.fromisoformat(upd)).total_seconds() / 3600
        return age_h >= 6
    except Exception:
        return True

def _currency_refresh_loop():
    import time as _time
    while True:
        try:
            if _currency_needs_refresh():
                rate = _fetch_nbk_rate()
                data = _build_currency_data(rate)
                _save_currency(data)
                ch = data.get("change")
                arrow = ("▲" if ch > 0 else "▼") if ch else ""
                print(f"[NBK] USD/KZT = {data['usd_kzt']}  {arrow}{abs(ch) if ch else ''}")
        except Exception as e:
            print(f"[NBK] Ошибка: {e}")
        _time.sleep(3600)  # проверяем каждый час

import threading as _threading
_t = _threading.Thread(target=_currency_refresh_loop, daemon=True, name="currency-nbk")
_t.start()


# ── Agents CRUD ──────────────────────────────────────────────────────────────

def _agent_to_dict(a: AgentConfig) -> dict:
    return {
        "id":             a.id,
        "supplier_name":  a.supplier_name,
        "source_type":    a.source_type,
        "url":            a.url,
        "script_name":    a.script_name,
        "interval_min":   a.interval_min,
        "header_row":     a.header_row,
        "sheet_name":     a.sheet_name,
        "auth_type":      a.auth_type,
        "auth_login":     a.auth_login,
        "auth_token":     a.auth_token,
        "col_name":       a.col_name,
        "col_article":    a.col_article,
        "col_price":      a.col_price,
        "col_quantity":   a.col_quantity,
        "col_retail_price":  a.col_retail_price,
        "default_currency":  a.default_currency or "",
        "active":         bool(a.active),
        "last_run_at":    a.last_run_at,
        "last_status":    a.last_status,
        "last_message":   a.last_message,
        "fail_count":     a.fail_count,
        "created_at":     a.created_at,
    }


@app.get("/api/agents")
def list_agents(db: Session = Depends(get_db)):
    agents = db.query(AgentConfig).order_by(AgentConfig.id).all()
    return [_agent_to_dict(a) for a in agents]


@app.post("/api/agents")
def create_agent(body: dict, request: Request, db: Session = Depends(get_db)):
    _require_admin(request)
    now = datetime.now(timezone.utc).isoformat()
    agent = AgentConfig(
        supplier_name  = body.get("supplier_name", "").strip(),
        source_type    = body.get("source_type", "url_excel"),
        url            = body.get("url", "").strip(),
        script_name    = body.get("script_name", "").strip(),
        interval_min   = int(body.get("interval_min", 30)),
        header_row     = int(body.get("header_row", 0)),
        sheet_name     = body.get("sheet_name", "").strip(),
        auth_type      = body.get("auth_type", "none"),
        auth_login     = body.get("auth_login", "").strip(),
        auth_pass      = body.get("auth_pass", "").strip(),
        auth_token     = body.get("auth_token", "").strip(),
        col_name       = body.get("col_name", "").strip(),
        col_article    = body.get("col_article", "").strip(),
        col_price      = body.get("col_price", "").strip(),
        col_quantity   = body.get("col_quantity", "").strip(),
        col_retail_price = body.get("col_retail_price", "").strip(),
        default_currency = body.get("default_currency", "").strip().upper(),
        active         = 1 if body.get("active", True) else 0,
        last_status    = "never",
        created_at     = now,
    )
    if not agent.supplier_name:
        raise HTTPException(400, "supplier_name обязателен")
    db.add(agent)
    db.commit()
    db.refresh(agent)

    # Запускаем агент немедленно в фоне
    if agent.active and agent.source_type != "custom_script":
        import threading
        from agent_runner import run_one as _run_one
        threading.Thread(target=_run_one, args=(agent.id,), daemon=True).start()

    return _agent_to_dict(agent)


@app.put("/api/agents/{agent_id}")
def update_agent(agent_id: int, body: dict, request: Request, db: Session = Depends(get_db)):
    _require_admin(request)
    agent = db.get(AgentConfig, agent_id)
    if not agent:
        raise HTTPException(404, "Агент не найден")

    fields = ["supplier_name", "source_type", "url", "script_name",
              "sheet_name", "auth_type", "auth_login", "auth_pass", "auth_token",
              "col_name", "col_article", "col_price", "col_quantity", "col_retail_price",
              "default_currency"]
    for f in fields:
        if f in body:
            setattr(agent, f, str(body[f]).strip())
    if "interval_min" in body:
        agent.interval_min = int(body["interval_min"])
    if "header_row" in body:
        agent.header_row = int(body["header_row"])
    if "active" in body:
        agent.active = 1 if body["active"] else 0

    db.commit()

    # При редактировании активного агента — сразу перезапускаем для применения новых настроек
    if agent.active and agent.source_type != "custom_script":
        agent.last_run_at = datetime.now(timezone.utc).isoformat()
        agent.last_status = "running"
        agent.last_message = "Перезапущен после обновления настроек..."
        db.commit()
        import threading
        from agent_runner import run_one as _run_one
        threading.Thread(target=_run_one, args=(agent.id,), kwargs={"force": True}, daemon=True).start()

    return _agent_to_dict(agent)


@app.delete("/api/agents/{agent_id}")
def delete_agent(agent_id: int, request: Request, db: Session = Depends(get_db)):
    _require_admin(request)
    agent = db.get(AgentConfig, agent_id)
    if not agent:
        raise HTTPException(404, "Агент не найден")
    db.delete(agent)
    db.commit()
    return {"deleted": agent_id}


@app.post("/api/agents/{agent_id}/run")
def run_agent_now(agent_id: int, request: Request, db: Session = Depends(get_db)):
    _require_admin(request)
    agent = db.get(AgentConfig, agent_id)
    if not agent:
        raise HTTPException(404, "Агент не найден")
    # Сразу фиксируем время запуска — UI увидит обновление без задержки
    agent.last_run_at = datetime.now(timezone.utc).isoformat()
    agent.last_status = "running"
    agent.last_message = "Запущен вручную..."
    db.commit()
    import threading
    from agent_runner import run_one as _run_one
    threading.Thread(target=_run_one, args=(agent_id,), kwargs={"force": True}, daemon=True).start()
    return {"started": agent_id}


@app.post("/api/agents/{agent_id}/toggle")
def toggle_agent(agent_id: int, request: Request, db: Session = Depends(get_db)):
    _require_admin(request)
    agent = db.get(AgentConfig, agent_id)
    if not agent:
        raise HTTPException(404, "Агент не найден")
    agent.active = 0 if agent.active else 1
    db.commit()
    return {"id": agent_id, "active": bool(agent.active)}


@app.post("/api/agents/preview")
def preview_agent_url(body: dict, request: Request):
    _require_admin(request)
    from agent_runner import preview_url as _preview
    url         = body.get("url", "").strip()
    source_type = body.get("source_type", "url_excel")
    if not url:
        raise HTTPException(400, "url обязателен")
    try:
        result = _preview(
            url         = url,
            source_type = source_type,
            auth_type   = body.get("auth_type", "none"),
            auth_login  = body.get("auth_login", ""),
            auth_pass   = body.get("auth_pass", ""),
            auth_token  = body.get("auth_token", ""),
        )
        return result
    except Exception as exc:
        raise HTTPException(400, str(exc))


# ── Email notifications API ───────────────────────────────────────────────────

@app.get("/api/notifications")
def get_notifications(request: Request, db: Session = Depends(get_db)):
    """Возвращает непрочитанные письма текущего пользователя."""
    token    = request.cookies.get("session")
    username = auth.get_session_user(token) if token else None
    if not username:
        raise HTTPException(401)

    items = (db.query(EmailNotification)
               .filter_by(username=username, is_read=0)
               .order_by(EmailNotification.received_at.desc())
               .limit(30)
               .all())
    return {
        "unread": len(items),
        "items": [
            {
                "id":          n.id,
                "from_addr":   n.from_addr,
                "subject":     n.subject,
                "received_at": n.received_at,
            }
            for n in items
        ],
    }


@app.post("/api/notifications/{notif_id}/read")
def mark_notification_read(notif_id: int, request: Request, db: Session = Depends(get_db)):
    token    = request.cookies.get("session")
    username = auth.get_session_user(token) if token else None
    if not username:
        raise HTTPException(401)

    n = db.get(EmailNotification, notif_id)
    if not n or n.username != username:
        raise HTTPException(404)
    n.is_read = 1
    db.commit()
    return {"ok": True}


@app.post("/api/notifications/read-all")
def mark_all_read(request: Request, db: Session = Depends(get_db)):
    token    = request.cookies.get("session")
    username = auth.get_session_user(token) if token else None
    if not username:
        raise HTTPException(401)

    db.query(EmailNotification).filter_by(username=username, is_read=0).update({"is_read": 1})
    db.commit()
    return {"ok": True}


@app.get("/api/email-settings")
def get_email_settings(request: Request, db: Session = Depends(get_db)):
    token    = request.cookies.get("session")
    username = auth.get_session_user(token) if token else None
    if not username:
        raise HTTPException(401)

    s = db.get(UserEmailSettings, username)
    if not s:
        return {"configured": False}
    return {
        "configured":  True,
        "email_addr":  s.email_addr,
        "imap_host":   s.imap_host,
        "imap_port":   s.imap_port,
        "enabled":     bool(s.enabled),
    }


@app.post("/api/email-settings")
def save_email_settings(body: dict, request: Request, db: Session = Depends(get_db)):
    token    = request.cookies.get("session")
    username = auth.get_session_user(token) if token else None
    if not username:
        raise HTTPException(401)

    s = db.get(UserEmailSettings, username)
    if not s:
        s = UserEmailSettings(username=username)
        db.add(s)

    s.email_addr   = body.get("email_addr", "").strip()
    s.app_password = body.get("app_password", "").strip()
    s.imap_host    = body.get("imap_host", "imap.yandex.ru").strip()
    s.imap_port    = int(body.get("imap_port", 993))
    s.enabled      = 1 if body.get("enabled", True) else 0
    db.commit()
    return {"ok": True}


# ── Static files ─────────────────────────────────────────────────────────────

app.mount("/", StaticFiles(directory="static", html=True), name="static")


if __name__ == "__main__":
    import uvicorn

    # Инициализируем БД
    init_db()

    # Добавляем email настройки для v.popov@nemo.kz если нет
    from database import SessionLocal as _SL
    _db = _SL()
    try:
        _s = _db.get(UserEmailSettings, "v.popov@nemo.kz")
        if not _s:
            _db.add(UserEmailSettings(
                username     = "v.popov@nemo.kz",
                imap_host    = "imap.yandex.ru",
                imap_port    = 993,
                email_addr   = "v.popov@nemo.kz",
                app_password = "wiiorznswuwrbmge",
                enabled      = 1,
                last_uid     = "0",
            ))
            _db.commit()
    finally:
        _db.close()

    # Запускаем email-поллинг
    from email_checker import start_email_poller
    start_email_poller()

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)
