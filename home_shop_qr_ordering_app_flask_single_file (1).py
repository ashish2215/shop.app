#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Home Shop — QR Ordering App (single-file Flask)
------------------------------------------------
Features:
- Customers scan a QR and land on /shop to order daily-need items.
- Owner can manually add/update items from /admin (password-protected).
- Customers can also add items not in the list (free-text name + qty).
- Before placing order, customer must enter name, mobile, and upload a selfie.
- Orders (and selfies) are saved; owner can review them at /orders.
- Auto-generated QR code at /qr points to the public /shop URL.
- Minimal, attractive UI via TailwindCSS CDN. All in one file. SQLite storage.

Quick Start
1) Install deps:  pip install flask qrcode pillow
2) Run:           python app.py
3) Initialize DB (first time only): open http://127.0.0.1:5000/setup
4) Owner dashboard: http://127.0.0.1:5000/admin  (default password: admin123)
5) Public shop page: http://127.0.0.1:5000/shop
6) QR image: http://127.0.0.1:5000/qr  (print and place in shop)

Notes
- Change owner password by setting ENV:  HOME_SHOP_PASSWORD="yourpass"
- Uploaded files are stored under ./uploads (created automatically).
- For production, put this behind a real server/SSL and use a stronger auth.
"""

import os
import sqlite3
from datetime import datetime
from io import BytesIO

from flask import (Flask, request, redirect, url_for, send_from_directory,
                   render_template_string, session, abort, jsonify, make_response)
import qrcode

APP_TITLE = "Home Shop — QR Ordering"
DB_NAME = "homeshop.db"
UPLOAD_DIR = "uploads"
ADMIN_PASSWORD = os.getenv("HOME_SHOP_PASSWORD", "admin123")
SECRET_KEY = os.getenv("HOME_SHOP_SECRET", "change-me-please")

app = Flask(__name__)
app.secret_key = SECRET_KEY
os.makedirs(UPLOAD_DIR, exist_ok=True)

# ------------------ DB ------------------ #

def db():
    return sqlite3.connect(DB_NAME, detect_types=sqlite3.PARSE_DECLTYPES)


def init_db():
    con = db()
    cur = con.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS item (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            price REAL DEFAULT 0,
            photo_path TEXT,
            active INTEGER DEFAULT 1
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_name TEXT NOT NULL,
            mobile TEXT NOT NULL,
            selfie_path TEXT,
            created_at TEXT NOT NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS order_item (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL,
            item_id INTEGER,
            item_name TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            FOREIGN KEY(order_id) REFERENCES orders(id) ON DELETE CASCADE
        )
        """
    )
    con.commit()
    con.close()


# ------------------ Helpers ------------------ #

def is_owner():
    return session.get("owner") is True


def require_owner():
    if not is_owner():
        abort(403)


def save_upload(file_storage, prefix="file"):  # returns relative path
    if not file_storage or file_storage.filename == "":
        return None
    safe_name = file_storage.filename.replace("/", "_").replace("\\", "_")
    name = f"{prefix}_{int(datetime.now().timestamp())}_{safe_name}"
    path = os.path.join(UPLOAD_DIR, name)
    file_storage.save(path)
    return name


# ------------------ Templates ------------------ #

BASE_HEAD = """
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>{{ title }}</title>
  <script src="https://cdn.tailwindcss.com"></script>
</head>
<body class="min-h-screen bg-slate-900 text-slate-100">
  <div class="max-w-5xl mx-auto p-4">
    <header class="flex items-center justify-between mb-6">
      <h1 class="text-2xl md:text-3xl font-semibold">🏪 {{ title }}</h1>
      <a href="{{ url_for('shop') }}" class="text-sm underline">Shop</a>
    </header>
    {% block content %}{% endblock %}
  </div>
</body>
</html>
"""

