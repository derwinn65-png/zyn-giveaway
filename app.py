#!/usr/bin/env python3
"""ZYN Giveaway Hub — sorteos con panel admin (Gmail + contraseña) + bot Telegram.
Sin dependencias: solo librería estándar. DB SQLite en /data si existe.
Variables: ADMIN_EMAILS (primer correo = admin), ADMIN_PASSWORD, SECRET_KEY, PORT,
BOT_TOKEN (bot nuevo de giveaways), ADMIN_IDS (IDs Telegram admin, separados por coma),
WEBAPP_URL (URL pública de esta web; si falta se usa RAILWAY_PUBLIC_DOMAIN).
"""
import csv, hashlib, re, hmac, html, io, json, os, random, secrets, sqlite3, threading, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, quote

DATA_DIR = "/data" if os.path.isdir("/data") else os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(DATA_DIR, "giveaway.db")
SECRET = os.environ.get("SECRET_KEY", "").encode() or secrets.token_bytes(32)
def _clean(v):
    return (v or "").strip().strip('"').strip("'").strip()
ADMIN_EMAILS = {_clean(x).lower() for x in
                (os.environ.get("ADMIN_EMAILS", "") + "," + os.environ.get("ADMIN_EMAIL", "")).replace(";", ",").split(",")
                if _clean(x)}
ADMIN_EMAIL = next(iter(ADMIN_EMAILS), "")
ADMIN_PASSWORD = _clean(os.environ.get("ADMIN_PASSWORD", ""))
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
    c = sqlite3.connect(DB, timeout=15); c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA busy_timeout=15000")
    c.execute("PRAGMA synchronous=NORMAL")
    return c

def clean_color(v, default=""):
    v=(v or "").strip()
    return v if re.fullmatch(r"#[0-9a-fA-F]{6}", v) else default

def rich_text(v):
    out=esc(v)
    colors={"red":"#ff2e63","pink":"#ff5c7a","orange":"#ff8a00","gold":"#ffc400","yellow":"#ffe600",
            "green":"#00e676","cyan":"#00e5ff","blue":"#2979ff","purple":"#b388ff","violet":"#7c4dff","white":"#ffffff"}
    for name,hexv in colors.items():
        out=re.sub(r"\["+name+r"\](.*?)\[/"+name+r"\]",
                   lambda m, h=hexv: f"<span style='color:{h};font-weight:800'>{m.group(1)}</span>",
                   out, flags=re.I|re.S)
    out=re.sub(r"\[(#[0-9a-fA-F]{6})\](.*?)\[/#\]",
               r"<span style='color:\1;font-weight:800'>\2</span>", out, flags=re.S)
    out=re.sub(r"\[rainbow\](.*?)\[/rainbow\]",
               r"<span class=rainbow-text>\1</span>", out, flags=re.I|re.S)
    out=re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out, flags=re.S)
    return out.replace("\n","<br>")

def color_field(name, label, value="#ff2e63"):
    value=clean_color(value,"#ff2e63")
    swatches="".join(
        f"<button type=button class=swatch style='background:{c}' title='{c}' "
        f"onclick=\"var l=this.closest('label');l.querySelector('input[type=color]').value='{c}';"
        f"l.querySelector('.color-preview').style.color='{c}'\"></button>"
        for c in ["#ff2e63","#ff8a00","#ffc400","#00e676","#00e5ff","#2979ff","#b388ff","#ffffff"])
    return (f"<label class=color-label><span class=color-preview style='color:{value}'>{label}</span>"
            f"<span class=color-row><input type=color name={name} value='{value}' "
            f"oninput=\"this.closest('label').querySelector('.color-preview').style.color=this.value\">{swatches}</span></label>")

