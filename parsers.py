import io
from html.parser import HTMLParser
import pandas as pd

# Патч openpyxl: делаем id необязательным в ExternalReference
# Решает: ExternalReference.__init__() missing 1 required positional argument: 'id'
try:
    import openpyxl.workbook.external_reference as _ext_ref_mod
    _ER = _ext_ref_mod.ExternalReference
    if not getattr(_ER, "_patched_nemo", False):
        _ER.__init__ = lambda self, id=None: setattr(self, "id", id)
        _ER._patched_nemo = True
except Exception:
    pass

FIELD_KEYWORDS = {
    "article": ["артикул", "арт", "art", "sku", "код товара", "код", "code", "item", "номер", "part"],
    "name": ["наименование", "название", "товар", "name", "product", "описание", "номенклатура", "продукт", "характеристика", "модель", "model", "title"],
    "price": ["цена", "price", "стоимость", "руб", "cost", "сумма", "прайс", "usd", "eur", "rub", "₽", "$", "€"],
    "retail_price": ["ррц", "rrc", "rrp", "msrp", "розничная", "рекомендованная", "retail", "публичная", "rdp"],
    "quantity": ["количество", "кол-во", "кол", "qty", "quantity", "остаток", "stock", "наличие", "шт"],
}


def detect_column(col: str, field: str) -> bool:
    col_lower = col.lower().strip()
    return any(kw in col_lower for kw in FIELD_KEYWORDS[field])


def detect_currency(col_name: str) -> str | None:
    """Определяет валюту по названию колонки цены.
    Возвращает 'USD', 'KZT', 'RUB' или None."""
    c = col_name.lower().strip()
    if any(kw in c for kw in ["usd", "$", "dollar", "долл"]):
        return "USD"
    if any(kw in c for kw in ["kzt", "тенге", "₸", " тн", "тн.", ",тн", "тнг"]):
        return "KZT"
    if any(kw in c for kw in ["rub", "руб", "₽"]):
        return "RUB"
    return None


def autodetect_mapping(columns: list[str]) -> dict[str, str]:
    mapping = {"name": "", "article": "", "price": "", "retail_price": "", "quantity": ""}
    for col in columns:
        for field in mapping:
            if not mapping[field] and detect_column(col, field):
                mapping[field] = col
    return mapping