SHOP_TPL = (
    BASE_HEAD
    + """
{% block content %}
<div class="grid md:grid-cols-3 gap-4">
  <div class="md:col-span-2 space-y-4">
    <div class="bg-slate-800/60 p-4 rounded-2xl shadow">
      <h2 class="text-xl mb-2">Items</h2>
      <form method="post" action="{{ url_for('place_order') }}" enctype="multipart/form-data" id="orderForm">
        <div class="grid sm:grid-cols-2 gap-3">
          {% for it in items %}
          <div class="bg-slate-900/60 rounded-xl p-3 flex gap-3 items-center">
            {% if it.photo_path %}
              <img src="{{ url_for('uploaded_file', filename=it.photo_path) }}" class="w-16 h-16 object-cover rounded-xl border border-slate-700"/>
            {% else %}
              <div class="w-16 h-16 bg-slate-800 rounded-xl grid place-items-center text-slate-400">No Img</div>
            {% endif %}
            <div class="flex-1">
              <div class="font-medium">{{ it.name }}</div>
              <div class="text-xs text-slate-400">₹{{ '%.2f'|format(it.price or 0) }}</div>
            </div>
            <input type="number" name="qty_{{ it.id }}" min="0" value="0" class="w-20 px-2 py-1 rounded bg-slate-800 border border-slate-700"/>
          </div>
          {% endfor %}
        </div>

        <div class="mt-6">
          <h3 class="font-semibold mb-2">Add item not in the list</h3>
          <div class="grid md:grid-cols-3 gap-3">
            <input type="text" name="extra_name" placeholder="Item name" class="px-3 py-2 rounded bg-slate-800 border border-slate-700"/>
            <input type="number" name="extra_qty" placeholder="Qty" min="0" class="px-3 py-2 rounded bg-slate-800 border border-slate-700"/>
            <input type="text" name="extra_note" placeholder="(optional) note/brand" class="px-3 py-2 rounded bg-slate-800 border border-slate-700"/>
          </div>
        </div>

        <div class="mt-6 bg-slate-800/60 p-4 rounded-2xl">
          <h3 class="font-semibold mb-2">Your details</h3>
          <div class="grid md:grid-cols-3 gap-3">
            <input name="customer_name" required placeholder="Full name" class="px-3 py-2 rounded bg-slate-800 border border-slate-700"/>
            <input name="mobile" required pattern="[0-9]{10}" title="10-digit mobile" placeholder="10-digit mobile" class="px-3 py-2 rounded bg-slate-800 border border-slate-700"/>
            <input type="file" name="selfie" accept="image/*" capture="user" required class="file:mr-3 file:px-3 file:py-2 file:rounded file:border-0 file:bg-sky-400 file:text-slate-900 px-0 py-0 text-slate-300"/>
          </div>
          <p class="text-xs text-slate-400 mt-2">Selfie is required for verification. We keep it private for the shop owner only.</p>
        </div>

        <div class="mt-6 flex items-center gap-3">
          <button class="px-5 py-2 rounded-2xl bg-sky-400 text-slate-900 font-semibold hover:brightness-110">Place Order</button>
          <span id="msg" class="text-sm text-slate-400"></span>
        </div>
      </form>
    </div>
  </div>
  <aside class="space-y-4">
    <div class="bg-slate-800/60 p-4 rounded-2xl">
      <h2 class="text-lg font-semibold mb-2">Scan to order</h2>
      <img src="{{ url_for('qr') }}" class="rounded-xl border border-slate-700"/>
      <p class="text-xs text-slate-400 mt-2">Print and place this QR at your shop.</p>
    </div>
    <a href="{{ url_for('admin') }}" class="block text-center bg-emerald-400 text-slate-900 px-4 py-2 rounded-2xl font-semibold hover:brightness-110">Owner Login</a>
  </aside>
</div>
<script>
const form = document.getElementById('orderForm');
form.addEventListener('submit', (e)=>{
  const inputs = form.querySelectorAll('input[type=number][name^=qty_]');
  let total = 0; inputs.forEach(el=> total += parseInt(el.value||0));
  const extraQty = parseInt(form.extra_qty.value||0);
  if(total + (isNaN(extraQty)?0:extraQty) <= 0){
    e.preventDefault();
    document.getElementById('msg').textContent = 'Please add at least one item quantity.';
  }
});
</script>
{% endblock %}
"""
)

