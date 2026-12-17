import os, re, uuid, secrets, sqlite3, datetime as dt
from functools import wraps
from flask import (Flask, g, render_template, request, redirect, url_for,
                   session, flash, abort, send_from_directory)
from dotenv import load_dotenv

load_dotenv()
E = os.getenv
app = Flask(__name__)
app.secret_key = E("SECRET_KEY", "dev")
app.config.update(MAX_CONTENT_LENGTH=int(E("MAX_UPLOAD_MB", 15)) * 1024 * 1024,
                  SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_HTTPONLY=True)
DB, UP = E("DATABASE", "charivatha.db"), E("UPLOAD_DIR", "uploads")
os.makedirs(UP, exist_ok=True)
EXT = {"png", "jpg", "jpeg", "webp", "gif"}
STATUSES = ["New", "In progress", "Demo shared", "Closed"]
DEMO_DAYS = int(E("DEMO_DAYS", 3))
AP = "/" + E("ADMIN_PATH", "/charvitha-admin").strip("/")   # separate, non-public admin URL
ADMIN_HOST = E("ADMIN_HOST", "").strip().lower()             # e.g. admin.charvithasoftwaresolutions.in (empty = no host split)

SECTORS = []
for i in range(1, 30):
    if E(f"SECTOR{i}_NAME"):
        SECTORS.append({"name": E(f"SECTOR{i}_NAME"),
                        "services": [s.strip() for s in E(f"SECTOR{i}_SERVICES", "").split("|") if s.strip()]})

@app.before_request
def split_hosts():
    """With ADMIN_HOST set: the admin lives ONLY on that subdomain; the public site never serves admin pages."""
    if not ADMIN_HOST: return
    host = request.host.split(":")[0].lower()
    is_admin_path = request.path == AP or request.path.startswith(AP + "/")
    if host == ADMIN_HOST:
        if request.path == "/": return redirect(AP)
        if not (is_admin_path or request.endpoint == "static"): abort(404)
    elif is_admin_path: abort(404)

@app.context_processor
def inject():
    return dict(co={k: E(k, "") for k in ("COMPANY_NAME", "COMPANY_SHORT", "COMPANY_TAGLINE", "COMPANY_INTRO",
                                          "COMPANY_PHONE", "COMPANY_EMAIL", "COMPANY_ADDRESS")},
                sectors=SECTORS, demo_days=DEMO_DAYS, statuses=STATUSES)

def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB); g.db.row_factory = sqlite3.Row
    return g.db

@app.teardown_appcontext
def close(_):
    d = g.pop("db", None)
    if d: d.close()

def init_db():
    with sqlite3.connect(DB) as d:
        d.execute("""CREATE TABLE IF NOT EXISTS requests(
          id INTEGER PRIMARY KEY AUTOINCREMENT, ref TEXT UNIQUE, sector TEXT, service TEXT, description TEXT,
          tagline TEXT, contact_name TEXT, phone TEXT, email TEXT, address TEXT, images TEXT DEFAULT '',
          status TEXT DEFAULT 'New', demo_url TEXT DEFAULT '', admin_note TEXT DEFAULT '',
          created TEXT, expected TEXT)""")
        cols = [c[1] for c in d.execute("PRAGMA table_info(requests)")]
        if "service_type" not in cols:
            d.execute("ALTER TABLE requests ADD COLUMN service_type TEXT DEFAULT ''")

def now():
    return dt.datetime.now(dt.timezone(dt.timedelta(minutes=int(E("TIMEZONE_OFFSET_MINUTES", 330)))))

# ---------- public ----------
@app.route("/")
def home(): return render_template("index.html")

