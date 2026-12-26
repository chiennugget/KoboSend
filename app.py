import hashlib
import hmac
import os
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from functools import wraps

import ebookmeta
from dotenv import load_dotenv
from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from werkzeug.utils import secure_filename

# Load variables from .env into the environment
load_dotenv()

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ["SECRET_KEY"]
SETUP_KEY = os.environ["SETUP_KEY"]

# Session cookie (holds a set-up browser's device token)
# Lax: other websites can't make your browser submit this site's forms
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
# Keep the cookie for a year, so Safari closing doesn't log you out
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=365)
# Only send the cookie over HTTPS. Set SESSION_COOKIE_SECURE=1 in the server's .env;
# leave it unset locally, where there is no HTTPS and the cookie would never be sent
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("SESSION_COOKIE_SECURE") == "1"

# Reject uploads over 100 MB (Flask returns 413)
app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024

# Upload folder lives next to app.py, so it works on Mac and the server
UPLOAD_FOLDER = os.path.join(app.root_path, "uploads")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER

DATABASE = os.path.join(app.root_path, "library.db")

# Allowed upload types and the mimetype each is served with.
MIMETYPES = {
    ".epub": "application/epub+zip",
    ".pdf": "application/pdf",
    ".mobi": "application/x-mobipocket-ebook",
    ".azw": "application/vnd.amazon.ebook",
    ".azw3": "application/vnd.amazon.ebook",
    ".cbz": "application/vnd.comicbook+zip",
    ".cbr": "application/vnd.comicbook-rar",
    ".djvu": "image/vnd.djvu",
    ".fb2": "application/x-fictionbook+xml",
    ".txt": "text/plain",
    ".rtf": "application/rtf",
}

# Transfer codes: no 0/O or 1/I/L, which look alike on the Kobo's screen
CODE_LETTERS = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
CODE_LENGTH = 5


# ---------- Helpers ----------

def get_db():
    con = sqlite3.connect(DATABASE)
    con.row_factory = sqlite3.Row
    return con


def get_mimetype(filename):
    root, ext = os.path.splitext(filename)
    return MIMETYPES.get(ext.lower(), "application/octet-stream")


def create_device(device_name, device_type):
    """Make a new device row and return its raw token (shown or stored once, never saved)."""
    token = secrets.token_urlsafe()
    token_hash = hashlib.sha256(token.encode()).hexdigest()

    con = get_db()
    con.execute(
        "INSERT INTO devices (token_hash, device_name, device_type) VALUES (?, ?, ?)",
        (token_hash, device_name, device_type),
    )
    con.commit()
    con.close()

    return token


def check_token(token, device_type):
    """True if the token belongs to a paired device of this type."""
    token_hash = hashlib.sha256(token.encode()).hexdigest()

    con = get_db()
    row = con.execute(
        "SELECT id FROM devices WHERE token_hash = ? AND device_type = ?",
        (token_hash, device_type),
    ).fetchone()
    con.close()

    return row is not None


def browser_required(f):
    """Only let in browsers that went through /setup; send everyone else there."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        token = session.get("token")
        # Check "missing" first: check_token(None, ...) would crash on .encode()
        if token is None or not check_token(token, "browser"):
            return redirect(url_for("setup"))
        return f(*args, **kwargs)
    return decorated_function


def save_book(file):
    """Save one uploaded book. Returns an error message, or None if it worked."""
    # Take the extension from the original name: secure_filename() removes
    # non-English letters, so "三体.epub" would lose its dot and be rejected
    base, ext = os.path.splitext(file.filename)
    ext = ext.lower()
    if ext not in MIMETYPES:
        return f"{file.filename}: this file type isn't supported"

    # If the name is taken, try book_1.epub, book_2.epub, ...
    safe_base = secure_filename(base) or uuid.uuid4().hex
    filename = safe_base + ext
    counter = 1
    while os.path.exists(os.path.join(UPLOAD_FOLDER, filename)):
        filename = f"{safe_base}_{counter}{ext}"
        counter += 1

    save_path = os.path.join(UPLOAD_FOLDER, filename)
    file.save(save_path)

    with open(save_path, "rb") as f:
        file_hash = hashlib.file_digest(f, "sha256").hexdigest()

    # Read title and author; fall back to the filename and no author
    title = base
    author = None
    try:
        meta = ebookmeta.get_metadata(save_path)
        if meta.author_list:
            author = meta.author_list_to_string()
        if meta.title:
            title = meta.title
    except Exception:
        pass

    con = get_db()
    try:
        con.execute(
            "INSERT INTO books (title, author, filename, file_hash) VALUES (?, ?, ?, ?)",
            (title, author, filename, file_hash),
        )
        con.commit()
    except sqlite3.IntegrityError:
        os.remove(save_path)
        return f"{file.filename}: already uploaded"
    finally:
        con.close()

    return None


def make_code():
    """Return a random code, such as K7RMX."""
    return "".join(secrets.choice(CODE_LETTERS) for _ in range(CODE_LENGTH))


def create_transfer():
    """Save a new transfer and return its code. It expires after 15 minutes (see schema.sql)."""
    con = get_db()
    try:
        while True:
            code = make_code()
            try:
                con.execute("INSERT INTO transfers (code) VALUES (?)", (code,))
                con.commit()
                return code
            except sqlite3.IntegrityError:
                pass  # code already in use: try another one
    finally:
        con.close()


def get_transfer(code):
    """Return the transfer with this code, or None if it's wrong or expired."""
    con = get_db()
    transfer = con.execute(
        "SELECT * FROM transfers WHERE code = ? AND expires_at > datetime('now')",
        (code.upper(),),
    ).fetchone()
    con.close()
    return transfer


