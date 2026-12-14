#!/usr/bin/env python3
"""ZYN Giveaway Hub — sorteos con panel admin (Gmail + contraseña) + bot Telegram.
Sin dependencias: solo librería estándar. DB SQLite en /data si existe.
Variables: ADMIN_EMAILS (primer correo = admin), ADMIN_PASSWORD, SECRET_KEY, PORT,
BOT_TOKEN (bot nuevo de giveaways), ADMIN_IDS (IDs Telegram admin, separados por coma),
WEBAPP_URL (URL pública de esta web; si falta se usa RAILWAY_PUBLIC_DOMAIN).
"""
import csv, hashlib, hmac, html, io, json, os, random, secrets, sqlite3, threading, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, quote

DATA_DIR = "/data" if os.path.isdir("/data") else os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(DATA_DIR, "giveaway.db")
SECRET = os.environ.get("SECRET_KEY", "").encode() or secrets.token_bytes(32)
ADMIN_EMAIL = (os.environ.get("ADMIN_EMAILS", "").split(",")[0] or "").strip().lower()
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
OWNER_ID = int(os.environ.get("OWNER_ID", "6507117935") or 0)
ADMIN_IDS = {OWNER_ID} | {int(x) for x in os.environ.get("ADMIN_IDS", "").replace(";", ",").split(",") if x.strip().isdigit()}

def webapp_url():
    u = os.environ.get("WEBAPP_URL", "").strip().rstrip("/")
    if u:
        return u if u.startswith("http") else "https://" + u
    d = os.environ.get("RAILWAY_PUBLIC_DOMAIN", "").strip().rstrip("/")
    return ("https://" + d) if d else ""

def db():
    c = sqlite3.connect(DB); c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    return c

