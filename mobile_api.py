"""Read-only mobile dashboard API for Hesab.Dar.

The desktop remains the sole writer. This service exposes a narrow, read-only
view of the local SQLite database to authenticated devices on the private Tailscale network.
Requests are restricted to loopback and Tailscale CGNAT addresses; never expose this port directly to the public internet.
"""
from __future__ import annotations

import os
import ipaddress
import secrets
import sqlite3
from datetime import datetime, date
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

APP_DIR = Path.home() / "Documents" / "Omdeyar"
DB_PATH = Path(os.environ.get("HESABDAR_DB_PATH", APP_DIR / "omdeyar.db"))
TOKEN_PATH = APP_DIR / ("mobile_api_demo_token.txt" if os.environ.get("HESABDAR_DEMO_MODE") == "1" else "mobile_api_token.txt")
APP_DIR.mkdir(parents=True, exist_ok=True)

def get_token() -> str:
    env_token = os.environ.get("HESABDAR_MOBILE_TOKEN", "").strip()
    if env_token:
        return env_token
    if TOKEN_PATH.exists():
        token = TOKEN_PATH.read_text(encoding="utf-8").strip()
        if token:
            return token
    token = secrets.token_urlsafe(32)
    TOKEN_PATH.write_text(token, encoding="utf-8")
    try:
        TOKEN_PATH.chmod(0o600)
    except OSError:
        pass
    return token

TOKEN = get_token()
app = FastAPI(title="Hesab.Dar Mobile Read API", version="0.2.0")

@app.middleware("http")
async def restrict_network_access(request: Request, call_next):
    """Allow only local health checks and authenticated traffic arriving over Tailscale."""
    host = request.client.host if request.client else ""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return JSONResponse(status_code=403, content={"detail": "دسترسی فقط از شبکه خصوصی Tailscale مجاز است"})
    if not (address.is_loopback or address in ipaddress.ip_network("100.64.0.0/10")):
        return JSONResponse(status_code=403, content={"detail": "دسترسی فقط از شبکه خصوصی Tailscale مجاز است"})
    return await call_next(request)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[],
    allow_credentials=False,
    allow_methods=["GET"],
    allow_headers=["Authorization", "X-HesabDar-Token"],
)

def authorize(
    authorization: Optional[str] = Header(default=None),
    x_hesabdar_token: Optional[str] = Header(default=None),
):
    supplied = x_hesabdar_token or ""
    if authorization and authorization.lower().startswith("bearer "):
        supplied = authorization[7:].strip()
    if not supplied or not secrets.compare_digest(supplied, TOKEN):
        raise HTTPException(status_code=401, detail="احراز هویت ناموفق است")

def db_rows(sql: str, args: tuple = ()):
    if not DB_PATH.exists():
        raise HTTPException(status_code=503, detail="پایگاه داده دسکتاپ پیدا نشد")
    # SQLite immutable/read-only connection: API cannot mutate business data.
    uri = f"file:{DB_PATH.as_posix()}?mode=ro"
    conn = None
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        rows = conn.execute(sql, args).fetchall()
        return [dict(row) for row in rows]
    except sqlite3.Error:
        raise HTTPException(status_code=503, detail="خواندن اطلاعات موقتاً ممکن نیست")
    finally:
        if conn is not None:
            conn.close()

@app.get("/health")
def health():
    return {"ok": True, "service": "hesabdar-mobile-read-api"}

@app.get("/api/v1/dashboard", dependencies=[Depends(authorize)])
def dashboard():
    today = date.today().strftime("%Y-%m-%d")
    products = db_rows("SELECT COUNT(*) AS n FROM products WHERE is_active=1")[0]["n"]
    customers = db_rows("SELECT COUNT(*) AS n FROM customers")[0]["n"]
    sales = db_rows("SELECT COUNT(*) AS n, COALESCE(SUM(total),0) AS total, COALESCE(SUM(paid),0) AS paid FROM sales WHERE created_at LIKE ?", (today + "%",))[0]
    stock = db_rows("SELECT COUNT(*) AS n FROM products WHERE is_active=1 AND stock<=0")[0]["n"]
    receivables = db_rows("SELECT COALESCE(SUM(balance),0) AS total FROM customers")[0]["total"]
    payables = db_rows("SELECT COALESCE(SUM(balance),0) AS total FROM suppliers")[0]["total"]
    return {
        "date": today, "active_products": products, "customers": customers,
        "today_sales_count": sales["n"], "today_sales_total_rial": sales["total"],
        "today_sales_paid_rial": sales["paid"], "out_of_stock_products": stock,
        "customer_receivables_rial": receivables, "supplier_payables_rial": payables,
        "read_only": True,
    }

