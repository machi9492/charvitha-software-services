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
        d.execute("""CREATE TABLE IF NOT EXISTS company(key TEXT PRIMARY KEY, value TEXT DEFAULT '')""")
        d.execute("""CREATE TABLE IF NOT EXISTS employees(
          id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, role TEXT, bio TEXT DEFAULT '',
          photo TEXT DEFAULT '', sort INTEGER DEFAULT 0, created TEXT)""")
        if "service_type" not in cols:
            d.execute("ALTER TABLE requests ADD COLUMN service_type TEXT DEFAULT ''")
        if "updated" not in cols:
            d.execute("ALTER TABLE requests ADD COLUMN updated TEXT DEFAULT ''")

def now():
    return dt.datetime.now(dt.timezone(dt.timedelta(minutes=int(E("TIMEZONE_OFFSET_MINUTES", 330)))))

# ---------- company profile helpers ----------
PROFILE_KEYS = ("about", "mission", "vision", "founded", "ceo_name", "ceo_title", "ceo_message", "ceo_photo",
                "logo", "address", "phone", "email")

def profile():
    """Company profile from the database; address/phone/email fall back to the .env values."""
    p = {k: "" for k in PROFILE_KEYS}
    p.update({r["key"]: r["value"] or "" for r in db().execute("SELECT key, value FROM company")})
    p["address"] = p["address"] or E("COMPANY_ADDRESS", "")
    p["phone"] = p["phone"] or E("COMPANY_PHONE", "")
    p["email"] = p["email"] or E("COMPANY_EMAIL", "")
    p["about"] = p["about"] or E("COMPANY_INTRO", "")
    return p

def save_image(f, old=""):
    """Validate + store an uploaded image; returns (filename, error). Removes the replaced file."""
    if not f or not f.filename: return old, None
    ext = f.filename.rsplit(".", 1)[-1].lower()
    if ext not in EXT: return old, "Images must be PNG, JPG, WEBP or GIF."
    n = uuid.uuid4().hex + "." + ext
    f.save(os.path.join(UP, n)); drop_file(old)
    return n, None

def drop_file(name):
    if name:
        try: os.remove(os.path.join(UP, os.path.basename(name)))
        except OSError: pass

# ---------- public ----------
@app.route("/")
def home(): return render_template("index.html")

@app.route("/about")
def about():
    team = db().execute("SELECT * FROM employees ORDER BY sort, id").fetchall()
    return render_template("about.html", p=profile(), team=team)

@app.route("/media/<name>")
def media(name):
    """Public company images (logo, CEO photo, team photos) - only files referenced by the company page are served."""
    name = os.path.basename(name)
    used = {r["value"] for r in db().execute("SELECT value FROM company WHERE key IN ('logo','ceo_photo')")}
    used |= {r["photo"] for r in db().execute("SELECT photo FROM employees")}
    if name not in used: abort(404)
    return send_from_directory(os.path.abspath(UP), name)

@app.route("/request", methods=["GET", "POST"])
def make_request():
    # Columns reused: service=DOMAIN NAME, description=requirements (one per line),
    # service_type=selected services joined by "|", sector=sectors of the selected services.
    valid = {f"{s['name']}::{x}": (s["name"], x) for s in SECTORS for x in s["services"]}
    f = {"service": "", "sector": request.args.get("sector", ""), "services": [], "tagline": "", "contact_name": "",
         "phone": "", "email": "", "address": "", "requirements": [""]}
    if request.method == "POST":
        f.update({k: request.form.get(k, "").strip() for k in
                  ("service", "tagline", "contact_name", "phone", "email", "address", "sector")})
        picked = [v for v in dict.fromkeys(request.form.getlist("services"))
                  if v in valid and valid[v][0] == f["sector"]]
        f["services"] = picked
        reqs = [x for x in (" ".join(r.split()) for r in request.form.getlist("requirements")) if x]
        f["requirements"] = reqs or [""]
        files = [x for x in request.files.getlist("images") if x and x.filename]
        err = None
        if not f["sector"]: err = "Please choose a sector."
        elif f["sector"] not in {s["name"] for s in SECTORS}: err = "Please choose a valid sector."
        elif not f["service"]: err = "Please enter the domain name."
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
            sectors_used = f["sector"] or ", ".join(dict.fromkeys(valid[v][0] for v in picked))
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