# ---------- Errors ----------

@app.errorhandler(413)
def handle_file_too_large(e):
    flash("Those books add up to more than 100 MB. Send them in smaller batches.", "danger")
    return redirect(url_for("upload"))


# ---------- Web pages ----------

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/setup", methods=["GET", "POST"])
def setup():
    if request.method == "POST":
        device_name = request.form.get("device_name", "").strip()
        key = request.form.get("key", "")
        if not key or not device_name:
            flash("Enter a device name and the setup key.", "danger")
            return redirect(url_for("setup"))

        # Encode to bytes so non-ASCII input can't crash compare_digest
        if not hmac.compare_digest(key.encode(), SETUP_KEY.encode()):
            flash("Wrong setup key.", "danger")
            return redirect(url_for("setup"))

        session["token"] = create_device(device_name, "browser")
        session.permanent = True  # use PERMANENT_SESSION_LIFETIME instead of "until browser closes"
        return redirect(url_for("library"))

    return render_template("setup.html")


@app.route("/upload", methods=["GET", "POST"])
@browser_required
def upload():
    if request.method == "POST":
        # An empty file picker still sends one file with a blank name, so skip those
        files = [f for f in request.files.getlist("files") if f.filename]
        if not files:
            flash("Choose at least one book.", "danger")
            return redirect(url_for("upload"))

        saved = 0
        for file in files:
            error = save_book(file)
            if error:
                flash(error, "danger")
            else:
                saved += 1

        if saved:
            flash(f"Books uploaded: {saved}", "success")
        return redirect(url_for("library"))

    return render_template("upload.html")


@app.route("/library")
@browser_required
def library():
    con = get_db()
    books = con.execute("SELECT * FROM books ORDER BY uploaded_at DESC, id DESC").fetchall()
    con.close()

    return render_template("library.html", books=books)


@app.route("/pair", methods=["GET", "POST"])
@browser_required
def pair():
    if request.method == "POST":
        device_name = request.form.get("device_name", "").strip()
        if not device_name:
            flash("Enter a device name.", "danger")
            return redirect(url_for("pair"))

        token = create_device(device_name, "kobo")
        link = url_for("opds_feed", token=token, _external=True)
        return render_template("pair_token.html", link=link)

    return render_template("pair.html")


# ---------- Kobo pages (opened in the Kobo's own browser) ----------

@app.route("/k")
def kobo_start():
    # Redirect, so the code is in the address and reloading keeps the same one
    return redirect(url_for("kobo_page", code=create_transfer()))


@app.route("/k/<code>")
def kobo_page(code):
    transfer = get_transfer(code)
    if transfer is None:
        return redirect(url_for("kobo_start"))

    # TODO: replace [] with the books sent to this transfer
    return render_template("kobo.html", code=transfer["code"], books=[])


# ---------- Kobo download test ----------
# TODO: delete kobotest(), get_book() and templates/kobotest.html after the test.
#       They let anyone on the Wi-Fi download books.

@app.route("/kobotest", methods=["GET"])
def kobotest():
    return render_template("kobotest.html")


@app.route("/get/<int:book_id>/<filename>")
def get_book(book_id, filename):
    con = get_db()
    book = con.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
    con.close()

    if book is None:
        abort(404)

    return send_from_directory(
        UPLOAD_FOLDER,
        book["filename"],
        mimetype=get_mimetype(book["filename"]),
        as_attachment=True,
    )


# ---------- OPDS (for KOReader on the Kobo) ----------

@app.route("/opds/<token>")
def opds_feed(token):
    if not check_token(token, "kobo"):
        abort(404)

    con = get_db()
    books = con.execute("SELECT * FROM books ORDER BY uploaded_at DESC, id DESC").fetchall()
    con.close()

    # The feed changed when the newest book arrived; an empty library uses "now"
    if books:
        feed_updated = books[0]["uploaded_at"].replace(" ", "T") + "Z"
    else:
        feed_updated = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    xml = render_template(
        "opds.xml", books=books, token=token, feed_updated=feed_updated, get_mimetype=get_mimetype
    )
    return xml, 200, {"Content-Type": "application/atom+xml;profile=opds-catalog;kind=acquisition"}


@app.route("/opds/<token>/book/<int:book_id>")
def opds_download(token, book_id):
    if not check_token(token, "kobo"):
        abort(404)

    con = get_db()
    book = con.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
    con.close()

    if book is None:
        abort(404)

    return send_from_directory(
        UPLOAD_FOLDER, book["filename"], mimetype=get_mimetype(book["filename"]), as_attachment=True
    )