def _normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Rename unnamed/empty columns to 'Столбец N' so they remain selectable."""
    new_cols = []
    for i, c in enumerate(df.columns):
        if str(c).startswith("Unnamed") or str(c).strip() == "" or str(c).lower() == "nan":
            new_cols.append(f"Столбец {i + 1}")
        else:
            new_cols.append(str(c))
    df.columns = new_cols
    return df


def _find_header_row(df_raw: pd.DataFrame, max_scan: int = 15) -> int:
    """Scan first N rows to find the one that best matches known field keywords.

    Returns the row index (0-based) that should be used as the header.
    Falls back to 0 if no better row is found.
    """
    all_keywords = [kw for kws in FIELD_KEYWORDS.values() for kw in kws]
    best_row = 0
    best_score = 0

    scan_rows = min(max_scan, len(df_raw))
    for i in range(scan_rows):
        row_vals = [str(v).lower().strip() for v in df_raw.iloc[i] if pd.notna(v) and str(v).strip()]
        score = sum(
            1 for val in row_vals
            if any(kw in val for kw in all_keywords)
        )
        if score > best_score:
            best_score = score
            best_row = i

    return best_row


def _patch_openpyxl_external_ref():
    """
    Monkey-patch: делает аргумент 'id' необязательным в ExternalReference.
    Решает: ExternalReference.__init__() missing 1 required positional argument: 'id'
    """
    try:
        import openpyxl.workbook.external_reference as _mod
        _ER = _mod.ExternalReference
        if not getattr(_ER, "_patched_nemo", False):
            _ER.__init__ = lambda self, id=None: setattr(self, "id", id)
            _ER._patched_nemo = True
    except Exception:
        pass


def _fix_xlsx_rels(xlsx_bytes: bytes) -> bytes:
    """
    Исправляет xlsx-файлы с нестандартным namespace.
    Некоторые файлы используют http://purl.oclc.org/ooxml/ вместо
    http://schemas.openxmlformats.org/officeDocument/2006/
    В workbook.xml это ломает чтение r:id у <sheet>, openpyxl получает sheet_names=[].
    """
    import zipfile
    import re as _re

    # Карта замен namespace (порядок важен — длинные раньше)
    _NS_MAP = [
        # spreadsheetml main
        (b"http://purl.oclc.org/ooxml/spreadsheetml/main",
         b"http://schemas.openxmlformats.org/spreadsheetml/2006/main"),
        # officeDocument relationships (с trailing slash — в Type атрибутах rels)
        (b"http://purl.oclc.org/ooxml/officeDocument/relationships/",
         b"http://schemas.openxmlformats.org/officeDocument/2006/relationships/"),
        # officeDocument relationships (без trailing slash — в xmlns:r декларациях)
        (b"http://purl.oclc.org/ooxml/officeDocument/relationships",
         b"http://schemas.openxmlformats.org/officeDocument/2006/relationships"),
        # drawingml
        (b"http://purl.oclc.org/ooxml/drawingml/main",
         b"http://schemas.openxmlformats.org/drawingml/2006/main"),
    ]

    # Проверяем наличие нестандартных namespace внутри архива (XML сжат — ищем в распакованном)
    needs_fix = False
    try:
        import zipfile as _zf
        with _zf.ZipFile(io.BytesIO(xlsx_bytes)) as _zcheck:
            for _name in _zcheck.namelist():
                if _name.endswith(".xml") or _name.endswith(".rels"):
                    _chunk = _zcheck.read(_name)[:4096]
                    if any(old in _chunk for old, _ in _NS_MAP):
                        needs_fix = True
                        break
    except Exception:
        pass

    if not needs_fix:
        return xlsx_bytes  # файл нормальный — не трогаем

    try:
        buf_in  = io.BytesIO(xlsx_bytes)
        buf_out = io.BytesIO()

        with zipfile.ZipFile(buf_in, "r") as zin, \
             zipfile.ZipFile(buf_out, "w", compression=zipfile.ZIP_DEFLATED) as zout:

            for item in zin.infolist():
                data = zin.read(item.filename)

                # Заменяем нестандартные namespace во всех XML-файлах
                if item.filename.endswith((".xml", ".rels")):
                    for old, new in _NS_MAP:
                        data = data.replace(old, new)

                zout.writestr(item, data)

        return buf_out.getvalue()
    except Exception:
        return xlsx_bytes  # не смогли — вернём оригинал


def _is_html(data: bytes) -> bool:
    snippet = data[:2048].lstrip(b'\xef\xbb\xbf').lstrip().lower()
    return snippet.startswith(b'<') or b'<table' in snippet or b'<html' in snippet


class _TableParser(HTMLParser):
    """Встроенный парсер HTML-таблиц — не требует внешних библиотек."""
    def __init__(self):
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._table: list[list[str]] | None = None
        self._row:   list[str]       | None = None
        self._cell:  list[str]       | None = None

    def _close_cell(self):
        if self._cell is not None and self._row is not None:
            self._row.append(" ".join(self._cell).strip())
        self._cell = None

    def _close_row(self):
        if self._row is not None and self._table is not None:
            self._table.append(self._row)
        self._row = None

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t == "table":
            self._table = []
        elif t == "tr" and self._table is not None:
            self._close_cell()
            self._close_row()
            self._row = []
        elif t in ("td", "th") and self._row is not None:
            self._close_cell()
            self._cell = []

    def handle_endtag(self, tag):
        t = tag.lower()
        if t == "table" and self._table is not None:
            self._close_cell()
            self._close_row()
            self.tables.append(self._table)
            self._table = None
        elif t == "tr" and self._row is not None:
            self._close_cell()
            self._close_row()
        elif t in ("td", "th") and self._cell is not None:
            self._close_cell()

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)

    def handle_entityref(self, name):
        if self._cell is not None:
            import html
            self._cell.append(html.unescape(f"&{name};"))

    def handle_charref(self, name):
        if self._cell is not None:
            import html
            self._cell.append(html.unescape(f"&#{name};"))


def _read_html_table(file_bytes: bytes) -> dict[str, pd.DataFrame]:
    text = file_bytes.decode("utf-8-sig", errors="replace")

    parser = _TableParser()
    parser.feed(text)

    if not parser.tables:
        raise ValueError("HTML файл не содержит таблиц")

    sheets = {}
    for i, rows in enumerate(parser.tables):
        if len(rows) < 2:
            continue
        # первая строка — заголовки
        header = rows[0]
        data   = rows[1:]
        # выравниваем количество колонок
        width = max(len(r) for r in rows)
        header = header + [f"Столбец {j+1}" for j in range(len(header), width)]
        data   = [r + [""] * (width - len(r)) for r in data]

        df = pd.DataFrame(data, columns=header, dtype=str)
        df = _normalize_columns(df)
        if not df.empty and len(df.columns) >= 2:
            key = f"Лист{i+1}" if len(parser.tables) > 1 else ""
            sheets[key] = df

    if not sheets:
        raise ValueError("HTML файл не содержит таблиц с данными")
    return sheets


def read_file(file_bytes: bytes, filename: str) -> dict[str, pd.DataFrame]:
    """Return {sheet_name: DataFrame}. CSV returns {"": df}."""
    name_lower = filename.lower()

    # HTML таблица (часто маскируется под .xls/.csv)
    if _is_html(file_bytes):
        return _read_html_table(file_bytes)

    if name_lower.endswith(".csv"):
        encodings = ("utf-8-sig", "utf-8", "cp1251", "latin-1")
        separators = (",", ";", "\t", "|")
        for enc in encodings:
            for sep in separators:
                try:
                    # First pass: detect header row
                    df_raw = pd.read_csv(
                        io.BytesIO(file_bytes),
                        encoding=enc,
                        sep=sep,
                        header=None,
                        dtype=str,
                        on_bad_lines="skip",
                    )
                    if df_raw.empty or len(df_raw.columns) < 2:
                        continue
                    header_row = _find_header_row(df_raw)
                    # Second pass: use correct header row
                    df = pd.read_csv(
                        io.BytesIO(file_bytes),
                        encoding=enc,
                        sep=sep,
                        header=header_row,
                        dtype=str,
                        on_bad_lines="skip",
                    )
                    if not df.empty and len(df.columns) >= 2:
                        return {"": _normalize_columns(df)}
                except Exception:
                    continue
        raise ValueError("Не удалось прочитать CSV файл")

    elif name_lower.endswith((".xlsx", ".xls")):
        engine = "openpyxl" if name_lower.endswith(".xlsx") else "xlrd"

        # Для xlsx: исправляем namespace и внешние ссылки в zip
        if name_lower.endswith(".xlsx"):
            file_bytes = _fix_xlsx_rels(file_bytes)

        try:
            xf = pd.ExcelFile(io.BytesIO(file_bytes), engine=engine)
        except Exception as e:
            raise ValueError(f"Не удалось открыть Excel файл: {e}")

        sheets = {}
        for sheet_name in xf.sheet_names:
            try:
                # First pass: read without header to detect actual header row
                df_raw = pd.read_excel(xf, sheet_name=sheet_name, header=None, dtype=str)
                if df_raw.empty or len(df_raw.columns) == 0:
                    continue

                header_row = _find_header_row(df_raw)

                # Second pass: read with correct header row
                df = pd.read_excel(xf, sheet_name=sheet_name, header=header_row, dtype=str)
                df = _normalize_columns(df)
                # keep sheet if it has at least one non-empty column and row
                if not df.empty and len(df.columns) > 0:
                    sheets[sheet_name] = df
            except Exception:
                continue

        if not sheets:
            raise ValueError("Excel файл не содержит данных ни на одном листе")
        return sheets

    else:
        raise ValueError(f"Неподдерживаемый формат файла: {filename}")


def apply_mapping(df: pd.DataFrame, mapping: dict[str, str], supplier: str, uploaded_at: str) -> list[dict]:
    # Определяем валюту по названию колонки цены
    price_col = mapping.get("price", "")
    currency = detect_currency(price_col) if price_col else None

    records = []
    for _, row in df.iterrows():
        def get(col):
            if col and col in row:
                v = row[col]
                return "" if pd.isna(v) else str(v).strip()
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

        records.append({
            "supplier": supplier,
            "name": get(mapping.get("name", "")),
            "article": get(mapping.get("article", "")),
            "price": get_float(mapping.get("price", "")),
            "retail_price": get_float(mapping.get("retail_price", "")),
            "quantity": get_float(mapping.get("quantity", "")),
            "currency": currency,
            "uploaded_at": uploaded_at,
        })
    filtered = [
        r for r in records
        if any([r["name"], r["article"]])                            # есть хоть имя или артикул
        and (r["quantity"] is None or r["quantity"] > 0)            # есть в наличии (> 0)
        and not (not r["name"]                                       # фильтр строк-категорий:
                 and r["price"] is None                             # нет цены
                 and r["quantity"] is None)                         # нет количества
    ]

    # Дедупликация внутри листа по артикулу (если есть) или по наименованию
    seen: set[str] = set()
    unique = []
    for r in filtered:
        key = (r["article"].strip().lower() if r["article"]
               else r["name"].strip().lower())
        if key not in seen:
            seen.add(key)
            unique.append(r)
    return unique