def by_ref(ref):
    return db().execute("SELECT * FROM requests WHERE ref=?", ((ref or "").strip().upper(),)).fetchone()

def split_images(r):
    return [x for x in (r["images"] or "").split(",") if x]

def render_track(r=None, ref="", draft=None):
    """Track page. When a request is found it also shows the edit form, pre-filled from the stored request (or from `draft`
    when a save failed validation, so the customer's typing isn't lost)."""
    d = None
    if r:
        d = draft or {"service": r["service"], "tagline": r["tagline"] or "", "remove": [],
                      "requirements": [x for x in (r["description"] or "").splitlines() if x.strip()] or [""]}
    return render_template("track.html", r=r, ref=ref, d=d, imgs=split_images(r) if r else [],
                           editable=bool(r) and r["status"] != "Closed", max_images=int(E("MAX_IMAGES", 5)))

@app.route("/track", methods=["GET", "POST"])
def track():
    ref = (request.values.get("ref") or "").strip().upper()
    r = by_ref(ref) if ref else None
    if ref and not r: flash("We couldn't find that reference number. Check it and try again.", "error")
    return render_track(r, ref)

@app.route("/track/<ref>/edit", methods=["POST"])
def edit_request(ref):
    """Customer self-service edit, authorised by the unique reference number."""
    r = by_ref(ref) or abort(404)
    ref = r["ref"]
    if r["status"] == "Closed":
        flash("This request is closed, so it can no longer be edited.", "error")
        return redirect(url_for("track", ref=ref))
    current = split_images(r)
    remove = [x for x in dict.fromkeys(request.form.getlist("remove_image")) if x in current]   # only this request's own images
    keep = [x for x in current if x not in remove]
    reqs = [x for x in (" ".join(q.split()) for q in request.form.getlist("requirements")) if x]
    draft = {"service": " ".join(request.form.get("service", "").split()),
             "tagline": " ".join(request.form.get("tagline", "").split()),
             "requirements": reqs or [""], "remove": remove}
    files = [x for x in request.files.getlist("images") if x and x.filename]
    mx = int(E("MAX_IMAGES", 5)); err = None
    if not draft["service"]: err = "Please enter the domain name."
    elif len(draft["service"]) > 150 or len(draft["tagline"]) > 150: err = "Domain name and tag line can be up to 150 characters."
    elif not reqs: err = "Please keep at least one requirement."
    elif any(len(x) > 300 for x in reqs): err = "Each requirement can be up to 300 characters."
    elif len(keep) + len(files) > mx: err = f"You can have up to {mx} images in total. Remove some images or choose fewer new ones."
    elif any(x.filename.rsplit(".", 1)[-1].lower() not in EXT for x in files): err = "Images must be PNG, JPG, WEBP or GIF."
    if err:
        flash(err, "error"); return render_track(r, ref, draft)
    added = []
    for x in files:
        n = uuid.uuid4().hex + "." + x.filename.rsplit(".", 1)[-1].lower()
        x.save(os.path.join(UP, n)); added.append(n)
    db().execute("UPDATE requests SET service=?, tagline=?, description=?, images=?, updated=? WHERE id=?",
                 (draft["service"], draft["tagline"], "\n".join(reqs), ",".join(keep + added),
                  now().strftime("%Y-%m-%d %H:%M"), r["id"]))
    db().commit()
    for n in remove:                      # delete removed files from disk only after the DB update succeeded
        try: os.remove(os.path.join(UP, os.path.basename(n)))
        except OSError: pass
    flash("Your changes have been saved.", "ok")
    return redirect(url_for("track", ref=ref))