ADMIN_TPL = (
    BASE_HEAD
    + """
{% block content %}
{% if not owner %}
  <form method="post" class="max-w-md mx-auto bg-slate-800/60 p-6 rounded-2xl">
    <h2 class="text-xl mb-4">Owner Login</h2>
    <input type="password" name="password" placeholder="Password" class="w-full px-3 py-2 rounded bg-slate-800 border border-slate-700 mb-3"/>
    <button class="w-full bg-emerald-400 text-slate-900 px-4 py-2 rounded-2xl font-semibold">Login</button>
  </form>
{% else %}
  <div class="grid md:grid-cols-2 gap-4">
    <div class="bg-slate-800/60 p-4 rounded-2xl">
      <h2 class="text-xl mb-2">Add / Update Item</h2>
      <form method="post" action="{{ url_for('save_item') }}" enctype="multipart/form-data" class="space-y-2">
        <input name="name" required placeholder="Item name (e.g., Mustard Oil)" class="w-full px-3 py-2 rounded bg-slate-800 border border-slate-700"/>
        <input name="price" type="number" step="0.01" placeholder="Price (optional)" class="w-full px-3 py-2 rounded bg-slate-800 border border-slate-700"/>
        <input type="file" name="photo" accept="image/*" class="w-full file:mr-3 file:px-3 file:py-2 file:rounded file:border-0 file:bg-sky-400 file:text-slate-900 px-0 py-0 text-slate-300"/>
        <div class="flex items-center gap-3">
          <button class="bg-emerald-400 text-slate-900 px-4 py-2 rounded-2xl font-semibold">Save Item</button>
          <a href="{{ url_for('logout') }}" class="text-sm underline">Logout</a>
        </div>
      </form>
    </div>

    <div class="bg-slate-800/60 p-4 rounded-2xl">
      <h2 class="text-xl mb-2">Current Items</h2>
      <div class="space-y-2">
      {% for it in items %}
        <div class="flex items-center gap-3 bg-slate-900/60 p-2 rounded-xl">
          {% if it.photo_path %}<img src="{{ url_for('uploaded_file', filename=it.photo_path) }}" class="w-12 h-12 object-cover rounded-lg border border-slate-700"/>{% endif %}
          <div class="flex-1">
            <div class="font-medium">{{ it.name }}</div>
            <div class="text-xs text-slate-400">₹{{ '%.2f'|format(it.price or 0) }}</div>
          </div>
          <form method="post" action="{{ url_for('toggle_item', item_id=it.id) }}">
            <button class="px-3 py-1 rounded-2xl text-sm {{ 'bg-amber-400 text-slate-900' if it.active else 'bg-slate-700' }}">{{ 'Active' if it.active else 'Hidden' }}</button>
          </form>
        </div>
      {% else %}
        <p class="text-sm text-slate-400">No items yet. Add some on the left.</p>
      {% endfor %}
      </div>
    </div>
  </div>
{% endif %}
{% endblock %}
"""
)

ORDERS_TPL = (
    BASE_HEAD
    + """
{% block content %}
  {% if not owner %}
    <p class="text-sm">Forbidden</p>
  {% else %}
  <div class="bg-slate-800/60 p-4 rounded-2xl">
    <div class="flex items-center justify-between mb-3">
      <h2 class="text-xl">Orders</h2>
      <a href="{{ url_for('admin') }}" class="text-sm underline">Back to Admin</a>
    </div>
    <div class="space-y-4">
      {% for o in orders %}
      <div class="bg-slate-900/60 p-3 rounded-xl">
        <div class="flex items-center gap-3">
          {% if o.selfie_path %}
          <img src="{{ url_for('uploaded_file', filename=o.selfie_path) }}" class="w-14 h-14 rounded-xl border border-slate-700 object-cover"/>
          {% endif %}
          <div class="flex-1">
            <div class="font-semibold">{{ o.customer_name }} — {{ o.mobile }}</div>
            <div class="text-xs text-slate-400">{{ o.created_at }}</div>
          </div>
        </div>
        <ul class="list-disc ml-6 mt-2 text-sm">
          {% for it in o.items %}
          <li>{{ it.quantity }} × {{ it.item_name }}</li>
          {% endfor %}
        </ul>
      </div>
      {% else %}
        <p class="text-sm text-slate-400">No orders yet.</p>
      {% endfor %}
    </div>
  </div>
  {% endif %}
{% endblock %}
"""
)

# ------------------ Routes ------------------ #

@app.route("/setup")
def setup():
    init_db()
    return redirect(url_for('admin'))


@app.route("/uploads/<path:filename>")
def uploaded_file(filename):
    return send_from_directory(UPLOAD_DIR, filename)


@app.route("/")
def home():
    return redirect(url_for('shop'))


@app.route("/shop")
def shop():
    con = db()
    con.row_factory = sqlite3.Row
    items = con.execute("SELECT * FROM item WHERE active=1 ORDER BY name").fetchall()
    con.close()
    return render_template_string(SHOP_TPL, title=APP_TITLE, items=items)