@app.get("/api/v1/products", dependencies=[Depends(authorize)])
def products(q: str = Query(default="", max_length=100), limit: int = Query(default=500, ge=1, le=2000)):
    pattern = f"%{q.strip()}%"
    return db_rows(
        """SELECT id,name,unit,stock,buy_price,sell_price,wholesale_price,is_active
           FROM products WHERE is_active=1 AND name LIKE ? COLLATE NOCASE
           ORDER BY name LIMIT ?""", (pattern, limit)
    )

@app.get("/api/v1/customers", dependencies=[Depends(authorize)])
def customers(q: str = Query(default="", max_length=100), limit: int = Query(default=500, ge=1, le=2000)):
    return db_rows(
        """SELECT id,name,phone,balance FROM customers
           WHERE name LIKE ? COLLATE NOCASE ORDER BY name LIMIT ?""",
        (f"%{q.strip()}%", limit)
    )

@app.get("/api/v1/sales", dependencies=[Depends(authorize)])
def sales(limit: int = Query(default=100, ge=1, le=500)):
    return db_rows(
        """SELECT s.id, COALESCE(c.name,'مشتری نقدی') AS customer_name,
                  s.total,s.paid,(s.total-s.paid) AS remaining,s.created_at
           FROM sales s LEFT JOIN customers c ON c.id=s.customer_id
           ORDER BY s.id DESC LIMIT ?""", (limit,)
    )

@app.get("/api/v1/purchases", dependencies=[Depends(authorize)])
def purchases(limit: int = Query(default=100, ge=1, le=500)):
    return db_rows(
        """SELECT p.id, COALESCE(s.name,'تأمین‌کننده نقدی') AS supplier_name,
                  p.total,p.paid,(p.total-p.paid) AS remaining,p.created_at
           FROM purchases p LEFT JOIN suppliers s ON s.id=p.supplier_id
           ORDER BY p.id DESC LIMIT ?""", (limit,)
    )

@app.get("/api/v1/sales/{sale_id}", dependencies=[Depends(authorize)])
def sale_detail(sale_id: int):
    heads = db_rows(
        """SELECT s.id,COALESCE(c.name,'مشتری نقدی') AS customer_name,
                  s.total,s.paid,(s.total-s.paid) AS remaining,s.created_at
           FROM sales s LEFT JOIN customers c ON c.id=s.customer_id WHERE s.id=?""",
        (sale_id,)
    )
    if not heads:
        raise HTTPException(status_code=404, detail="فاکتور پیدا نشد")
    items = db_rows(
        """SELECT p.name,si.quantity,si.display_unit,si.unit_price,
                  si.quantity*si.unit_price AS line_total,si.price_level
           FROM sale_items si JOIN products p ON p.id=si.product_id
           WHERE si.sale_id=? ORDER BY si.id""", (sale_id,)
    )
    return {"invoice": heads[0], "items": items}

@app.get("/api/v1/accounts", dependencies=[Depends(authorize)])
def accounts():
    customers_total = db_rows("SELECT COALESCE(SUM(balance),0) AS amount FROM customers")[0]["amount"]
    suppliers_total = db_rows("SELECT COALESCE(SUM(balance),0) AS amount FROM suppliers")[0]["amount"]
    return {"customer_receivables_rial": customers_total, "supplier_payables_rial": suppliers_total}

@app.get("/api/v1/transactions", dependencies=[Depends(authorize)])
def transactions(limit: int = Query(default=100, ge=1, le=500)):
    return db_rows(
        """SELECT t.id,t.entity_type,t.entity_id,
                  CASE WHEN t.entity_type='customer' THEN c.name ELSE s.name END AS entity_name,
                  t.transaction_type,t.amount,t.description,t.created_at
           FROM account_transactions t
           LEFT JOIN customers c ON t.entity_type='customer' AND c.id=t.entity_id
           LEFT JOIN suppliers s ON t.entity_type='supplier' AND s.id=t.entity_id
           ORDER BY t.id DESC LIMIT ?""", (limit,)
    )