@app.route("/track/<ref>/image/<name>")
def request_image(ref, name):
    r = by_ref(ref) or abort(404)
    if name not in split_images(r): abort(404)      # the reference number only unlocks that request's own images
    return send_from_directory(os.path.abspath(UP), name)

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

@app.route(AP + "/company", methods=["GET", "POST"])
@need_admin
def admin_company():
    p = profile()
    if request.method == "POST":
        new = {k: request.form.get(k, "").strip() for k in PROFILE_KEYS if k not in ("logo", "ceo_photo")}
        for k, lim in (("about", 3000), ("mission", 800), ("vision", 800), ("ceo_message", 2500)):
            new[k] = new[k][:lim]
        err = None
        for k in ("logo", "ceo_photo"):
            if request.form.get("remove_" + k): drop_file(p[k]); new[k] = ""
            else:
                new[k], e = save_image(request.files.get(k), p[k]); err = err or e
        if new["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", new["email"]): err = "That email address doesn't look right."
        if err: flash(err)
        else:
            for k, v in new.items():
                db().execute("INSERT INTO company(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))
            db().commit(); flash("Company page saved."); return redirect(url_for("admin_company"))
        p = {**p, **{k: v for k, v in new.items() if k not in ("logo", "ceo_photo")}}
    return render_template("admin_company.html", p=p)

@app.route(AP + "/team", methods=["GET", "POST"])
@need_admin
def admin_team():
    if request.method == "POST":
        name, role = request.form.get("name", "").strip(), request.form.get("role", "").strip()
        if not name or not role: flash("Please enter the employee's name and role.")
        else:
            photo, err = save_image(request.files.get("photo"))
            if err: flash(err)
            else:
                sort = db().execute("SELECT COALESCE(MAX(sort),0)+1 FROM employees").fetchone()[0]
                db().execute("INSERT INTO employees(name,role,bio,photo,sort,created) VALUES(?,?,?,?,?,?)",
                             (name[:100], role[:100], request.form.get("bio", "").strip()[:600], photo or "", sort,
                              now().strftime("%Y-%m-%d %H:%M")))
                db().commit(); flash(f"{name} was added to the team."); return redirect(url_for("admin_team"))
    return render_template("admin_team.html", team=db().execute("SELECT * FROM employees ORDER BY sort, id").fetchall())

@app.route(AP + "/team/<int:id>/edit", methods=["POST"])
@need_admin
def edit_employee(id):
    e = db().execute("SELECT * FROM employees WHERE id=?", (id,)).fetchone() or abort(404)
    name, role = request.form.get("name", "").strip(), request.form.get("role", "").strip()
    if not name or not role:
        flash("Name and role are required."); return redirect(url_for("admin_team"))
    if request.form.get("remove_photo"): drop_file(e["photo"]); photo, err = "", None
    else: photo, err = save_image(request.files.get("photo"), e["photo"])
    if err:
        flash(err); return redirect(url_for("admin_team"))
    try: sort = int(request.form.get("sort", e["sort"]))
    except ValueError: sort = e["sort"]
    db().execute("UPDATE employees SET name=?, role=?, bio=?, photo=?, sort=? WHERE id=?",
                 (name[:100], role[:100], request.form.get("bio", "").strip()[:600], photo, sort, id))
    db().commit(); flash("Employee updated."); return redirect(url_for("admin_team"))

@app.route(AP + "/team/<int:id>/delete", methods=["POST"])
@need_admin
def delete_employee(id):
    e = db().execute("SELECT * FROM employees WHERE id=?", (id,)).fetchone() or abort(404)
    db().execute("DELETE FROM employees WHERE id=?", (id,)); db().commit(); drop_file(e["photo"])
    flash(f"{e['name']} was removed."); return redirect(url_for("admin_team"))

@app.route(AP + "/file/<name>")
@need_admin
def file(name):
    return send_from_directory(os.path.abspath(UP), name)

init_db()
if __name__ == "__main__":
    app.run(debug=True)