@app.route("/request", methods=["GET", "POST"])
def make_request():
    # Columns reused: service=DOMAIN NAME, description=requirements (one per line),
    # service_type=selected services joined by "|", sector=sectors of the selected services.
    valid = {f"{s['name']}::{x}": (s["name"], x) for s in SECTORS for x in s["services"]}
    f = {"service": "", "sector": request.args.get("sector", ""), "services": [], "tagline": "", "contact_name": "",
         "phone": "", "email": "", "address": "", "requirements": [""]}
    if request.method == "POST":
        f.update({k: request.form.get(k, "").strip() for k in
                  ("service", "tagline", "contact_name", "phone", "email", "address")})
        picked = [v for v in dict.fromkeys(request.form.getlist("services")) if v in valid]
        f["services"] = picked
        reqs = [x for x in (" ".join(r.split()) for r in request.form.getlist("requirements")) if x]
        f["requirements"] = reqs or [""]
        files = [x for x in request.files.getlist("images") if x and x.filename]
        err = None
        if not f["service"]: err = "Please enter the domain name."
        elif not reqs: err = "Please add at least one requirement."
        elif not f["contact_name"]: err = "Please enter the contact name."
        elif not f["phone"]: err = "Please enter the phone number."
        elif not 7 <= len(re.sub(r"\D", "", f["phone"])) <= 15: err = "That phone number doesn't look right."
        elif not f["email"]: err = "Please enter the email address."
        elif not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", f["email"]): err = "That email address doesn't look right."
        elif len(files) > int(E("MAX_IMAGES", 5)): err = f"You can upload up to {E('MAX_IMAGES', 5)} images."
        elif any(x.filename.rsplit(".", 1)[-1].lower() not in EXT for x in files): err = "Images must be PNG, JPG, WEBP or GIF."
        if err: flash(err)
        else:
            names = []
            for x in files:
                n = uuid.uuid4().hex + "." + x.filename.rsplit(".", 1)[-1].lower()
                x.save(os.path.join(UP, n)); names.append(n)
            ref = "CHS-" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))
            t = now()
            sectors_used = ", ".join(dict.fromkeys(valid[v][0] for v in picked))
            services_used = "|".join(valid[v][1] for v in picked)
            db().execute("""INSERT INTO requests(ref,sector,service,service_type,description,tagline,contact_name,phone,email,
                address,images,created,expected) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (ref, sectors_used, f["service"], services_used, "\n".join(reqs), f["tagline"], f["contact_name"],
                 f["phone"], f["email"], f["address"], ",".join(names), t.strftime("%Y-%m-%d %H:%M"),
                 (t + dt.timedelta(days=DEMO_DAYS)).strftime("%d %b %Y")))
            db().commit()
            return redirect(url_for("done", ref=ref))
    return render_template("request.html", f=f)

@app.route("/done/<ref>")
def done(ref):
    r = db().execute("SELECT * FROM requests WHERE ref=?", (ref,)).fetchone() or abort(404)
    return render_template("done.html", r=r)

@app.route("/track", methods=["GET", "POST"])
def track():
    r = None
    if request.method == "POST":
        r = db().execute("SELECT * FROM requests WHERE ref=?", (request.form.get("ref", "").strip().upper(),)).fetchone()
        if not r: flash("We couldn't find that reference number. Check it and try again.")
    return render_template("track.html", r=r)

# ---------- admin ----------
def need_admin(fn):
    @wraps(fn)
    def w(*a, **k):
        return fn(*a, **k) if session.get("admin") else redirect(url_for("login"))
    return w

@app.route(AP + "/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        if request.form["user"] == E("ADMIN_USER") and request.form["password"] == E("ADMIN_PASSWORD"):
            session["admin"] = True; return redirect(url_for("admin"))
        flash("Incorrect username or password.")
    return render_template("login.html")

@app.route(AP + "/logout")
def logout():
    session.clear(); return redirect(url_for("login"))

@app.route(AP, strict_slashes=False)
@need_admin
def admin():
    st, q = request.args.get("status", ""), request.args.get("q", "").strip()
    sql, a = "SELECT * FROM requests WHERE 1=1", []
    if st: sql += " AND status=?"; a.append(st)
    if q: sql += " AND (ref LIKE ? OR service LIKE ? OR contact_name LIKE ? OR phone LIKE ? OR email LIKE ?)"; a += [f"%{q}%"] * 5
    return render_template("admin.html", rows=db().execute(sql + " ORDER BY id DESC", a).fetchall(), st=st, q=q)

@app.route(AP + "/<int:id>", methods=["GET", "POST"])
@need_admin
def detail(id):
    r = db().execute("SELECT * FROM requests WHERE id=?", (id,)).fetchone() or abort(404)
    if request.method == "POST":
        s = request.form.get("status")
        if s not in STATUSES: abort(400)
        url = request.form.get("demo_url", "").strip()
        if url and not re.match(r"https?://", url): url = "https://" + url
        db().execute("UPDATE requests SET status=?, demo_url=?, admin_note=? WHERE id=?",
                     (s, url, request.form.get("admin_note", "").strip(), id))
        db().commit(); flash("Saved."); return redirect(url_for("detail", id=id))
    return render_template("detail.html", r=r)

@app.route(AP + "/file/<name>")
@need_admin
def file(name):
    return send_from_directory(os.path.abspath(UP), name)

init_db()
if __name__ == "__main__":
    app.run(debug=True)