def init():
    c = db()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS giveaways(
      id INTEGER PRIMARY KEY, title TEXT, prize TEXT, description TEXT,
      image TEXT DEFAULT '', ends_at INTEGER DEFAULT 0, status TEXT DEFAULT 'active',
      winner_entry INTEGER, created_at INTEGER);
    CREATE TABLE IF NOT EXISTS posts(
      id INTEGER PRIMARY KEY, name TEXT, country TEXT DEFAULT '', avatar TEXT DEFAULT '',
      body TEXT, created_at INTEGER);
    CREATE TABLE IF NOT EXISTS chat(
      id INTEGER PRIMARY KEY, name TEXT, country TEXT DEFAULT '', avatar TEXT DEFAULT '',
      body TEXT, created_at INTEGER);
    CREATE TABLE IF NOT EXISTS redeem_codes(
      id INTEGER PRIMARY KEY, code TEXT UNIQUE, reward TEXT, claimed_by TEXT DEFAULT '',
      claimed_at INTEGER DEFAULT 0, created_at INTEGER);
    CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE IF NOT EXISTS users(
      id INTEGER PRIMARY KEY, email TEXT UNIQUE, pass_hash TEXT,
      username TEXT DEFAULT '', country TEXT DEFAULT '', bio TEXT DEFAULT '',
      avatar TEXT DEFAULT '', created_at INTEGER);
    CREATE TABLE IF NOT EXISTS entries(
      id INTEGER PRIMARY KEY, giveaway_id INTEGER, name TEXT, contact TEXT,
      created_at INTEGER, UNIQUE(giveaway_id, contact));
    CREATE INDEX IF NOT EXISTS idx_entries_giveaway ON entries(giveaway_id);
    CREATE INDEX IF NOT EXISTS idx_posts_created ON posts(created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_chat_created ON chat(created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
    """)
    cols={r[1] for r in c.execute("PRAGMA table_info(giveaways)")}
    for col,ddl in [("title_color","TEXT DEFAULT '#ffffff'"),("prize_color","TEXT DEFAULT '#ff2e63'"),
                    ("desc_color","TEXT DEFAULT '#a8a8a8'")]:
        if col not in cols:
            c.execute(f"ALTER TABLE giveaways ADD COLUMN {col} {ddl}")
    for _t in ("posts","chat"):
        _cols={r[1] for r in c.execute(f"PRAGMA table_info({_t})")}
        if "owner" not in _cols:
            c.execute(f"ALTER TABLE {_t} ADD COLUMN owner INTEGER DEFAULT 0")
    try:
        _r=c.execute("SELECT v FROM settings WHERE k='admin_profile'").fetchone()
        _on=(json.loads(_r[0]).get("username","") if _r else "").strip()
        if _on:
            for _t in ("posts","chat"):
                c.execute(f"UPDATE {_t} SET owner=1 WHERE lower(name)=lower(?)",(_on,))
    except Exception:
        pass
    if c.execute("SELECT COUNT(*) FROM giveaways").fetchone()[0] == 0:
        c.execute("INSERT INTO giveaways(title,prize,description,ends_at,status,created_at) VALUES(?,?,?,?,?,?)",
                  ("ZYN Giveaway", "1 Premium KEY (30 days)", "Enter for free. The winner is announced here.", int(time.time())+7*86400, "active", int(time.time())))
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
def hash_pw(pw):
    salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200000).hex()
    return f"{salt}${h}"
def check_pw(pw, stored):
    try:
        salt, h = stored.split("$", 1)
        calc = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200000).hex()
        return hmac.compare_digest(calc, h)
    except Exception:
        return False
def valid_cookie(v):
    try:
        exp, sig = v.split(".", 1)
        return int(exp) > time.time() and hmac.compare_digest(sig, sign(exp))
    except Exception:
        return False


CSS = """
*{box-sizing:border-box}body{margin:0;font-family:Inter,system-ui,-apple-system,Segoe UI,Roboto,Arial,sans-serif;background:#050505;color:#f5f5f5;padding-bottom:72px;background-image:radial-gradient(120% 340px at 50% 0,#3d0714 0,#1a0309 45%,#050505 78%)}
a{color:#ff2e63;text-decoration:none}.wrap{max-width:480px;margin:auto;padding:20px 14px 24px}
.top{max-width:480px;margin:auto;display:flex;align-items:center;gap:11px;padding:11px 14px 10px;border-bottom:1px solid #2a2a2a;background:rgba(5,5,5,.72)}
.logo svg{width:19px;height:19px}.logo{width:36px;height:36px;border-radius:8px;background:#16040a;border:1px solid #ff2e63;display:grid;place-items:center;color:#ff2e63;box-shadow:0 0 18px #ff2e6344;flex:none}
.brand{font-weight:800;font-size:14px}.signed{color:#a8a8a8;font-size:12px;margin-top:2px;max-width:250px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.access{margin-left:auto;width:46px;height:36px;min-height:36px;padding:0;border-radius:8px;background:transparent;border:1px solid #333;color:#ddd;display:grid;place-items:center;cursor:pointer;flex:none}
.access svg{width:18px;height:18px}.access.pink{background:#ff0f4f;border-color:#ff0f4f;color:#fff}
.eyebrow{font-size:10px;letter-spacing:3px;text-transform:uppercase;color:#ff5c7a;font-weight:600}
h1{font-size:24px;line-height:1.18;margin:8px 0 8px;font-weight:800;letter-spacing:-.3px}
.desc{color:#b5b5b5;line-height:1.45;font-size:14px;margin:0 0 16px}
.card{background:rgba(16,16,18,.92);border:1px solid #3a1220;border-radius:12px;padding:14px;margin:10px 0;box-shadow:0 10px 30px rgba(0,0,0,.55)}
.label{font-size:10px;letter-spacing:2.2px;text-transform:uppercase;color:#b5b5b5;font-weight:600}
.badge{margin-left:auto;background:transparent;color:#c9c9c9;border:1px solid #3a3a3a;border-radius:999px;padding:5px 10px;font-size:9px;letter-spacing:1.6px;font-weight:700;flex:none}
.avatar{width:54px;height:54px;border-radius:50%;background-color:#1d1d20;border:1px solid #3a3a3a;color:#ff5c7a;display:grid;place-items:center;font-size:22px;font-weight:700;flex:none;overflow:hidden;background-size:cover;background-position:center;background-repeat:no-repeat}
.avatar.sm{width:40px;height:40px;font-size:16px}
.crop-overlay{position:fixed;inset:0;background:rgba(0,0,0,.88);z-index:200;display:none;align-items:center;justify-content:center;padding:18px}
.crop-overlay.on{display:flex}
.crop-card{width:100%;max-width:360px;background:#101012;border:1px solid #3a1220;border-radius:16px;padding:18px;text-align:center;box-shadow:0 20px 60px rgba(0,0,0,.7)}
.crop-card h2{margin:0 0 6px;font-size:19px}
.crop-view{width:260px;height:260px;max-width:78vw;aspect-ratio:1;margin:14px auto;border-radius:50%;overflow:hidden;border:2px solid #ff2e63;background:#17171a;touch-action:none;cursor:grab}
.crop-view:active{cursor:grabbing}
.crop-view canvas{width:100%;height:100%;display:block}
.crop-card input[type=range]{height:28px;padding:0;margin:4px 0 8px;accent-color:#ff0f4f}
.stats{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:10px 0}
.stat{background:rgba(16,16,18,.92);border:1px solid #2c2c2c;border-radius:11px;padding:12px;display:flex;gap:11px;align-items:center}
.stat .ic svg{width:19px;height:19px}.stat .ic{width:37px;height:37px;border-radius:8px;background:#330a16;color:#ff5c7a;display:grid;place-items:center;flex:none}
.big{font-size:17px;font-weight:800;color:#ff2e63;line-height:1}.stat .label{margin-top:4px;letter-spacing:1.8px;font-size:9px}
button,.btn{display:flex;align-items:center;justify-content:center;gap:7px;width:100%;height:38px;min-height:38px;padding:0 12px;border:1px solid #ff0f4f;border-radius:8px;background:#ff0f4f;color:#fff;font-weight:700;cursor:pointer;text-decoration:none;text-align:center;font-size:14px;line-height:1;white-space:nowrap;margin:0;box-shadow:0 6px 18px rgba(255,15,79,.32);font-family:inherit}button svg,.btn svg{width:17px;height:17px;flex:none}
.btn2{background:rgba(14,14,16,.9);border:1px solid #333;color:#f5f5f5;box-shadow:none}
.duo{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:10px 0}
.prize{font-size:18px;color:#ff2e63;font-weight:800}.muted{color:#a8a8a8;font-size:13px;line-height:1.45}
input,select,textarea{width:100%;height:40px;padding:0 12px;margin:6px 0 12px;border-radius:8px;border:1px solid #333;background:#17171a;color:#fff;font-size:14px;font-family:inherit;outline:none}
textarea{height:auto;min-height:72px;padding:10px 12px}input:focus,textarea:focus,select:focus{border-color:#ff2e63}
.code-input{text-align:center;letter-spacing:5px;font-size:16px;text-transform:uppercase;height:46px;padding:0 12px}
.win{background:#2a0a12;border:1px solid #ff2e63;border-radius:9px;padding:11px 13px;font-size:14px;font-weight:800}
.msg{background:#17171a;border:1px solid #ff2e6355;border-radius:9px;padding:11px 13px;margin:10px 0;font-size:14px}.err{background:#2a0a12}
.row{display:flex;gap:10px;flex-wrap:wrap}.row form{flex:1}table{width:100%;border-collapse:collapse}td,th{padding:8px;border-bottom:1px solid #2a2a2a;text-align:left}
.stepbox{background:#17171a;border:1px solid #2c2c2c;border-radius:9px;padding:11px 13px;color:#bdbdbd;font-size:13.5px;line-height:1.45;margin:9px 0}
.gs-title{display:flex;align-items:center;gap:8px;font-weight:800;font-size:14px;margin-bottom:2px;color:#fff}
.gs-title svg{color:#ff2e63;width:17px;height:17px}
.bottom{position:fixed;left:0;right:0;bottom:0;background:rgba(8,8,9,.97);border-top:1px solid #262626;display:grid;grid-template-columns:repeat(6,1fr);z-index:50;padding:7px 2px calc(7px + env(safe-area-inset-bottom))}
.bottom button{background:none;border:0;margin:0;padding:1px;color:#bdbdbd;font-size:9px;letter-spacing:1px;font-weight:600;box-shadow:none;flex-direction:column;gap:3px;border-radius:0;height:auto;min-height:0}
.bottom button svg{width:20px;height:20px}.bottom button.on{color:#ff2e63}
section{display:none}section.on{display:block}
.presets{display:grid;grid-template-columns:repeat(6,1fr);gap:10px;margin-top:12px}
.preset{aspect-ratio:1;border-radius:50%;display:grid;place-items:center;font-size:22px;cursor:pointer;border:2px solid transparent;color:#fff}
.preset.sel{border-color:#fff}
.post-head{display:flex;gap:10px;align-items:center}.post-name{font-weight:800;font-size:14px}.post-date{color:#9a9a9a;font-size:12px}
.reacts{display:flex;gap:7px;flex-wrap:wrap;margin-top:10px}
.react{width:auto;height:30px;min-height:30px;padding:0 11px;border-radius:999px;background:transparent;border:1px solid #333;color:#ddd;box-shadow:none;font-size:13px}
.chatbox{background:rgba(13,13,15,.94);border:1px solid #3a1220;border-radius:12px;padding:14px 12px 12px;margin-top:10px}
.bubble{max-width:74%;background:#1b1b1e;border-radius:9px;padding:8px 11px;margin:0 0 10px}
.bubble .who{font-weight:800;font-size:12.5px}.bubble .when{color:#9a9a9a;font-weight:400;font-size:11.5px;margin-left:6px}
.bubble .txt{margin-top:2px;font-size:14px}
.msgrow{display:flex;gap:9px;align-items:flex-start}.msgrow.mine{flex-direction:row-reverse}
.msgrow.mine .bubble{background:#3d0a18}
.chat-form{display:flex;gap:9px;margin-top:6px}.chat-form input{margin:0;flex:1}
.send{width:42px;flex:none;padding:0;height:40px;min-height:40px}
.post-form{display:flex;gap:10px}.post-form textarea{margin:0;min-height:72px;resize:vertical}
.news-box{background:rgba(16,16,18,.92);border:1px solid #2c2c2c;border-radius:9px;padding:13px 14px;color:#c9c9c9;font-size:14px}
svg{display:block;stroke-linecap:round;stroke-linejoin:round}
.rainbow-text{background:linear-gradient(90deg,#ff2e63,#ff8a00,#ffe600,#00e676,#00e5ff,#7c4dff,#ff2e63);background-size:200% 100%;-webkit-background-clip:text;background-clip:text;color:transparent;font-weight:900;animation:rainbow-move 3s linear infinite}
@keyframes rainbow-move{to{background-position:200% 0}}
.admin-hero{background:linear-gradient(135deg,#2a0a2e,#16040a 55%,#04202a);border:1px solid #ff2e6355;border-radius:14px;padding:16px;margin:10px 0}
.admin-hero h1{margin:0;font-size:26px}
.admin-nav{display:flex;gap:8px;overflow-x:auto;padding:4px 0 10px;scrollbar-width:none}
.admin-nav a{flex:none;padding:8px 12px;border:1px solid #333;border-radius:999px;color:#fff;background:#141416;font-size:12px;font-weight:800}
.admin-grid{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:10px 0}
.stat-card{border-radius:12px;padding:14px;border:1px solid #333;background:#111113}
.stat-card .num{font-size:26px;font-weight:900;line-height:1}
.stat-card .lab{font-size:10px;letter-spacing:2px;text-transform:uppercase;color:#bbb;margin-top:6px}
.c-pink{color:#ff5c7a}.c-cyan{color:#00e5ff}.c-gold{color:#ffc400}.c-green{color:#00e676}.c-violet{color:#b388ff}.c-blue{color:#5aa2ff}.c-orange{color:#ff8a00}
.color-label{display:block;margin:8px 0 12px;font-size:13px;font-weight:800}
.color-row{display:flex;align-items:center;gap:8px;margin-top:7px;flex-wrap:wrap}
.color-row input[type=color]{width:52px;height:38px;padding:2px;margin:0;flex:none;cursor:pointer}
.swatch{width:30px;height:30px;min-height:30px;padding:0;border-radius:50%;border:2px solid #ffffff55;box-shadow:none;flex:none}
.help{font-size:12px;color:#aaa;line-height:1.6;background:#141416;border:1px dashed #444;border-radius:9px;padding:10px 12px;margin:8px 0}
.help code{color:#00e5ff}
.owner-tag{display:inline-flex;align-items:center;vertical-align:middle;margin-left:7px;padding:3px 8px;border-radius:999px;background:#fff;color:#111;border:1px solid #ff2e63;font-size:9px;font-weight:900;letter-spacing:1.2px;line-height:1;white-space:nowrap}.contact-admin{margin:10px 0;background:#fff!important;color:#111!important;border-color:#fff!important;box-shadow:none!important}.badge2{display:inline-block;padding:3px 9px;border-radius:999px;font-size:10px;font-weight:900;letter-spacing:1px}
.badge-active{background:#06351f;color:#00e676;border:1px solid #00e67666}
.badge-closed{background:#35101c;color:#ff5c7a;border:1px solid #ff2e6366}
.db-table td:first-child{color:#00e5ff;font-weight:800}
"""


OWNER_TAG = "<span class=owner-tag>OWNER</span>"
CONTACT_ADMIN_URL = "https://t.me/ZynOficial"
def owner_name():
    try:
        c=db(); r=c.execute("SELECT v FROM settings WHERE k='admin_profile'").fetchone(); c.close()
        return (json.loads(r[0]).get("username","") if r else "").strip()
    except Exception:
        return ""
def is_owner_name(name, owner_flag=0):
    on=owner_name()
    return bool(owner_flag) or bool(on and str(name or "").strip().lower()==on.lower())
def name_with_owner(name, owner_flag=0):
    return esc(name) + (OWNER_TAG if is_owner_name(name, owner_flag) else "")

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
    name = esc(user.get("first_name") or "friend")
    if user.get("last_name"):
        name += " " + esc(user["last_name"])
    username = ("@" + esc(user["username"])) if user.get("username") else "no @username"
    admin_line = "\n👑 <b>OWNER</b> — you have the Open Admin Panel button below." if user.get("id")==OWNER_ID else ("\n👑 <b>Admin</b> — you have the Open Admin Panel button below." if is_bot_admin(user.get("id")) else "")
    return (
        "🎁 <b>ZYN GIVEAWAY HUB</b>\n"
        "════════════════════\n"
        f"👋 Welcome, <b>{name}</b>!\n\n"
        f"🆔 Your ID: <code>{user.get('id')}</code>\n"
        f"👤 Username: {username}\n"
        f"🎁 Active giveaways: <b>{active_count()}</b>{admin_line}\n\n"
        "Tap <b>Open Giveaway</b> to enter for free. "
        "Winners are announced on the website. Good luck! 🍀"
    )

def welcome_keyboard(user):
    url = webapp_url()
    rows = []
    if url:
        rows.append([green_btn("🎁 Open Giveaway", web_app={"url": url + "/"})])
    rows.append([green_btn("🏆 View giveaways", callback_data="giveaways"),
                 green_btn("👤 My profile", callback_data="profile")])
    rows.append([green_btn("💬 Contact admin", url="https://t.me/ZynOficial")])
    if is_bot_admin(user.get("id")) and url:
        rows.append([green_btn("🛠️ Open Admin Panel", web_app={"url": url + "/admin"})])
    return {"inline_keyboard": rows}

def giveaways_text():
    c = db()
    gs = c.execute("SELECT * FROM giveaways ORDER BY status='active' DESC, id DESC LIMIT 10").fetchall()
    lines = ["🎁 <b>GIVEAWAYS</b>\n"]
    for g in gs:
        n = c.execute("SELECT COUNT(*) FROM entries WHERE giveaway_id=?", (g["id"],)).fetchone()[0]
        estado = "🟢 ACTIVE" if g["status"] == "active" and not g["winner_entry"] else "🔴 CLOSED"
        lines.append(f"{estado} · <b>{esc(g['title'])}</b>\n🏆 Prize: {esc(g['prize'])}\n👥 {n} entries · Ends: {fmt_date(g['ends_at'])}\n")
    c.close()
    return "\n".join(lines) if gs else "🎁 No giveaways yet."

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
            tg_send(chat_id, f"👑 <b>Admin Panel</b>\n👋 {esc(user.get('first_name') or '')} · 🆔 <code>{user.get('id')}</code>\nTap the button to open the web panel (sign in with your admin Gmail + password).", kb)
        else:
            tg_send(chat_id, "🔒 The Admin Panel is for the admin only.", welcome_keyboard(user))
    elif cmd in ("/sorteos", "/giveaways"):
        tg_send(chat_id, giveaways_text(), welcome_keyboard(user))
    else:  # /start y cualquier mensaje: bienvenida personalizada con su ID y nombre
        tg_send(chat_id, welcome_text(user), welcome_keyboard(user))

def bot_loop():
    tg_api("deleteWebhook", {"drop_pending_updates": False})
    offset = 0
    print("Giveaway bot: polling started")
    while True:
        res = tg_api("getUpdates", {"offset": offset, "timeout": 25,
                                    "allowed_updates": ["message", "callback_query"]}, timeout=35)
        if not res.get("ok"):
            print("Giveaway bot: getUpdates error:", res.get("description"))
            time.sleep(5); continue
        for upd in res.get("result", []):
            offset = upd["update_id"] + 1
            try:
                handle_update(upd)
            except Exception as e:
                print("Giveaway bot: update error:", e)

def start_bot():
    if not BOT_TOKEN:
        print("Giveaway bot: BOT_TOKEN not configured, web only")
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
        items = extra.items() if isinstance(extra, dict) else (extra or [])
        for k, v in items: self.send_header(k, v)
        self.end_headers()
    def form(self):
        n = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(n).decode()
        return {k: v[0] for k, v in parse_qs(raw).items()}
    def cookie(self, name):
        for part in (self.headers.get("Cookie") or "").split(";"):
            part = part.strip()
            if part.startswith(name + "="):
                return part[len(name)+1:]
        return ""
    def is_admin(self):
        return valid_cookie(self.cookie("zyn_admin"))
    def current_user(self):
        if self.is_admin():
            prof = {}
            try:
                c = db()
                r = c.execute("SELECT v FROM settings WHERE k='admin_profile'").fetchone()
                c.close()
                if r: prof = json.loads(r[0])
            except Exception:
                prof = {}
            return {"id": 0, "email": ADMIN_EMAIL, "is_admin": True,
                    "username": prof.get("username", ""), "country": prof.get("country", ""),
                    "bio": prof.get("bio", ""), "avatar": prof.get("avatar", "")}
        v = self.cookie("zyn_user")
        try:
            uid, exp, sig = v.split(".", 2)
            if int(exp) <= time.time() or not hmac.compare_digest(sig, sign(f"user:{uid}:{exp}")):
                return None
        except Exception:
            return None
        c = db()
        r = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        c.close()
        if not r: return None
        return {"id": r["id"], "email": r["email"], "is_admin": False,
                "username": r["username"], "country": r["country"],
                "bio": r["bio"], "avatar": r["avatar"]}

    def do_GET(self):
        u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/api/health":
            return self.send_html(json.dumps({"ok": True, "admin_configured": bool(ADMIN_EMAIL and ADMIN_PASSWORD),
                                              "bot_configured": bool(BOT_TOKEN), "webapp_url": bool(webapp_url())}).encode())
        if u.path == "/admin":
            return self.admin(q)
        if u.path == "/admin/old-keys-export":
            if not self.is_admin(): return self.redirect("/?tab=signin")
            out = old_keys_export()
            if not out:
                return self.send_html(page("No old DB",
                    "<div class=wrap><div class=card>The old database "
                    "(miniapp.db) was not found in the volume.</div></div>"), 404)
            data = json.dumps(out).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Disposition", "attachment; filename=zyn-old-keys.json")
            self.end_headers(); return self.wfile.write(data)
        if u.path == "/admin/db-backup":
            if not self.is_admin(): return self.redirect("/?tab=signin")
            import tempfile
            fd,tmp=tempfile.mkstemp(suffix=".db"); os.close(fd)
            try:
                src=db(); dst=sqlite3.connect(tmp)
                with dst: src.backup(dst)
                dst.close(); src.close()
                with open(tmp,"rb") as fh: data=fh.read()
            finally:
                try: os.unlink(tmp)
                except OSError: pass
            self.send_response(200); self.send_header("Content-Type","application/octet-stream")
            self.send_header("Content-Disposition","attachment; filename=zyn-giveaway-backup.db")
            self.send_header("Content-Length",str(len(data)))
            self.end_headers(); return self.wfile.write(data)
        if u.path == "/admin/export":
            if not self.is_admin(): return self.redirect("/?tab=signin")
            c = db(); rows = c.execute("SELECT g.title,e.name,e.contact,e.created_at FROM entries e JOIN giveaways g ON g.id=e.giveaway_id ORDER BY e.id").fetchall(); c.close()
            buf = io.StringIO(); w = csv.writer(buf); w.writerow(["giveaway","name","contact","date"])
            for r in rows: w.writerow([r[0], r[1], r[2], fmt_date(r[3])])
            data = buf.getvalue().encode()
            self.send_response(200); self.send_header("Content-Type", "text/csv")
            self.send_header("Content-Disposition", "attachment; filename=entries.csv")
            self.end_headers(); return self.wfile.write(data)
        # público — diseño exacto del video de referencia (tarjetas ~14px,
        # botones 9px, barra inferior plana, glow granate arriba)
        c = db()
        gs = c.execute("SELECT * FROM giveaways ORDER BY status='active' DESC, id DESC").fetchall()
        posts = c.execute("SELECT * FROM posts ORDER BY id DESC LIMIT 50").fetchall()
        chats = c.execute("SELECT * FROM chat ORDER BY id DESC LIMIT 100").fetchall()[::-1]
        n_posts = c.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
        n_chat = c.execute("SELECT COUNT(*) FROM chat").fetchone()[0]
        ann_row = c.execute("SELECT v FROM settings WHERE k='announcement'").fetchone()
        announcement = ann_row[0] if ann_row else ""
        ann_color_row = c.execute("SELECT v FROM settings WHERE k='announcement_color'").fetchone()
        announcement_color = clean_color(ann_color_row[0] if ann_color_row else "", "#f5f5f5")
        cards = ""
        for g in gs:
            n = c.execute("SELECT COUNT(*) FROM entries WHERE giveaway_id=?", (g["id"],)).fetchone()[0]
            win = ""
            if g["winner_entry"]:
                w = c.execute("SELECT name FROM entries WHERE id=?", (g["winner_entry"],)).fetchone()
                if w: win = f"<div class=win>🏆 Winner: {name_with_owner(w[0])}</div>"
            form = ""
            if g["status"] == "active" and not g["winner_entry"] and not self.current_user():
                form = "<a class=btn href='/?tab=signin'>Sign in to enter</a>"
            elif g["status"] == "active" and not g["winner_entry"]:
                form = f"""<form method=post action=/enter>
                <input type=hidden name=gid value={g['id']}>
                <input name=name placeholder='Your name' required maxlength=60>
                <input name=contact placeholder='Telegram @username or email' required maxlength=80>
                <button>🎁 Enter giveaway</button></form>"""
            cards += f"""<div class=card><span class=eyebrow>{'ACTIVE' if g['status']=='active' and not g['winner_entry'] else 'CLOSED'}</span>
            <span class=muted> · {n} entries</span>
            <h2 style='margin:10px 0 6px;color:{clean_color(g['title_color'],"#ffffff")}'>{rich_text(g['title'])}</h2>
            <div class=prize style='color:{clean_color(g['prize_color'],"#ff2e63")}'>{rich_text(g['prize'])}</div>
            <p class=muted style='color:{clean_color(g['desc_color'],"#a8a8a8")}'>{rich_text(g['description'])}</p><p class=muted>Ends: {fmt_date(g['ends_at'])}</p>{win}{form}</div>"""
        def dstr(ts): return time.strftime("%d %b", time.localtime(ts)).lower() if ts else ""
        def av(name, avatar, cls="avatar sm"):
            if avatar and (avatar.startswith("data:image") or avatar.startswith("http")):
                return f"<div class='{cls}' style=\"background-image:url('{esc(avatar)}')\"></div>"
            if avatar:
                return f"<div class='{cls}' style='background:{esc(avatar)};color:#fff'>{(esc(name)[:1] or 'G').upper()}</div>"
            return f"<div class='{cls}'>{(esc(name)[:1] or 'G').upper()}</div>"
        post_cards = ""
        for po in posts:
            post_cards += f"""<div class=card><div class=post-head>{av(po['name'], po['avatar'])}
            <div><div class=post-name>{esc(po['country'])} {name_with_owner(po['name'], po['owner'] if 'owner' in po.keys() else 0)}</div>
            <div class=post-date>{dstr(po['created_at'])}</div></div></div>
            <p style='font-size:14px;margin:11px 0'>{esc(po['body'])}</p>
            <div class=row style='justify-content:space-between;border-top:1px solid #2a2a2a;padding-top:12px'>
            <span class=muted>No reactions yet</span><span class=muted>0 comments</span></div>
            <div class=reacts>{''.join(f"<button type=button class=react>{e} 0</button>" for e in ['🔥','❤️','😂','😮','👏','💬','🤍'])}</div></div>"""
        chat_rows = ""
        for m in chats:
            chat_rows += f"""<div class='msgrow' data-name="{esc(m['name'])}">{av(m['name'], m['avatar'])}
            <div class=bubble><span class=who>{esc(m['country'])} {name_with_owner(m['name'], m['owner'] if 'owner' in m.keys() else 0)}</span><span class=when>{dstr(m['created_at'])}</span>
            <div class=txt>{esc(m['body'])}</div></div></div>"""
        c.close()
        msg = f"<div class='msg'>{esc(q['msg'])}</div>" if q.get("msg") else ""
        me = self.current_user()
        signed_js = 'true' if me else 'false'
        prof_json = json.dumps({"username": me["username"], "country": me["country"],
                                "bio": me["bio"], "avatar": me["avatar"],
                                "email": me["email"]} if me else {}).replace("<", "\\u003c")
        admin_btn = "<a class=btn href=/admin style='margin:14px 0'>🛠️ Admin Panel</a>" if self.is_admin() else ""
        is_admin_js = 'true' if self.is_admin() else 'false'
        I = {
         'gift': "<svg width='22' height='22' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2'><rect x='3' y='8' width='18' height='4'></rect><path d='M5 12v9h14v-9M12 8v13M12 8s-4 0-4-2.5S12 3 12 8zm0 0s4 0 4-2.5S12 3 12 8z'></path></svg>",
         'home': "<svg viewBox='0 0 24 24' fill=none stroke=currentColor stroke-width=2><path d='M3 11 12 3l9 8'/><path d='M5 10v11h14V10'/></svg>",
         'user': "<svg viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2'><circle cx='12' cy='8' r='4'></circle><path d='M4 21c1.5-4 5-6 8-6s6.5 2 8 6'></path></svg>",
         'feed': "<svg viewBox='0 0 24 24' fill=none stroke=currentColor stroke-width=2><path d='M21 12a8 8 0 0 1-8 8H4l-1 1V12a8 8 0 0 1 8-8h2a8 8 0 0 1 8 8z'/><path d='M8 11h8M8 15h5'/></svg>",
         'chat': "<svg viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2'><path d='M7.9 20A9 9 0 1 0 4 16.1L2 22z'></path></svg>",
         'bell': "<svg viewBox='0 0 24 24' fill=none stroke=currentColor stroke-width=2><path d='M18 16v-5a6 6 0 1 0-12 0v5l-2 3h16z'/><path d='M10 21a2 2 0 0 0 4 0'/></svg>",
         'out': "<svg width=20 height=20 viewBox='0 0 24 24' fill=none stroke=currentColor stroke-width=2><path d='M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4'/><path d='m16 17 5-5-5-5M21 12H9'/></svg>",
         'send': "<svg width=20 height=20 viewBox='0 0 24 24' fill=none stroke=currentColor stroke-width=2><path d='m22 2-11 11M22 2l-7 20-4-9-9-4z'/></svg>",
         'spark': "<svg width=19 height=19 viewBox='0 0 24 24' fill=none stroke=currentColor stroke-width=2><path d='M12 3v4M12 17v4M3 12h4M17 12h4M5.6 5.6l2.8 2.8M15.6 15.6l2.8 2.8M18.4 5.6l-2.8 2.8M8.4 15.6l-2.8 2.8'/></svg>",
         'cam': "<svg width=19 height=19 viewBox='0 0 24 24' fill=none stroke=currentColor stroke-width=2><path d='M4 8h3l2-3h6l2 3h3v11H4z'/><circle cx='12' cy='13' r='3.5'></circle></svg>",
         'trash': "<svg width=18 height=18 viewBox='0 0 24 24' fill=none stroke=currentColor stroke-width=2><path d='M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14'/></svg>",
         'check': "<svg width=18 height=18 viewBox='0 0 24 24' fill=none stroke=currentColor stroke-width=2.5><path d='m4 12 5 5L20 6'/></svg>",
        }
        presets = "".join(
            f"<div class=preset data-bg='{bg}' style='background:{bg}' onclick=\"pickPreset(this)\">{ic}</div>"
            for bg, ic in [("#c2183f","👤"),("#b45a1b","🤖"),("#1d9e6c","⬢"),("#2b6cb0","🌙"),
                           ("#7b2fbf","★"),("#c9a227","🤖")] * 2)
        countries = "".join(f"<option>{f} {n}</option>" for f, n in [
            ("🇪🇸","Spain"),("🇻🇪","Venezuela"),("🇲🇽","Mexico"),("🇨🇴","Colombia"),
            ("🇦🇷","Argentina"),("🇵🇪","Peru"),("🇨🇱","Chile"),("🇧🇷","Brazil"),
            ("🇺🇸","United States"),("🇹🇷","Türkiye"),("🇵🇹","Portugal"),("🇮🇹","Italy")])
        body = f"""
        <div class=top><div class=logo>{I['gift']}</div>
        <div><div class=brand>CPM Giveaway Hub</div><div class=signed id=hdr-sub>Signed out</div></div>
        <button class='access pink' id=hdr-btn onclick="hdrBtn()" aria-label='Sign in'>{I['out']}</button></div>
        <form id=signout-form method=post action=/logout style='display:none'></form>
        <div class=wrap>{msg}
        <section id=home class=on>
          <div class=eyebrow>Dashboard</div>
          <h1 id=home-title>CPM Giveaway Hub</h1>
          <p class=desc>Redeem drops, post to the feed and chat with the community.</p>
          <div class=card><div class=row style='align-items:center;flex-wrap:nowrap'><div class=avatar id=home-av>G</div>
          <div style='min-width:0'><div style='font-weight:800;font-size:16px' id=home-name>Guest</div>
          <div class=muted id=home-sub>Not signed in</div></div><span class=badge id=home-badge>INCOMPLETE</span></div></div>
          <div class=stats>
            <div class=stat><div class=ic>{I['feed']}</div><div><div class=big>{n_posts}</div><div class=label>Posts</div></div></div>
            <div class=stat><div class=ic>{I['chat']}</div><div><div class=big>{n_chat}</div><div class=label>Messages</div></div></div>
          </div>
          <div class=duo>
            <button onclick="show('redeem')">{I['gift']} Redeem code</button>
            <button class=btn2 onclick="show('feed')">{I['feed']} Community feed</button>
          </div>
          {admin_btn}
          <a class='btn contact-admin' href='https://t.me/ZynOficial' target=_blank rel=noopener>💬 Contact admin · @ZynOficial</a>
          <div class=card>
            <div class=gs-title>{I['spark']} Getting started</div>
            <div class=stepbox>Sign in, then set a username, country flag and a photo or preset avatar in Profile.</div>
            <div class=stepbox>Claim your code in Redeem, then copy the account details.</div>
            <div class=stepbox>Say hello in Live chat or share an update on the feed.</div>
          </div>
          <div class=eyebrow style='margin-top:20px'>Active giveaways</div>
          {cards or '<div class=card><p class=muted>No giveaways yet.</p></div>'}
        </section>
        <section id=signin>
          <div class=eyebrow>Account</div><h1>Sign in</h1>
          <p class=desc>Sign in to continue.</p>
          <div class=card id=auth-login>
            <form method=post action=/login>
            <input type=hidden name=next value=''>
            <label class=label>Email</label>
            <input name=email type=email required autocomplete=username placeholder='you@email.com'>
            <label class=label>Password</label>
            <input name=password type=password required autocomplete=current-password placeholder='Password'>
            <button>Sign in</button></form>
            <p class=muted style='text-align:center;margin:14px 0 0'>
            <a href='#' onclick="alert('Contact the admin to reset your password.');return false">Forgot password?</a><br><br>
            No account? <a href='#' onclick="toggleAuth(true);return false">Create account</a></p>
          </div>
          <div class=card id=auth-register style='display:none'>
            <form method=post action=/register>
            <input type=hidden name=next value=''>
            <label class=label>Username</label>
            <input name=username required maxlength=30 placeholder='Your display name'>
            <label class=label>Email</label>
            <input name=email type=email required autocomplete=username placeholder='you@email.com'>
            <label class=label>Password</label>
            <input name=password type=password required minlength=6 autocomplete=new-password placeholder='Min. 6 characters'>
            <button>Create account</button></form>
            <p class=muted style='text-align:center;margin:14px 0 0'>
            Already have an account? <a href='#' onclick="toggleAuth(false);return false">Sign in</a></p>
          </div>
        </section>
        <section id=profile>
          <div class=eyebrow>Profile</div><h1>Your profile</h1>
          <p class=desc>Set a username and a photo or preset avatar. Saved to your account.</p>
          <div class=card>
            <div class=row style='align-items:center'><div class=avatar id=pf-av style='width:72px;height:72px;font-size:29px'>G</div>
            <div><div style='font-weight:800;font-size:17px' id=pf-name>No username yet</div>
            <div class=muted id=pf-country>No country selected</div></div></div>
            <div class=duo>
              <button onclick="document.getElementById('pf-file').click()">{I['cam']} Upload photo</button>
              <button class=btn2 onclick="removePhoto()">{I['trash']} Remove</button>
            </div>
            <input type=file id=pf-file accept='image/*' style='display:none' onchange="uploadPhoto(this)">
            <div class=muted>Drag the photo and use zoom so the whole picture fits the circle.</div>
          </div>
          <div class=card>
            <div class=gs-title>{I['spark']} Or pick a preset avatar</div>
            <div class=presets>{presets}</div>
          </div>
          <div class=card>
            <label class=label>Username</label>
            <input id=pf-user placeholder='Your display name' maxlength=30>
            <label class=label>Country</label>
            <select id=pf-country-sel><option value=''>Select country</option>{countries}</select>
            <label class=label>Bio</label>
            <textarea id=pf-bio placeholder='Short bio (optional)' maxlength=160></textarea>
            <button onclick="saveProfile()">{I['check']} Save profile</button>
            <div class=muted id=pf-msg style='margin-top:10px'></div>
          </div>
        </section>
        <section id=redeem>
          <div class=eyebrow>Redeem</div><h1>Claim your code</h1>
          <p class=desc>Codes are auto-uppercased. Every claim is saved to your log.</p>
          <div class=card>
            <label class=label>Redeem code</label>
            <input id=rd-code class=code-input placeholder='ENTER CODE' maxlength=40
                   oninput="this.value=this.value.toUpperCase()">
            <div class=duo style='margin:0'>
              <button onclick="claimCode()">{I['gift']} Claim</button>
              <button class=btn2 onclick="document.getElementById('rd-code').value='';document.getElementById('rd-msg').innerHTML=''">Clear</button>
            </div>
            <div id=rd-msg style='margin-top:14px'></div>
          </div>
        </section>
        <section id=feed>
          <div class=eyebrow>Community</div><h1>Feed</h1>
          <p class=desc>Share updates, react and comment on other members' posts.</p><a class='btn contact-admin' href='https://t.me/ZynOficial' target=_blank rel=noopener>💬 Contact admin · @ZynOficial</a>
          <div class=card>
            <div class=post-form><div class='avatar sm' id=feed-av>G</div>
            <textarea id=feed-txt placeholder="What's on your mind?" maxlength=500></textarea></div>
            <div style='display:flex;justify-content:flex-end;margin-top:10px'>
            <button style='width:auto;padding:0 20px' onclick="postFeed()">{I['send']} Post</button></div>
          </div>
          {post_cards or '<div class=card><p class=muted>No posts yet. Be the first to share something with the community.</p></div>'}
        </section>
        <section id=chat>
          <div class=eyebrow>Community</div><h1>Live chat</h1>
          <p class=desc style='margin-bottom:4px'>{n_chat} messages</p><a class='btn contact-admin' href='https://t.me/ZynOficial' target=_blank rel=noopener>💬 Contact admin · @ZynOficial</a>
          <div class=chatbox>
            <div id=chat-list>{chat_rows or '<p class=muted>No messages yet. Say hello!</p>'}</div>
            <div class=chat-form>
              <input id=chat-txt placeholder='Type a message...' maxlength=500
                     onkeydown="if(event.key==='Enter')sendChat()">
              <button class=send onclick="sendChat()" aria-label='Send'>{I['send']}</button>
            </div>
          </div>
        </section>
        <section id=news>
          <div class=eyebrow>Announcement</div><h1>Official update</h1>
          <div class=news-box style='color:{announcement_color}'>{rich_text(announcement) if announcement else 'No active announcement.'}</div>
        </section>
        </div>
        <div class=crop-overlay id=crop-box>
          <div class=crop-card>
            <h2>Adjust your photo</h2>
            <div class=muted>Drag to move it. Zoom out to see the whole photo.</div>
            <div class=crop-view id=crop-view><canvas id=crop-canvas width=520 height=520></canvas></div>
            <label class=label>Zoom</label>
            <input type=range id=crop-zoom min=0 max=100 value=50 oninput="cropZoom(this.value)">
            <div class=duo style='margin:6px 0 0'>
              <button class=btn2 onclick="closeCrop()">Cancel</button>
              <button onclick="useCrop()">{I['check']} Use photo</button>
            </div>
          </div>
        </div>
        <nav class=bottom>
          <button data-t=home class=on onclick="show('home')">{I['home']}HOME</button>
          <button data-t=profile onclick="show('profile')">{I['user']}PROFILE</button>
          <button data-t=redeem onclick="show('redeem')">{I['gift']}REDEEM</button>
          <button data-t=feed onclick="show('feed')">{I['feed']}FEED</button>
          <button data-t=chat onclick="show('chat')">{I['chat']}CHAT</button>
          <button data-t=news onclick="show('news')">{I['bell']}NEWS</button>
        </nav>
        <script>
        const $=id=>document.getElementById(id);
        const escHtml=s=>String(s||'').replace(/[&<>"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
        const IS_ADMIN={is_admin_js};
        const SIGNED_IN={signed_js};
        function hdrBtn(){{if(SIGNED_IN)document.getElementById('signout-form').submit();else show('signin')}}
        function toggleAuth(create){{$('auth-login').style.display=create?'none':'';
          $('auth-register').style.display=create?'':'none'}}
        function show(id){{if(['profile','redeem','chat'].includes(id)&&!SIGNED_IN){{
            document.querySelectorAll('input[name=next]').forEach(x=>x.value=id);id='signin'}}
        document.querySelectorAll('section').forEach(x=>x.classList.toggle('on',x.id===id));
        document.querySelectorAll('.bottom button').forEach(x=>x.classList.toggle('on',x.dataset.t===id));window.scrollTo(0,0)}}
        let prof={prof_json};
        const localProf=JSON.parse(localStorage.getItem('zyn_gv_profile')||'{{}}');
        function flagOf(){{return (prof.country||'').split(' ')[0]||''}}
        function paintAv(el){{if(!el)return;
          el.style.backgroundSize='cover';el.style.backgroundPosition='center';
          el.style.backgroundRepeat='no-repeat';
          if(prof.avatar&&prof.avatar.startsWith('data:')){{el.style.backgroundColor='#1d1d20';
            el.style.backgroundImage=`url(${{prof.avatar}})`;el.textContent=''}}
          else{{el.style.backgroundImage='none';el.style.backgroundColor=prof.avatar||'#1d1d20';
          el.style.color=prof.avatar?'#fff':'#ff5c7a';
          el.textContent=((prof.username||'G')[0]||'G').toUpperCase()}}}}
        function paint(){{
          const has=!!prof.username;
          $('hdr-sub').innerHTML=SIGNED_IN?(has?escHtml(prof.username)+(IS_ADMIN?" <span class=owner-tag>OWNER</span>":""):(IS_ADMIN?'Admin <span class=owner-tag>OWNER</span>':escHtml(prof.email))):'Signed out';
          $('hdr-btn').classList.toggle('pink',!SIGNED_IN);
          $('home-title').textContent=SIGNED_IN&&has?'Welcome, member':'CPM Giveaway Hub';
          $('home-name').innerHTML=has?escHtml(prof.username)+(IS_ADMIN?" <span class=owner-tag>OWNER</span>":""):(SIGNED_IN?'Member':'Guest');
          $('home-sub').textContent=has?(prof.country||'Member'):(SIGNED_IN?'Complete your profile':'Not signed in');
          $('home-badge').style.display=has?'none':'';
          $('pf-name').innerHTML=has?escHtml(prof.username)+(IS_ADMIN?" <span class=owner-tag>OWNER</span>":""):'No username yet';
          $('pf-country').textContent=prof.country||'No country selected';
          if(prof.username)$('pf-user').value=prof.username;
          if(prof.country)$('pf-country-sel').value=prof.country;
          if(prof.bio)$('pf-bio').value=prof.bio;
          ['home-av','pf-av','feed-av'].forEach(i=>paintAv($(i)));
          document.querySelectorAll('#chat-list .msgrow').forEach(r=>
            r.classList.toggle('mine',has&&r.dataset.name===prof.username));
        }}
        async function saveProfile(){{
          if(!SIGNED_IN){{show('signin');return}}
          const u=$('pf-user').value.trim();
          if(!u){{$('pf-msg').textContent='Write a username first.';return}}
          const data={{username:u,country:$('pf-country-sel').value,
            bio:$('pf-bio').value.trim(),avatar:prof.avatar||''}};
          const r=await api('/api/profile',data);
          if(!r.ok){{$('pf-msg').textContent=r.error||'Error';return}}
          Object.assign(prof,data);
          localStorage.setItem('zyn_gv_profile',JSON.stringify(prof));paint();
          $('pf-msg').textContent='✅ Profile saved.';show('home');
        }}
        function pickPreset(el){{prof.avatar=el.dataset.bg;
          document.querySelectorAll('.preset').forEach(x=>x.classList.toggle('sel',x===el));paint();if(prof.username)saveProfile()}}
        function removePhoto(){{prof.avatar='';paint();if(prof.username)saveProfile()}}
        let cropBmp=null,cropScale=1,cropMin=1,cropMax=1,cropX=0,cropY=0,cropDrag=null;
        const CROP=260;
        function drawCropTo(ctx,size){{
          const k=size/CROP;ctx.fillStyle='#111113';ctx.fillRect(0,0,size,size);
          if(!cropBmp)return;
          ctx.imageSmoothingEnabled=true;ctx.imageSmoothingQuality='high';
          try{{ctx.filter='blur(18px) brightness(.55)'}}catch(e){{}}
          const bs=Math.max(size/cropBmp.width,size/cropBmp.height)*1.15;
          ctx.drawImage(cropBmp,(size-cropBmp.width*bs)/2,(size-cropBmp.height*bs)/2,
            cropBmp.width*bs,cropBmp.height*bs);
          try{{ctx.filter='none'}}catch(e){{}}
          ctx.drawImage(cropBmp,cropX*k,cropY*k,cropBmp.width*cropScale*k,cropBmp.height*cropScale*k)}}
        function drawCrop(){{drawCropTo($('crop-canvas').getContext('2d'),520)}}
        function clampCrop(){{
          const w=cropBmp.width*cropScale,h=cropBmp.height*cropScale;
          cropX=w<=CROP?(CROP-w)/2:Math.min(0,Math.max(CROP-w,cropX));
          cropY=h<=CROP?(CROP-h)/2:Math.min(0,Math.max(CROP-h,cropY))}}
        function cropZoom(v){{
          if(!cropBmp)return;
          const cx=(CROP/2-cropX)/cropScale,cy=(CROP/2-cropY)/cropScale;
          cropScale=cropMin*Math.pow(cropMax/cropMin,v/100);
          cropX=CROP/2-cx*cropScale;cropY=CROP/2-cy*cropScale;clampCrop();drawCrop()}}
        function closeCrop(){{$('crop-box').classList.remove('on');cropBmp=null}}
        async function useCrop(){{
          if(!cropBmp)return;
          const cv=document.createElement('canvas');cv.width=cv.height=320;
          drawCropTo(cv.getContext('2d'),320);
          prof.avatar=cv.toDataURL('image/jpeg',.88);closeCrop();paint();
          if(prof.username||$('pf-user').value.trim()){{await saveProfile()}}
          else $('pf-msg').textContent='Photo ready. Write a username and tap Save profile.'}}
        async function uploadPhoto(inp){{const f=inp.files[0];if(!f)return;
          $('pf-msg').textContent='Loading photo...';
          try{{try{{cropBmp=await createImageBitmap(f,{{imageOrientation:'from-image'}})}}
            catch(e){{cropBmp=await createImageBitmap(f)}}
            cropMin=Math.min(CROP/cropBmp.width,CROP/cropBmp.height);
            const cover=Math.max(CROP/cropBmp.width,CROP/cropBmp.height);
            cropMax=cover*3;cropScale=cover;
            cropX=(CROP-cropBmp.width*cropScale)/2;
            cropY=(CROP-cropBmp.height*cropScale)/2;
            $('crop-zoom').value=Math.round(100*Math.log(cover/cropMin)/Math.log(cropMax/cropMin));
            $('crop-box').classList.add('on');drawCrop();
            $('pf-msg').textContent=''}}
          catch(e){{$('pf-msg').textContent='That photo could not be read. Try a JPG or PNG.'}}
          inp.value=''}}
        (function(){{
          const view=$('crop-view');
          view.addEventListener('pointerdown',e=>{{if(!cropBmp)return;
            cropDrag={{x:e.clientX,y:e.clientY,cx:cropX,cy:cropY}};
            view.setPointerCapture(e.pointerId)}});
          view.addEventListener('pointermove',e=>{{if(!cropDrag)return;
            const r=view.getBoundingClientRect(),k=CROP/r.width;
            cropX=cropDrag.cx+(e.clientX-cropDrag.x)*k;
            cropY=cropDrag.cy+(e.clientY-cropDrag.y)*k;clampCrop();drawCrop()}});
          ['pointerup','pointercancel'].forEach(t=>view.addEventListener(t,()=>cropDrag=null));
        }})();
        function needProfile(){{if(!SIGNED_IN){{show('signin');return false}}
          if(prof.username)return true;
          alert('Set a username in Profile first.');show('profile');return false}}
        async function api(path,data){{const r=await fetch(path,{{method:'POST',
          headers:{{'Content-Type':'application/json'}},body:JSON.stringify(data)}});
          return r.json()}}
        async function claimCode(){{if(!needProfile())return;
          const code=$('rd-code').value.trim().toUpperCase();if(!code)return;
          const r=await api('/api/redeem',{{code}});
          $('rd-msg').innerHTML=r.ok?`<div class=win>🎁 ${{r.reward}}</div>`
            :`<div class='msg err'>${{r.error||'Invalid code'}}</div>`;}}
        async function postFeed(){{if(!needProfile())return;
          const body=$('feed-txt').value.trim();if(!body)return;
          const r=await api('/api/post',{{body}});
          if(r.ok)location.reload();else alert(r.error||'Error')}}
        async function sendChat(){{if(!needProfile())return;
          const body=$('chat-txt').value.trim();if(!body)return;
          const r=await api('/api/chat',{{body}});
          if(r.ok){{sessionStorage.setItem('zyn_gv_tab','chat');location.reload()}}
          else alert(r.error||'Error')}}
        paint();
        if(SIGNED_IN&&!prof.username&&localProf.username&&!sessionStorage.getItem('zyn_gv_migrated')){{
          sessionStorage.setItem('zyn_gv_migrated','1');
          api('/api/profile',{{username:localProf.username,country:localProf.country||'',
            bio:localProf.bio||'',avatar:localProf.avatar||''}}).then(r=>{{if(r.ok)location.reload()}})}}
        const tabParam=new URLSearchParams(location.search).get('tab');
        if(tabParam)show(tabParam);
        const t=sessionStorage.getItem('zyn_gv_tab');
        if(t){{sessionStorage.removeItem('zyn_gv_tab');show(t)}}
        </script>"""
        self.send_html(page("CPM Giveaway Hub", body))

    def admin(self, q):
        if not self.is_admin():
            return self.redirect("/?tab=signin")
        c = db()
        gs = c.execute("SELECT * FROM giveaways ORDER BY id DESC").fetchall()
        counts = {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                  for t in ("giveaways","entries","users","redeem_codes","posts","chat")}
        codes_claimed = c.execute("SELECT COUNT(*) FROM redeem_codes WHERE claimed_by<>''").fetchone()[0]
        integrity = c.execute("PRAGMA integrity_check").fetchone()[0]
        try: db_kb = round(os.path.getsize(DB)/1024)
        except OSError: db_kb = 0
        rows = ""
        for g in gs:
            entries = c.execute("SELECT * FROM entries WHERE giveaway_id=? ORDER BY id DESC", (g["id"],)).fetchall()
            win_name = ""
            if g["winner_entry"]:
                w = c.execute("SELECT name,contact FROM entries WHERE id=?", (g["winner_entry"],)).fetchone()
                if w: win_name = f"<div class=win>🏆 Winner: {esc(w[0])} ({esc(w[1])})</div>"
            erows = "".join(f"<tr><td>{esc(e['name'])}</td><td>{esc(e['contact'])}</td><td>{fmt_date(e['created_at'])}</td>"
                            f"<td><form method=post action=/admin/entry/delete><input type=hidden name=id value={e['id']}><button class=btn2>🗑️</button></form></td></tr>" for e in entries)
            badge = "badge-active" if g["status"]=="active" and not g["winner_entry"] else "badge-closed"
            rows += f"""<div class=card style='margin:14px 0'>
            <span class='badge2 {badge}'>{esc(g['status'].upper())}</span>
            <h3 style='color:{clean_color(g['title_color'],"#ffffff")}'>{rich_text(g['title'])} — <span style='color:{clean_color(g['prize_color'],"#ff2e63")}'>{rich_text(g['prize'])}</span></h3>
            <p class=muted>{len(entries)} entries · ends {fmt_date(g['ends_at'])}</p>{win_name}
            <div class=row>
              <form method=post action=/admin/draw><input type=hidden name=id value={g['id']}><button>🎲 Pick winner</button></form>
              <form method=post action=/admin/toggle><input type=hidden name=id value={g['id']}><button class=btn2>{'Close' if g['status']=='active' else 'Open'}</button></form>
              <form method=post action=/admin/delete onsubmit="return confirm('Delete this giveaway and its entries?')"><input type=hidden name=id value={g['id']}><button class=btn2>🗑️ Delete</button></form>
            </div>
            <details><summary>Entries ({len(entries)})</summary><table>{erows or '<tr><td>No entries yet</td></tr>'}</table></details>
            <details><summary>✏️ Edit + 🎨 colors</summary><form method=post action=/admin/save>
              <input type=hidden name=id value={g['id']}>
              <input name=title value="{esc(g['title'])}" required>
              {color_field('title_color','🎨 Title color',g['title_color'] or '#ffffff')}
              <input name=prize value="{esc(g['prize'])}" required>
              {color_field('prize_color','🎨 Prize color',g['prize_color'] or '#ff2e63')}
              <textarea name=description>{esc(g['description'])}</textarea>
              {color_field('desc_color','🎨 Description color',g['desc_color'] or '#a8a8a8')}
              <label class=muted>Days left</label><input name=days type=number value=7 min=0>
              <button>Save</button></form></details></div>"""
        ann_r = c.execute("SELECT v FROM settings WHERE k='announcement'").fetchone()
        announcement = ann_r[0] if ann_r else ""
        ann_c = c.execute("SELECT v FROM settings WHERE k='announcement_color'").fetchone()
        announcement_color = clean_color(ann_c[0] if ann_c else "", "#f5f5f5")
        code_rows = c.execute("SELECT * FROM redeem_codes ORDER BY id DESC LIMIT 30").fetchall()
        codes_html = "".join(
            f"<tr><td class=c-gold><b>{esc(r['code'])}</b></td><td>{esc(r['reward'])}</td>"
            f"<td>{('✅ '+esc(r['claimed_by'])) if r['claimed_by'] else '<span class=c-green>available</span>'}</td>"
            f"<td><form method=post action=/admin/code/delete><input type=hidden name=id value={r['id']}><button class=btn2>🗑️</button></form></td></tr>"
            for r in code_rows) or "<tr><td>No codes yet.</td></tr>"
        user_rows = c.execute("SELECT * FROM users ORDER BY id DESC LIMIT 50").fetchall()
        users_html = "".join(
            f"<tr><td><b>{esc(r['username'] or '-')}</b></td><td>{esc(r['email'])}</td><td>{fmt_date(r['created_at'])}</td>"
            f"<td><form method=post action=/admin/user/delete onsubmit=\"return confirm('Delete this user?')\"><input type=hidden name=id value={r['id']}><button class=btn2>🗑️</button></form></td></tr>"
            for r in user_rows) or "<tr><td>No users yet.</td></tr>"
        def mod_rows(table, action):
            return "".join(
                f"<tr><td><b>{esc(r['name'])}</b></td><td>{esc(r['body'][:90])}</td><td>{fmt_date(r['created_at'])}</td>"
                f"<td><form method=post action={action}><input type=hidden name=id value={r['id']}><button class=btn2>🗑️</button></form></td></tr>"
                for r in c.execute(f"SELECT * FROM {table} ORDER BY id DESC LIMIT 20").fetchall()
            ) or "<tr><td>Nothing yet.</td></tr>"
        posts_html = mod_rows("posts", "/admin/post/delete")
        chat_html = mod_rows("chat", "/admin/chat/delete")
        db_rows = "".join(f"<tr><td>{t}</td><td>{counts[t]}</td></tr>" for t in counts)
        c.close()
        msg = f"<div class=msg>{esc(q['msg'])}</div>" if q.get("msg") else ""
        help_box = """<div class=help>🎨 <b>Colored letters</b> in title / prize / description / announcement:<br>
        <code>[red]text[/red]</code> <code>[gold]text[/gold]</code> <code>[cyan]text[/cyan]</code>
        <code>[green]text[/green]</code> <code>[purple]text[/purple]</code><br>
        Any color: <code>[#00e5ff]text[/#]</code> · Rainbow: <code>[rainbow]ZYN[/rainbow]</code> · Bold: <code>**text**</code><br>
        Example: <span class=rainbow-text>ZYN</span> <span style='color:#ffc400;font-weight:800'>PREMIUM</span>
        <span style='color:#00e5ff;font-weight:800'>KEY</span></div>"""
        body = f"""<div class=top><div class=logo>🎁</div><div><div class=brand>CPM Giveaway Hub</div><div class=signed>Admin Panel</div></div>
        <a class='access pink' href=/ aria-label='Home'>⌂</a></div><div class=wrap>{msg}
        <div class=admin-hero><span class=eyebrow>ADMIN</span>
        <h1><span class=rainbow-text>ZYN</span> <span class=c-pink>Admin</span> <span class=c-cyan>Panel</span></h1>
        <p class=muted>Database: <b class=c-green>{esc(integrity)}</b> · {db_kb} KB · saved in <code>{esc(DB)}</code></p></div>
        <div class=admin-nav><a href=#giveaways>🎁 Giveaways</a><a href=#new>➕ New</a><a href=#announcement>📣 News</a>
        <a href=#codes>🎟️ Codes</a><a href=#users>👤 Users</a><a href=#moderation>🛡️ Feed/Chat</a><a href=#database>🗄️ Database</a></div>
        <div class=admin-grid>
          <div class=stat-card><div class='num c-pink'>{counts['giveaways']}</div><div class=lab>Giveaways</div></div>
          <div class=stat-card><div class='num c-cyan'>{counts['entries']}</div><div class=lab>Entries</div></div>
          <div class=stat-card><div class='num c-violet'>{counts['users']}</div><div class=lab>Users</div></div>
          <div class=stat-card><div class='num c-gold'>{counts['redeem_codes']}</div><div class=lab>Codes · {codes_claimed} claimed</div></div>
          <div class=stat-card><div class='num c-green'>{counts['posts']}</div><div class=lab>Feed posts</div></div>
          <div class=stat-card><div class='num c-blue'>{counts['chat']}</div><div class=lab>Chat messages</div></div>
        </div>
        <div class=card id=announcement><h3 class=c-cyan>📣 Announcement (NEWS)</h3>{help_box}
        <form method=post action=/admin/announcement>
        <textarea name=announcement placeholder='No active announcement.'>{esc(announcement)}</textarea>
        {color_field('announcement_color','🎨 Announcement color',announcement_color)}
        <button>Save announcement</button></form>
        <p class=muted>Preview:</p><div class=news-box style='color:{announcement_color}'>{rich_text(announcement) if announcement else 'No active announcement.'}</div></div>
        <div class=card id=codes style='margin:14px 0'><h3 class=c-gold>🎟️ Redeem codes (REDEEM)</h3>
        <form method=post action=/admin/code>
        <input name=code placeholder='CODE' required style='text-transform:uppercase'>
        <input name=reward placeholder='Prize / account details' required>
        <button>Create code</button></form>
        <details open><summary>Codes ({counts['redeem_codes']})</summary><table>{codes_html}</table></details></div>
        <div class=card id=new style='margin:14px 0'><h3 class=c-green>➕ New giveaway</h3>{help_box}
        <form method=post action=/admin/save>
        <input name=title placeholder='Title — try [rainbow]ZYN[/rainbow] Giveaway' required>
        {color_field('title_color','🎨 Title color','#ffffff')}
        <input name=prize placeholder='Prize — try [gold]PREMIUM[/gold] KEY' required>
        {color_field('prize_color','🎨 Prize color','#ff2e63')}
        <textarea name=description placeholder='Description'></textarea>
        {color_field('desc_color','🎨 Description color','#a8a8a8')}
        <label class=muted>Duration (days)</label><input name=days type=number value=7 min=0>
        <button>Create giveaway</button></form></div>
        <h2 id=giveaways class=c-pink>🎁 Giveaways</h2>{rows or '<div class=card>No giveaways yet.</div>'}
        <div class=card id=users style='margin:14px 0'><h3 class=c-violet>👤 Users ({counts['users']})</h3>
        <table>{users_html}</table></div>
        <div class=card id=moderation style='margin:14px 0'><h3 class=c-blue>🛡️ Moderation</h3>
        <details><summary>Feed posts ({counts['posts']})</summary><table>{posts_html}</table></details>
        <details><summary>Chat messages ({counts['chat']})</summary><table>{chat_html}</table></details></div>
        <div class=card id=database style='margin:14px 0'><h3 class=c-cyan>🗄️ Database</h3>
        <p class=muted>SQLite on the Railway volume (<code>/data</code>) — giveaways, entries, users, codes, feed and chat survive redeploys. Integrity: <b class=c-green>{esc(integrity)}</b> · Size: {db_kb} KB</p>
        <table class=db-table><tr><th>Table</th><th>Rows</th></tr>{db_rows}</table><br>
        <a class=btn href=/admin/db-backup>⬇️ Download database backup (.db)</a><br>
        <a class='btn btn2' href=/admin/export>⬇️ Export entries CSV</a><br>
        <a class='btn btn2' href=/admin/old-keys-export>🔑 Old keys/subs (GG migration)</a><br>
        <a class='btn btn2' href=/admin/logout>Log out</a></div>
        </div>"""
        self.send_html(page("Admin — ZYN Giveaway", body))

    def do_POST(self):
        u = urlparse(self.path)
        if u.path in ("/api/post", "/api/chat", "/api/redeem", "/api/profile"):
            n = int(self.headers.get("Content-Length", 0))
            try: d = json.loads(self.rfile.read(n).decode() or "{}")
            except Exception: d = {}
            body = str(d.get("body", "")).strip()[:500]
            def jout(obj, code=200):
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.end_headers(); self.wfile.write(json.dumps(obj).encode())
            me = self.current_user()
            if not me: return jout({"ok": False, "error": "Sign in first."}, 401)
            if u.path == "/api/profile":
                username = str(d.get("username", "")).strip()[:30]
                country_p = str(d.get("country", "")).strip()[:40]
                bio = str(d.get("bio", "")).strip()[:160]
                avatar_p = str(d.get("avatar", "")).strip()
                if not username: return jout({"ok": False, "error": "Write a username first."}, 400)
                if avatar_p and not re.fullmatch(r"#[0-9a-fA-F]{6}", avatar_p) and not (
                        avatar_p.startswith(("data:image/jpeg;base64,", "data:image/png;base64,"))
                        and len(avatar_p) <= 150000):
                    return jout({"ok": False, "error": "Invalid photo."}, 400)
                c = db()
                if me["is_admin"]:
                    c.execute("INSERT INTO settings(k,v) VALUES('admin_profile',?) "
                              "ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                              (json.dumps({"username": username, "country": country_p,
                                           "bio": bio, "avatar": avatar_p}),))
                else:
                    c.execute("UPDATE users SET username=?,country=?,bio=?,avatar=? WHERE id=?",
                              (username, country_p, bio, avatar_p, me["id"]))
                if me["is_admin"]:
                    for t in ("posts","chat"):
                        c.execute(f"UPDATE {t} SET name=?,country=?,avatar=?,owner=1 WHERE owner=1 OR lower(name)=lower(?)", (username, country_p, avatar_p, username))
                else:
                    for t in ("posts","chat"):
                        c.execute(f"UPDATE {t} SET avatar=? WHERE name=? AND COALESCE(owner,0)=0", (avatar_p, username))
                c.commit(); c.close(); return jout({"ok": True})
            name = me["username"].strip()
            if not name: return jout({"ok": False, "error": "Set a username in Profile first."}, 400)
            country = (me["country"] or "").split(" ")[0][:8]
            avatar = me["avatar"] or "" 
            c = db()
            if u.path == "/api/redeem":
                code = str(d.get("code", "")).strip().upper()[:40]
                r = c.execute("SELECT * FROM redeem_codes WHERE code=?", (code,)).fetchone()
                if not r: c.close(); return jout({"ok": False, "error": "Invalid code."}, 404)
                if r["claimed_by"]:
                    c.close(); return jout({"ok": False, "error": "This code was already claimed."}, 409)
                c.execute("UPDATE redeem_codes SET claimed_by=?,claimed_at=? WHERE id=?",
                          (name, int(time.time()), r["id"])); c.commit(); c.close()
                return jout({"ok": True, "reward": r["reward"]})
            if not body: c.close(); return jout({"ok": False, "error": "Write something first."}, 400)
            table = "posts" if u.path == "/api/post" else "chat"
            c.execute(f"INSERT INTO {table}(name,country,avatar,body,created_at,owner) VALUES(?,?,?,?,?,?)",
                      (name, country, avatar, body, int(time.time()), 1 if me["is_admin"] else 0))
            c.commit(); c.close(); return jout({"ok": True})
        f = self.form()
        if u.path == "/enter":
            if not self.current_user():
                return self.redirect("/?tab=signin&msg=" + quote("Sign in first."))
            name, contact = f.get("name","").strip(), f.get("contact","").strip().lower()
            if not name or not contact: return self.redirect("/?msg=" + quote("Enter your name and contact"))
            c = db()
            g = c.execute("SELECT * FROM giveaways WHERE id=? AND status='active'", (f.get("gid"),)).fetchone()
            if not g: c.close(); return self.redirect("/?msg=" + quote("Giveaway closed"))
            try:
                c.execute("INSERT INTO entries(giveaway_id,name,contact,created_at) VALUES(?,?,?,?)",
                          (g["id"], name, contact, int(time.time()))); c.commit()
                msg = "✅ You are in. Good luck!"
            except sqlite3.IntegrityError:
                msg = "⚠️ You already entered this giveaway with that contact."
            c.close(); return self.redirect("/?msg=" + quote(msg))
        if u.path == "/register":
            email = f.get("email","").strip().lower()
            username = f.get("username","").strip()[:30]
            pw = f.get("password","")
            if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(pw) < 6 or not username:
                return self.redirect("/?tab=signin&msg=" + quote("Enter a username, a valid email and a password of 6+ characters."))
            if email in ADMIN_EMAILS:
                return self.redirect("/?tab=signin&msg=" + quote("That email belongs to the admin: sign in."))
            c = db()
            try:
                cur = c.execute("INSERT INTO users(email,pass_hash,username,created_at) VALUES(?,?,?,?)",
                                (email, hash_pw(pw), username, int(time.time())))
                c.commit(); uid = cur.lastrowid
            except sqlite3.IntegrityError:
                c.close()
                return self.redirect("/?tab=signin&msg=" + quote("That email already has an account: sign in."))
            c.close()
            exp = str(int(time.time()) + 30*86400)
            cookie = f"{uid}.{exp}.{sign(f'user:{uid}:{exp}')}"
            return self.redirect("/?tab=profile",
                {"Set-Cookie": f"zyn_user={cookie}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000"})
        if u.path in ("/login", "/admin/login"):
            email = f.get("email","").strip().lower()
            nxt = f.get("next","")
            dest = f"/?tab={nxt}" if nxt in ("profile","redeem","feed","chat","news") else "/"
            if (ADMIN_PASSWORD and email in ADMIN_EMAILS
                  and hmac.compare_digest(f.get("password","").strip(), ADMIN_PASSWORD)):
                return self.redirect(dest, {"Set-Cookie": f"zyn_admin={make_cookie()}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000"})
            c = db()
            r = c.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
            c.close()
            if not r or not check_pw(f.get("password",""), r["pass_hash"]):
                return self.redirect("/?tab=signin&msg=" + quote("Incorrect email or password."))
            exp = str(int(time.time()) + 30*86400)
            uid = r["id"]
            cookie = f"{uid}.{exp}.{sign(f'user:{uid}:{exp}')}"
            if dest == "/" and not r["username"]:
                dest = "/?tab=profile"
            return self.redirect(dest,
                {"Set-Cookie": f"zyn_user={cookie}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000"})
        if u.path in ("/logout", "/admin/logout"):
            return self.redirect("/", [("Set-Cookie", "zyn_admin=; Path=/; Max-Age=0"),
                                       ("Set-Cookie", "zyn_user=; Path=/; Max-Age=0")])
        if not self.is_admin(): return self.redirect("/?tab=signin")
        c = db()
        if u.path == "/admin/save":
            ends = int(time.time()) + int(f.get("days") or 7) * 86400
            tc=clean_color(f.get("title_color"),"#ffffff")
            pc=clean_color(f.get("prize_color"),"#ff2e63")
            dc=clean_color(f.get("desc_color"),"#a8a8a8")
            if f.get("id"):
                c.execute("UPDATE giveaways SET title=?,prize=?,description=?,ends_at=?,title_color=?,prize_color=?,desc_color=? WHERE id=?",
                          (f["title"], f["prize"], f.get("description",""), ends, tc, pc, dc, f["id"]))
            else:
                c.execute("INSERT INTO giveaways(title,prize,description,ends_at,status,created_at,title_color,prize_color,desc_color) VALUES(?,?,?,?,?,?,?,?,?)",
                          (f["title"], f["prize"], f.get("description",""), ends, "active", int(time.time()), tc, pc, dc))
            c.commit(); msg = "✅ Giveaway saved"
        elif u.path == "/admin/draw":
            es = c.execute("SELECT id,name FROM entries WHERE giveaway_id=?", (f["id"],)).fetchall()
            if not es: msg = "⚠️ No entries yet"
            else:
                w = random.choice(es)
                c.execute("UPDATE giveaways SET winner_entry=?,status='closed' WHERE id=?", (w["id"], f["id"])); c.commit()
                msg = f"🏆 Winner: {w['name']}"
        elif u.path == "/admin/toggle":
            c.execute("UPDATE giveaways SET status=CASE status WHEN 'active' THEN 'closed' ELSE 'active' END WHERE id=?", (f["id"],)); c.commit(); msg = "✅ Status updated"
        elif u.path == "/admin/delete":
            c.execute("DELETE FROM entries WHERE giveaway_id=?", (f["id"],))
            c.execute("DELETE FROM giveaways WHERE id=?", (f["id"],)); c.commit(); msg = "🗑️ Giveaway deleted"
        elif u.path == "/admin/announcement":
            c.execute("INSERT INTO settings(k,v) VALUES('announcement',?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                      (f.get("announcement", "").strip()[:500],))
            c.execute("INSERT INTO settings(k,v) VALUES('announcement_color',?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                      (clean_color(f.get("announcement_color"),"#f5f5f5"),))
            c.commit(); msg = "✅ Announcement saved"
        elif u.path == "/admin/code":
            try:
                c.execute("INSERT INTO redeem_codes(code,reward,created_at) VALUES(?,?,?)",
                          (f.get("code", "").strip().upper(), f.get("reward", "").strip(), int(time.time())))
                c.commit(); msg = "✅ Code created"
            except sqlite3.IntegrityError:
                msg = "⚠️ That code already exists"
        elif u.path == "/admin/entry/delete":
            c.execute("DELETE FROM entries WHERE id=?", (f["id"],)); c.commit(); msg = "🗑️ Entry deleted"
        elif u.path == "/admin/code/delete":
            c.execute("DELETE FROM redeem_codes WHERE id=?", (f["id"],)); c.commit(); msg = "🗑️ Code deleted"
        elif u.path == "/admin/user/delete":
            c.execute("DELETE FROM users WHERE id=?", (f["id"],)); c.commit(); msg = "🗑️ User deleted"
        elif u.path == "/admin/post/delete":
            c.execute("DELETE FROM posts WHERE id=?", (f["id"],)); c.commit(); msg = "🗑️ Post deleted"
        elif u.path == "/admin/chat/delete":
            c.execute("DELETE FROM chat WHERE id=?", (f["id"],)); c.commit(); msg = "🗑️ Message deleted"
        else:
            msg = "?"
        c.close(); self.redirect("/admin?msg=" + quote(msg))

if __name__ == "__main__":
    init()
    start_bot()
    port = int(os.environ.get("PORT", "8080"))
    print(f"ZYN Giveaway Hub on :{port} db={DB} admin={'yes' if ADMIN_EMAIL and ADMIN_PASSWORD else 'NOT configured'} bot={'yes' if BOT_TOKEN else 'NOT configured'}")
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()