def init():
    c = db()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS giveaways(
      id INTEGER PRIMARY KEY, title TEXT, prize TEXT, description TEXT,
      image TEXT DEFAULT '', ends_at INTEGER DEFAULT 0, status TEXT DEFAULT 'active',
      winner_entry INTEGER, created_at INTEGER);
    CREATE TABLE IF NOT EXISTS entries(
      id INTEGER PRIMARY KEY, giveaway_id INTEGER, name TEXT, contact TEXT,
      created_at INTEGER, UNIQUE(giveaway_id, contact));
    """)
    if c.execute("SELECT COUNT(*) FROM giveaways").fetchone()[0] == 0:
        c.execute("INSERT INTO giveaways(title,prize,description,ends_at,status,created_at) VALUES(?,?,?,?,?,?)",
                  ("Sorteo ZYN", "1 KEY Premium 30 días", "Participa gratis. El ganador se anuncia aquí.", int(time.time())+7*86400, "active", int(time.time())))
    c.commit(); c.close()


def old_keys_export():
    """Keys/subs from the old web DB left on this volume (miniapp.db,
    or newest backup zip). Only users/keys/codes/tg_users/bindings —
    no chat/presets/passwords. Admin-only download for GG migration."""
    import glob, zipfile
    tables = ("users", "keys", "codes", "tg_users", "device_key_bindings")
    def dump(path):
        c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        c.row_factory = sqlite3.Row
        try:
            have = {r[0] for r in c.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            if not ({"keys", "users"} & have):
                return None
            return {tb: [dict(r) for r in c.execute(f"SELECT * FROM {tb}")]
                    if tb in have else [] for tb in tables}
        finally:
            c.close()
    direct = os.path.join(DATA_DIR, "miniapp.db")
    if os.path.exists(direct):
        out = dump(direct)
        if out:
            return out
    for zpath in sorted(glob.glob(os.path.join(DATA_DIR, "backups", "*.zip")),
                        reverse=True):
        try:
            with zipfile.ZipFile(zpath) as zf:
                for name in zf.namelist():
                    if name.lower().endswith("miniapp.db"):
                        tmp = os.path.join(DATA_DIR, ".old-miniapp.db")
                        with open(tmp, "wb") as fh:
                            fh.write(zf.read(name))
                        try:
                            out = dump(tmp)
                        finally:
                            os.unlink(tmp)
                        if out:
                            return out
        except Exception:
            continue
    return None

def esc(s): return html.escape(str(s or ""))
def sign(v): return hmac.new(SECRET, v.encode(), hashlib.sha256).hexdigest()
def make_cookie():
    exp = str(int(time.time()) + 30*86400)
    return f"{exp}.{sign(exp)}"
def valid_cookie(v):
    try:
        exp, sig = v.split(".", 1)
        return int(exp) > time.time() and hmac.compare_digest(sig, sign(exp))
    except Exception:
        return False


CSS = """
*{box-sizing:border-box}body{margin:0;font-family:Inter,system-ui,Segoe UI,Roboto,Arial,sans-serif;background:#000;color:#fff;padding-bottom:118px}
a{color:#ff1f4d;text-decoration:none}.wrap{max-width:480px;margin:auto;padding:8px 20px 28px}
.top{max-width:480px;margin:auto;display:flex;align-items:center;gap:12px;padding:20px 20px 8px}.logo{width:46px;height:46px;border-radius:50%;background:#1a050a;border:1px solid #ff1f4d66;display:grid;place-items:center;font-size:23px}
.brand{font-weight:900;font-size:17px}.signed{color:#9ca3af;font-size:13px}.access{margin-left:auto;width:46px;height:46px;border-radius:50%;background:#ff1f4d;color:#fff;display:grid;place-items:center;font-size:20px;box-shadow:0 8px 24px #ff1f4d55}
h1{font-size:40px;line-height:1.05;margin:16px 0 10px;letter-spacing:-1px}.desc{color:#a3a3a3;line-height:1.55;font-size:15px}
.card{background:#101010;border:1px solid #ff1f4d2e;border-radius:32px;padding:22px;margin:16px 0;box-shadow:0 14px 34px #000}
.label{font-size:11px;letter-spacing:3px;text-transform:uppercase;color:#9ca3af;font-weight:800}
.badge{display:inline-block;background:#2a0a12;color:#ff5c7a;border:1px solid #ff1f4d55;border-radius:999px;padding:6px 12px;font-size:10px;letter-spacing:2px;font-weight:900}
.avatar{width:58px;height:58px;border-radius:50%;background:#2a0a12;border:1px solid #ff1f4d66;color:#ff5c7a;display:grid;place-items:center;font-size:26px;font-weight:900;flex:none}
.stats{display:grid;grid-template-columns:1fr 1fr;gap:14px}.stat{background:#101010;border:1px solid #262626;border-radius:28px;padding:20px}.big{font-size:30px;font-weight:900}
button,.btn{display:block;width:100%;padding:17px 20px;border:0;border-radius:999px;background:#ff1f4d;color:#fff;font-weight:900;cursor:pointer;text-decoration:none;text-align:center;font-size:16px;margin:12px 0;box-shadow:0 10px 26px #ff1f4d33}
.btn2{background:#1a1a1a;border:1px solid #333;color:#fff;box-shadow:none}.prize{font-size:24px;color:#ff1f4d;font-weight:900}.muted{color:#a3a3a3;font-size:14px;line-height:1.5}
input,select{width:100%;padding:16px 20px;margin:8px 0 14px;border-radius:999px;border:1px solid #333;background:#0a0a0a;color:#fff;font-size:16px}
textarea{width:100%;padding:16px 20px;margin:8px 0 14px;border-radius:26px;border:1px solid #333;background:#0a0a0a;color:#fff;font-size:16px}
.win{background:#2a0a12;border:1px solid #ff1f4d;border-radius:24px;padding:14px 18px;font-weight:900}
.msg{background:#1c1c1c;border:1px solid #ff1f4d55;border-radius:26px;padding:16px 20px;margin:12px 0}.err{background:#2a0a12}
.row{display:flex;gap:8px;flex-wrap:wrap}.row form{flex:1}table{width:100%;border-collapse:collapse}td,th{padding:8px;border-bottom:1px solid #262626;text-align:left}
.empty{text-align:center;padding:38px 22px}.empty .ico{width:72px;height:72px;margin:auto;border-radius:50%;background:#2a0a12;border:1px solid #ff1f4d55;display:grid;place-items:center;font-size:32px}
.bottom{position:fixed;left:14px;right:14px;bottom:14px;max-width:452px;margin:auto;background:#0b0b0bf2;border:1px solid #2a2a2a;border-radius:32px;display:grid;grid-template-columns:repeat(6,1fr);z-index:50;backdrop-filter:blur(14px);padding:8px 6px;box-shadow:0 18px 40px #000}
.bottom button{background:none;margin:0;padding:9px 1px 8px;border-radius:999px;color:#8b8b8b;font-size:9px;letter-spacing:.6px;box-shadow:none}.bottom button span{display:block;font-size:20px;margin-bottom:3px}.bottom button.on{color:#fff;background:#ff1f4d}
section{display:none}section.on{display:block}.step{display:flex;gap:14px;margin:16px 0;align-items:flex-start}.num{width:34px;height:34px;border-radius:50%;background:#ff1f4d;display:grid;place-items:center;font-weight:900;flex:none}
.search{border-radius:999px!important;padding-left:22px!important}
@media(min-width:700px){h1{font-size:48px}}
"""


def page(title, body):
    return f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>{esc(title)}</title><style>{CSS}</style></head><body>{body}</body></html>".encode()

def fmt_date(ts):
    return time.strftime("%d/%m/%Y %H:%M", time.localtime(ts)) if ts else "—"

# ---------------- Bot de Telegram (giveaways) ----------------
# Todos los botones verdes: style="success" (fondo verde de Telegram).
def green_btn(text, **kw):
    return {"text": text, "style": "success", **kw}

def is_bot_admin(uid):
    return uid in ADMIN_IDS

def active_count():
    try:
        c = db()
        n = c.execute("SELECT COUNT(*) FROM giveaways WHERE status='active' AND winner_entry IS NULL").fetchone()[0]
        c.close(); return n
    except Exception:
        return 0

def welcome_text(user):
    name = esc(user.get("first_name") or "amigo")
    if user.get("last_name"):
        name += " " + esc(user["last_name"])
    username = ("@" + esc(user["username"])) if user.get("username") else "sin @usuario"
    admin_line = "\n👑 <b>Admin</b> — tienes el botón Open Admin Panel abajo." if is_bot_admin(user.get("id")) else ""
    return (
        "🎁 <b>ZYN GIVEAWAY HUB</b>\n"
        "════════════════════\n"
        f"👋 ¡Bienvenido, <b>{name}</b>!\n\n"
        f"🆔 Tu ID: <code>{user.get('id')}</code>\n"
        f"👤 Usuario: {username}\n"
        f"🎁 Sorteos activos: <b>{active_count()}</b>{admin_line}\n\n"
        "Toca <b>Open Giveaway</b> para participar gratis. "
        "Los ganadores se anuncian en la web. ¡Suerte! 🍀"
    )

def welcome_keyboard(user):
    url = webapp_url()
    rows = []
    if url:
        rows.append([green_btn("🎁 Open Giveaway", web_app={"url": url + "/"})])
    rows.append([green_btn("🏆 Ver sorteos", callback_data="giveaways"),
                 green_btn("👤 Mi perfil", callback_data="profile")])
    if is_bot_admin(user.get("id")) and url:
        rows.append([green_btn("🛠️ Open Admin Panel", web_app={"url": url + "/admin"})])
    return {"inline_keyboard": rows}

def giveaways_text():
    c = db()
    gs = c.execute("SELECT * FROM giveaways ORDER BY status='active' DESC, id DESC LIMIT 10").fetchall()
    lines = ["🎁 <b>SORTEOS</b>\n"]
    for g in gs:
        n = c.execute("SELECT COUNT(*) FROM entries WHERE giveaway_id=?", (g["id"],)).fetchone()[0]
        estado = "🟢 ACTIVO" if g["status"] == "active" and not g["winner_entry"] else "🔴 CERRADO"
        lines.append(f"{estado} · <b>{esc(g['title'])}</b>\n🏆 Premio: {esc(g['prize'])}\n👥 {n} participantes · Termina: {fmt_date(g['ends_at'])}\n")
    c.close()
    return "\n".join(lines) if gs else "🎁 Todavía no hay sorteos."

def _strip_styles(obj):
    if isinstance(obj, dict):
        return {k: _strip_styles(v) for k, v in obj.items() if k != "style"}
    if isinstance(obj, list):
        return [_strip_styles(x) for x in obj]
    return obj

def tg_api(method, payload, timeout=30):
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{BOT_TOKEN}/{method}",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode())
        except Exception:
            return {"ok": False, "description": str(e)}
    except Exception as e:
        return {"ok": False, "description": str(e)}

def tg_send(chat_id, text, keyboard=None):
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
               "disable_web_page_preview": True}
    if keyboard:
        payload["reply_markup"] = keyboard
    res = tg_api("sendMessage", payload)
    if not res.get("ok") and keyboard:
        # Si Telegram rechazara el color, reenvía igual sin style (nunca sin mensaje).
        payload["reply_markup"] = _strip_styles(keyboard)
        res = tg_api("sendMessage", payload)
    return res

def handle_update(upd):
    msg = upd.get("message") or {}
    cb = upd.get("callback_query") or {}
    if cb:
        user = cb.get("from") or {}
        chat_id = ((cb.get("message") or {}).get("chat") or {}).get("id")
        tg_api("answerCallbackQuery", {"callback_query_id": cb["id"]})
        if not chat_id:
            return
        if cb.get("data") == "giveaways":
            tg_send(chat_id, giveaways_text(), welcome_keyboard(user))
        else:  # profile / cualquier otro: bienvenida personalizada otra vez
            tg_send(chat_id, welcome_text(user), welcome_keyboard(user))
        return
    if not msg:
        return
    user = msg.get("from") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    text = (msg.get("text") or "").strip()
    if not chat_id:
        return
    cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
    if cmd == "/admin":
        if is_bot_admin(user.get("id")):
            url = webapp_url()
            kb = {"inline_keyboard": [[green_btn("🛠️ Open Admin Panel", web_app={"url": url + "/admin"})]]} if url else welcome_keyboard(user)
            tg_send(chat_id, f"👑 <b>Admin Panel</b>\n👋 {esc(user.get('first_name') or '')} · 🆔 <code>{user.get('id')}</code>\nToca el botón para abrir el panel de la web (entra con tu Gmail + contraseña de admin).", kb)
        else:
            tg_send(chat_id, "🔒 El Admin Panel es solo para el admin.", welcome_keyboard(user))
    elif cmd in ("/sorteos", "/giveaways"):
        tg_send(chat_id, giveaways_text(), welcome_keyboard(user))
    else:  # /start y cualquier mensaje: bienvenida personalizada con su ID y nombre
        tg_send(chat_id, welcome_text(user), welcome_keyboard(user))

def bot_loop():
    tg_api("deleteWebhook", {"drop_pending_updates": False})
    offset = 0
    print("Bot giveaways: polling iniciado")
    while True:
        res = tg_api("getUpdates", {"offset": offset, "timeout": 25,
                                    "allowed_updates": ["message", "callback_query"]}, timeout=35)
        if not res.get("ok"):
            print("Bot giveaways: getUpdates error:", res.get("description"))
            time.sleep(5); continue
        for upd in res.get("result", []):
            offset = upd["update_id"] + 1
            try:
                handle_update(upd)
            except Exception as e:
                print("Bot giveaways: error en update:", e)

def start_bot():
    if not BOT_TOKEN:
        print("Bot giveaways: BOT_TOKEN no configurado, solo web")
        return
    threading.Thread(target=bot_loop, daemon=True).start()

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send_html(self, body, code=200, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        for k, v in (extra or {}).items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(body)
    def redirect(self, to, extra=None):
        self.send_response(302); self.send_header("Location", to)
        for k, v in (extra or {}).items(): self.send_header(k, v)
        self.end_headers()
    def form(self):
        n = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(n).decode()
        return {k: v[0] for k, v in parse_qs(raw).items()}
    def is_admin(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            if part.strip().startswith("zyn_admin="):
                return valid_cookie(part.strip()[10:])
        return False

    def do_GET(self):
        u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/api/health":
            return self.send_html(json.dumps({"ok": True, "admin_configured": bool(ADMIN_EMAIL and ADMIN_PASSWORD),
                                              "bot_configured": bool(BOT_TOKEN), "webapp_url": bool(webapp_url())}).encode())
        if u.path == "/admin":
            return self.admin(q)
        if u.path == "/admin/old-keys-export":
            if not self.is_admin(): return self.redirect("/admin")
            out = old_keys_export()
            if not out:
                return self.send_html(page("Sin DB vieja",
                    "<div class=wrap><div class=card>No se encontró la base "
                    "vieja (miniapp.db) en el volumen.</div></div>"), 404)
            data = json.dumps(out).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Disposition", "attachment; filename=zyn-old-keys.json")
            self.end_headers(); return self.wfile.write(data)
        if u.path == "/admin/export":
            if not self.is_admin(): return self.redirect("/admin")
            c = db(); rows = c.execute("SELECT g.title,e.name,e.contact,e.created_at FROM entries e JOIN giveaways g ON g.id=e.giveaway_id ORDER BY e.id").fetchall(); c.close()
            buf = io.StringIO(); w = csv.writer(buf); w.writerow(["sorteo","nombre","contacto","fecha"])
            for r in rows: w.writerow([r[0], r[1], r[2], fmt_date(r[3])])
            data = buf.getvalue().encode()
            self.send_response(200); self.send_header("Content-Type", "text/csv")
            self.send_header("Content-Disposition", "attachment; filename=participantes.csv")
            self.end_headers(); return self.wfile.write(data)
        # público — diseño exacto referencia giveawayhuby (oscuro/rojo, nav inferior 6)
        c = db()
        gs = c.execute("SELECT * FROM giveaways ORDER BY status='active' DESC, id DESC").fetchall()
        total_entries = c.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        cards = ""
        for g in gs:
            n = c.execute("SELECT COUNT(*) FROM entries WHERE giveaway_id=?", (g["id"],)).fetchone()[0]
            win = ""
            if g["winner_entry"]:
                w = c.execute("SELECT name FROM entries WHERE id=?", (g["winner_entry"],)).fetchone()
                if w: win = f"<div class=win>🏆 Winner: {esc(w[0])}</div>"
            form = ""
            if g["status"] == "active" and not g["winner_entry"]:
                form = f"""<form method=post action=/enter>
                <input type=hidden name=gid value={g['id']}>
                <input name=name placeholder='Your name' required maxlength=60>
                <input name=contact placeholder='Telegram @username or email' required maxlength=80>
                <button>🎁 Enter giveaway</button></form>"""
            cards += f"""<div class=card><span class=badge>{'ACTIVE' if g['status']=='active' and not g['winner_entry'] else 'CLOSED'}</span>
            <span class=muted> · {n} entries</span>
            <h2>{esc(g['title'])}</h2><div class=prize>{esc(g['prize'])}</div>
            <p class=muted>{esc(g['description'])}</p><p class=muted>Ends: {fmt_date(g['ends_at'])}</p>{win}{form}</div>"""
        c.close()
        msg = f"<div class='msg'>{esc(q['msg'])}</div>" if q.get("msg") else ""
        signin = """<div class=card><div class=label>Welcome back</div><h2 style='font-size:34px;margin:10px 0'>Sign in</h2>
        <form method=post action=/admin/login>
        <label class=label>Email</label><input name=email type=email required autocomplete=username placeholder='you@email.com'>
        <label class=label>Password</label><input name=password type=password required autocomplete=current-password placeholder='••••••••'>
        <p style='text-align:right'><a href='#'>Forgot password?</a></p>
        <button>Sign in</button></form>
        <p class=muted style='text-align:center'>New here? <a href='#' onclick="show('home');return false">Create account</a></p></div>"""
        body = f"""
        <div class=top><div class=logo>🎁</div><div><div class=brand>CPM Giveaway Hub</div><div class=signed>Signed out</div></div>
        <a class=access href='#' onclick="show('signin');return false" aria-label='Sign in'>↪</a></div>
        <div class=wrap>{msg}
        <section id=home class=on>
          <div class=label>Dashboard</div>
          <h1>Dashboard</h1>
          <p class=desc>Redeem drops, post to the feed and chat with the community.</p>
          <div class=card><div class=row style='align-items:center'><div class=avatar>G</div><div style='flex:1'><h2 style='margin:2px 0'>Guest</h2><div class=muted>Not signed in</div></div><span class=badge>INCOMPLETE</span></div></div>
          <div class=stats><div class=stat><div class=big>0</div><div class=label>Posts</div></div>
          <div class=stat><div class=big>0</div><div class=label>Messages</div></div></div>
          <button onclick="show('signin')">Redeem code</button>
          <button class=btn2 onclick="show('feed')">Community feed</button>
          <div class=card><div class=label>Getting started</div>
            <div class=step><div class=num>1</div><div><div class=muted>Set a username, country flag and a photo or preset avatar in Profile.</div></div></div>
            <div class=step><div class=num>2</div><div><div class=muted>Claim your code in Redeem, then copy the account details.</div></div></div>
            <div class=step><div class=num>3</div><div><div class=muted>Say hello in Live chat or share an update on the feed.</div></div></div>
          </div>
          <div class=label style='margin-top:26px'>Active giveaways</div>
          {cards or '<div class=card><p class=muted>No giveaways yet.</p></div>'}
        </section>
        <section id=profile><div class=label>Profile</div><h1>Profile</h1>
          <div class=card empty><div class=ico>👤</div><h2>You're browsing as a guest</h2><p class=muted>Sign in to see your profile, entries and rewards.</p>
          <button onclick="show('signin')">Sign in to continue</button></div></section>
        <section id=redeem><div class=label>Redeem</div><h1>Redeem code</h1>{signin}</section>
        <section id=feed><div class=label>Community</div><h1>Feed</h1>
          <input class=search placeholder='Search posts or people…'>
          <div class=card empty><div class=ico>💬</div><h2>No posts yet</h2><p class=muted>Be the first to share something with the community</p></div></section>
        <section id=chat><div class=label>Chat</div><h1>Chat</h1>{signin}</section>
        <section id=news><div class=label>Announcements</div><h1>News</h1>
          <div class=card empty><div class=ico>📰</div><h2>No news yet</h2><p class=muted>Announcements will appear here</p></div></section>
        <section id=signin>{signin}</section>
        <p class=muted style='text-align:center'><a href=/admin>Admin</a> · ZYN</p>
        </div>
        <nav class=bottom>
          <button data-t=home class=on onclick="show('home')"><span>⌂</span>HOME</button>
          <button data-t=profile onclick="show('profile')"><span>👤</span>PROFILE</button>
          <button data-t=redeem onclick="show('redeem')"><span>🎟️</span>REDEEM</button>
          <button data-t=feed onclick="show('feed')"><span>▦</span>FEED</button>
          <button data-t=chat onclick="show('chat')"><span>💬</span>CHAT</button>
          <button data-t=news onclick="show('news')"><span>📰</span>NEWS</button>
        </nav>
        <script>
        function show(id){{document.querySelectorAll('section').forEach(x=>x.classList.toggle('on',x.id===id));
        document.querySelectorAll('.bottom button').forEach(x=>x.classList.toggle('on',x.dataset.t===id));window.scrollTo(0,0)}}
        </script>"""
        self.send_html(page("CPM Giveaway Hub", body))

    def admin(self, q):
        if not self.is_admin():
            err = "<div class='msg err'>Gmail o contraseña incorrectos.</div>" if q.get("err") else ""
            body = f"""<div class=wrap style='max-width:420px;margin-top:8vh'><div class=card>
            <div class=label>Admin</div><h2 style='font-size:34px'>Sign in</h2>{err}
            <form method=post action=/admin/login>
            <label class=label>Gmail</label><input name=email type=email required autocomplete=username>
            <label class=label>Admin password</label><input name=password type=password required autocomplete=current-password>
            <button>Sign in</button></form></div></div>"""
            return self.send_html(page("Admin — ZYN Giveaway", body))
        c = db()
        gs = c.execute("SELECT * FROM giveaways ORDER BY id DESC").fetchall()
        total_e = c.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        rows = ""
        for g in gs:
            entries = c.execute("SELECT * FROM entries WHERE giveaway_id=? ORDER BY id DESC", (g["id"],)).fetchall()
            win_name = ""
            if g["winner_entry"]:
                w = c.execute("SELECT name,contact FROM entries WHERE id=?", (g["winner_entry"],)).fetchone()
                if w: win_name = f"🏆 {esc(w[0])} ({esc(w[1])})"
            erows = "".join(f"<tr><td>{esc(e['name'])}</td><td>{esc(e['contact'])}</td><td>{fmt_date(e['created_at'])}</td>"
                            f"<td><form method=post action=/admin/entry/delete><input type=hidden name=id value={e['id']}><button class=btn2>🗑️</button></form></td></tr>" for e in entries)
            rows += f"""<div class=card style='margin:14px 0'><h3>{esc(g['title'])} — <span class=prize>{esc(g['prize'])}</span></h3>
            <p class=muted>{g['status']} · {len(entries)} participantes · termina {fmt_date(g['ends_at'])} {win_name}</p>
            <div class=row>
              <form method=post action=/admin/draw><input type=hidden name=id value={g['id']}><button>🎲 Elegir ganador</button></form>
              <form method=post action=/admin/toggle><input type=hidden name=id value={g['id']}><button class=btn2>{'Cerrar' if g['status']=='active' else 'Abrir'}</button></form>
              <form method=post action=/admin/delete onsubmit="return confirm('¿Borrar sorteo y participantes?')"><input type=hidden name=id value={g['id']}><button class=btn2>🗑️ Borrar</button></form>
            </div>
            <details><summary>Participantes ({len(entries)})</summary><table>{erows or '<tr><td>Sin participantes</td></tr>'}</table></details>
            <details><summary>Editar</summary><form method=post action=/admin/save>
              <input type=hidden name=id value={g['id']}>
              <input name=title value="{esc(g['title'])}" required><input name=prize value="{esc(g['prize'])}" required>
              <textarea name=description>{esc(g['description'])}</textarea>
              <label class=muted>Días restantes</label><input name=days type=number value=7 min=0>
              <button>Guardar</button></form></details></div>"""
        c.close()
        msg = f"<div class=msg>{esc(q['msg'])}</div>" if q.get("msg") else ""
        body = f"""<div class=top><div class=logo>🎁</div><div><div class=brand>CPM Giveaway Hub</div><div class=signed>Admin Panel</div></div></div><div class=wrap>{msg}
        <div class=stats><div class=card><div class=big>{len(gs)}</div>Sorteos</div>
        <div class=card><div class=big>{total_e}</div>Participantes</div>
        <div class=card><a class=btn href=/admin/export>⬇️ Exportar CSV</a><br><br><a class='btn btn2' href=/admin/old-keys-export>🔑 Keys/subs viejas (migración GG)</a><br><br><a class='btn btn2' href=/admin/logout>Salir</a></div></div>
        <div class=card style='margin:14px 0'><h3>➕ Nuevo sorteo</h3><form method=post action=/admin/save>
        <input name=title placeholder='Título' required><input name=prize placeholder='Premio' required>
        <textarea name=description placeholder='Descripción'></textarea>
        <label class=muted>Dura (días)</label><input name=days type=number value=7 min=0>
        <button>Crear sorteo</button></form></div>{rows}</div>"""
        self.send_html(page("Admin — ZYN Giveaway", body))

    def do_POST(self):
        u = urlparse(self.path); f = self.form()
        if u.path == "/enter":
            name, contact = f.get("name","").strip(), f.get("contact","").strip().lower()
            if not name or not contact: return self.redirect("/?msg=" + quote("Completa nombre y contacto"))
            c = db()
            g = c.execute("SELECT * FROM giveaways WHERE id=? AND status='active'", (f.get("gid"),)).fetchone()
            if not g: c.close(); return self.redirect("/?msg=" + quote("Sorteo cerrado"))
            try:
                c.execute("INSERT INTO entries(giveaway_id,name,contact,created_at) VALUES(?,?,?,?)",
                          (g["id"], name, contact, int(time.time()))); c.commit()
                msg = "✅ Ya estás participando. ¡Suerte!"
            except sqlite3.IntegrityError:
                msg = "⚠️ Ya participaste en este sorteo con ese contacto."
            c.close(); return self.redirect("/?msg=" + quote(msg))
        if u.path == "/admin/login":
            ok = (ADMIN_EMAIL and ADMIN_PASSWORD and f.get("email","").strip().lower() == ADMIN_EMAIL
                  and hmac.compare_digest(f.get("password",""), ADMIN_PASSWORD))
            if not ok: return self.redirect("/admin?err=1")
            return self.redirect("/admin", {"Set-Cookie": f"zyn_admin={make_cookie()}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000"})
        if u.path == "/admin/logout":
            return self.redirect("/admin", {"Set-Cookie": "zyn_admin=; Path=/; Max-Age=0"})
        if not self.is_admin(): return self.redirect("/admin")
        c = db()
        if u.path == "/admin/save":
            ends = int(time.time()) + int(f.get("days") or 7) * 86400
            if f.get("id"):
                c.execute("UPDATE giveaways SET title=?,prize=?,description=?,ends_at=? WHERE id=?",
                          (f["title"], f["prize"], f.get("description",""), ends, f["id"]))
            else:
                c.execute("INSERT INTO giveaways(title,prize,description,ends_at,status,created_at) VALUES(?,?,?,?,?,?)",
                          (f["title"], f["prize"], f.get("description",""), ends, "active", int(time.time())))
            c.commit(); msg = "✅ Sorteo guardado"
        elif u.path == "/admin/draw":
            es = c.execute("SELECT id,name FROM entries WHERE giveaway_id=?", (f["id"],)).fetchall()
            if not es: msg = "⚠️ Sin participantes todavía"
            else:
                w = random.choice(es)
                c.execute("UPDATE giveaways SET winner_entry=?,status='closed' WHERE id=?", (w["id"], f["id"])); c.commit()
                msg = f"🏆 Ganador: {w['name']}"
        elif u.path == "/admin/toggle":
            c.execute("UPDATE giveaways SET status=CASE status WHEN 'active' THEN 'closed' ELSE 'active' END WHERE id=?", (f["id"],)); c.commit(); msg = "✅ Estado cambiado"
        elif u.path == "/admin/delete":
            c.execute("DELETE FROM entries WHERE giveaway_id=?", (f["id"],))
            c.execute("DELETE FROM giveaways WHERE id=?", (f["id"],)); c.commit(); msg = "🗑️ Sorteo borrado"
        elif u.path == "/admin/entry/delete":
            c.execute("DELETE FROM entries WHERE id=?", (f["id"],)); c.commit(); msg = "🗑️ Participante borrado"
        else:
            msg = "?"
        c.close(); self.redirect("/admin?msg=" + quote(msg))

if __name__ == "__main__":
    init()
    start_bot()
    port = int(os.environ.get("PORT", "8080"))
    print(f"ZYN Giveaway Hub en :{port} db={DB} admin={'sí' if ADMIN_EMAIL and ADMIN_PASSWORD else 'NO configurado'} bot={'sí' if BOT_TOKEN else 'NO configurado'}")
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()