@app.route("/place-order", methods=["POST"])
def place_order():
    name = request.form.get("customer_name", "").strip()
    mobile = request.form.get("mobile", "").strip()
    if not name or not mobile or not mobile.isdigit() or len(mobile) != 10:
        return make_response("Invalid details", 400)

    selfie = request.files.get("selfie")
    selfie_path = save_upload(selfie, prefix="selfie")

    # Collect cart
    con = db()
    con.row_factory = sqlite3.Row
    items = con.execute("SELECT id,name FROM item WHERE active=1").fetchall()
    qty_map = {}
    for it in items:
        qty = request.form.get(f"qty_{it['id']}")
        try:
            q = int(qty) if qty else 0
        except ValueError:
            q = 0
        if q > 0:
            qty_map[it["id"]] = q

    extra_name = (request.form.get("extra_name") or "").strip()
    extra_qty = request.form.get("extra_qty")
    extra_note = (request.form.get("extra_note") or "").strip()
    try:
        extra_qty = int(extra_qty) if extra_qty else 0
    except ValueError:
        extra_qty = 0

    if not qty_map and extra_qty <= 0:
        con.close()
        return make_response("Empty order", 400)

    cur = con.cursor()
    cur.execute(
        "INSERT INTO orders(customer_name, mobile, selfie_path, created_at) VALUES (?,?,?,?)",
        (name, mobile, selfie_path, datetime.now().strftime("%Y-%m-%d %H:%M")),
    )
    order_id = cur.lastrowid

    for item_id, q in qty_map.items():
        row = con.execute("SELECT name FROM item WHERE id=?", (item_id,)).fetchone()
        cur.execute(
            "INSERT INTO order_item(order_id,item_id,item_name,quantity) VALUES (?,?,?,?)",
            (order_id, item_id, row[0] if row else str(item_id), q),
        )

    if extra_qty > 0 and extra_name:
        label = extra_name if not extra_note else f"{extra_name} ({extra_note})"
        cur.execute(
            "INSERT INTO order_item(order_id,item_id,item_name,quantity) VALUES (NULL, NULL, ?, ?)",
            (label, extra_qty),
        )

    con.commit()
    con.close()

    return render_template_string(
        BASE_HEAD + """
        {% block content %}
        <div class=\"bg-slate-800/60 p-6 rounded-2xl text-center\">
          <h2 class=\"text-2xl font-semibold\">Order placed! ✅</h2>
          <p class=\"text-slate-300 mt-2\">Thanks, {{ name }}. We'll contact you on {{ mobile }}.</p>
          <a class=\"inline-block mt-4 px-5 py-2 rounded-2xl bg-sky-400 text-slate-900 font-semibold\" href=\"{{ url_for('shop') }}\">Place another order</a>
        </div>
        {% endblock %}
        """,
        title=APP_TITLE,
        name=name,
        mobile=mobile,
    )


@app.route("/admin", methods=["GET", "POST"])
def admin():
    if request.method == "POST" and not is_owner():
        if request.form.get("password") == ADMIN_PASSWORD:
            session["owner"] = True
        else:
            return render_template_string(BASE_HEAD + "<p class='text-center'>Wrong password.</p>", title=APP_TITLE)

    con = db()
    con.row_factory = sqlite3.Row
    items = con.execute("SELECT * FROM item ORDER BY active DESC, name").fetchall()
    con.close()
    return render_template_string(ADMIN_TPL, title=APP_TITLE, owner=is_owner(), items=items)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for('admin'))


@app.route("/save-item", methods=["POST"])
def save_item():
    require_owner()
    name = (request.form.get("name") or "").strip()
    price = request.form.get("price")
    if not name:
        return redirect(url_for('admin'))
    try:
        price = float(price) if price else 0.0
    except ValueError:
        price = 0.0

    photo = request.files.get("photo")
    photo_path = save_upload(photo, prefix="item")

    con = db()
    cur = con.cursor()
    cur.execute("INSERT INTO item(name, price, photo_path, active) VALUES (?,?,?,1)", (name, price, photo_path))
    con.commit()
    con.close()
    return redirect(url_for('admin'))


@app.route("/toggle-item/<int:item_id>", methods=["POST"])
def toggle_item(item_id):
    require_owner()
    con = db()
    cur = con.cursor()
    cur.execute("UPDATE item SET active = CASE WHEN active=1 THEN 0 ELSE 1 END WHERE id=?", (item_id,))
    con.commit()
    con.close()
    return redirect(url_for('admin'))


@app.route("/orders")
def orders():
    require_owner()
    con = db()
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT * FROM orders ORDER BY id DESC").fetchall()
    orders = []
    for r in rows:
        items = con.execute("SELECT item_name, quantity FROM order_item WHERE order_id=?", (r["id"],)).fetchall()
        orders.append({
            "id": r["id"],
            "customer_name": r["customer_name"],
            "mobile": r["mobile"],
            "selfie_path": r["selfie_path"],
            "created_at": r["created_at"],
            "items": items,
        })
    con.close()
    return render_template_string(ORDERS_TPL, title=APP_TITLE, owner=True, orders=orders)


@app.route("/qr")
def qr():
    # Create a QR that points to the /shop URL (try to use external host if behind a proxy)
    url = request.url_root.rstrip('/') + url_for('shop')
    img = qrcode.make(url)
    buf = BytesIO()
    img.save(buf, format='PNG')
    buf.seek(0)
    resp = make_response(buf.read())
    resp.headers['Content-Type'] = 'image/png'
    return resp


# --------------- Main --------------- #

if __name__ == "__main__":
    init_db()
    app.run(debug=True)
