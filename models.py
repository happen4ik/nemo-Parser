from sqlalchemy import Column, Integer, Float, Text
from database import Base


class EmailNotification(Base):
    __tablename__ = "email_notifications"

    id          = Column(Integer, primary_key=True, autoincrement=True)
    username    = Column(Text, nullable=False, index=True)  # кому
    msg_uid     = Column(Text, default="")                  # UID письма в IMAP
    from_addr   = Column(Text, default="")                  # От кого
    subject     = Column(Text, default="")                  # Тема
    received_at = Column(Text, default="")                  # Дата получения ISO
    is_read     = Column(Integer, default=0)                # 0=новое, 1=прочитано


class UserEmailSettings(Base):
    __tablename__ = "user_email_settings"

    username     = Column(Text, primary_key=True)
    imap_host    = Column(Text, default="imap.yandex.ru")
    imap_port    = Column(Integer, default=993)
    email_addr   = Column(Text, default="")   # адрес почты для IMAP-входа
    app_password = Column(Text, default="")   # пароль приложения
    enabled      = Column(Integer, default=1)
    last_uid     = Column(Text, default="0")  # последний обработанный UID


class PriceItem(Base):
    __tablename__ = "price_items"

    id = Column(Integer, primary_key=True, index=True)
    supplier = Column(Text, nullable=False, index=True)
    name = Column(Text, default="")
    article = Column(Text, default="", index=True)
    price = Column(Float, default=None)
    retail_price = Column(Float, default=None)
    quantity = Column(Float, default=None)
    currency = Column(Text, default=None)
    uploaded_at = Column(Text, nullable=False)


class SupplierMapping(Base):
    __tablename__ = "supplier_mappings"

    supplier = Column(Text, primary_key=True)
    col_name = Column(Text, default="")
    col_article = Column(Text, default="")
    col_price = Column(Text, default="")
    col_retail_price = Column(Text, default="")
    col_quantity = Column(Text, default="")


class SupplierSettings(Base):
    __tablename__ = "supplier_settings"

    supplier = Column(Text, primary_key=True)
    markup_percent = Column(Float, default=None)


class AgentConfig(Base):
    __tablename__ = "agent_configs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    supplier_name = Column(Text, nullable=False)
    # url_excel | url_csv | url_yml | url_json | url_zip | custom_script
    source_type = Column(Text, nullable=False, default="url_excel")
    url = Column(Text, default="")
    script_name = Column(Text, default="")    # для custom_script
    interval_min = Column(Integer, default=30)
    header_row = Column(Integer, default=0)
    sheet_name = Column(Text, default="")
    auth_type = Column(Text, default="none")  # none | basic | bearer
    auth_login = Column(Text, default="")
    auth_pass = Column(Text, default="")
    auth_token = Column(Text, default="")
    col_name = Column(Text, default="")
    col_article = Column(Text, default="")
    col_price = Column(Text, default="")
    col_quantity = Column(Text, default="")
    col_retail_price = Column(Text, default="")
    default_currency = Column(Text, default="")  # "" = авто, "USD"/"KZT"/"RUB"
    active = Column(Integer, default=1)       # 1=включён, 0=выключен
    last_run_at = Column(Text, default=None)
    last_status = Column(Text, default="never")  # never | running | ok | error
    last_message = Column(Text, default="")
    fail_count = Column(Integer, default=0)   # число ошибок подряд
    created_at = Column(Text, nullable=False)
