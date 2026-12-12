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


# ---------- Errors ----------

@app.errorhandler(413)
def handle_file_too_large(e):
    flash("File is too large. Maximum allowed size is 100 MB.", "danger")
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
        # 1. Check the file part is in the request
        if "file" not in request.files:
            flash("No file part", "danger")
            return redirect(url_for("upload"))

        file = request.files["file"]

        # 2. Check the user actually selected a file
        if file.filename == "":
            flash("No file selected", "danger")
            return redirect(url_for("upload"))

        # 3. Sanitize the filename; fall back to a random name if nothing survives
        filename = secure_filename(file.filename)
        if not filename or filename.startswith("."):
            ext = os.path.splitext(file.filename)[1].lower()
            filename = uuid.uuid4().hex + ext

        # 4. Reject file types we don't support (before touching the disk)
        base, ext = os.path.splitext(filename)
        if ext.lower() not in MIMETYPES:
            flash("Not a valid file type", "danger")
            return redirect(url_for("upload"))

        # 5. If the name is taken, try book_1.epub, book_2.epub, ...
        counter = 1
        while os.path.exists(os.path.join(UPLOAD_FOLDER, filename)):
            filename = f"{base}_{counter}{ext}"
            counter += 1

        save_path = os.path.join(UPLOAD_FOLDER, filename)
        file.save(save_path)

        # 6. Fingerprint the file, so the same book can't be added twice
        with open(save_path, "rb") as f:
            file_hash = hashlib.file_digest(f, "sha256").hexdigest()

        # 7. Read title and author; fall back to the filename and no author
        title = base
        author = None
        try:
            meta = ebookmeta.get_metadata(save_path)
            if meta.author_list:
                author = meta.author_list_to_string()
            if meta.title:
                title = meta.title
        except Exception:
            pass  # unsupported format or broken metadata: keep the fallbacks

        # 8. Save to the database; UNIQUE(file_hash) rejects duplicates
        con = get_db()
        try:
            con.execute(
                "INSERT INTO books (title, author, filename, file_hash) VALUES (?, ?, ?, ?)",
                (title, author, filename, file_hash),
            )
            con.commit()
        except sqlite3.IntegrityError:
            os.remove(save_path)
            flash("The file has already been uploaded.", "danger")
            return redirect(url_for("library"))
        finally:
            con.close()

        flash(f"Uploaded {filename}", "success")
        return redirect(url_for("library"))

    return render_template("upload.html")


@app.route("/library")
@browser_required
def library():
    # Newest first, same order as the Kobo's feed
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


# ---------- OPDS (for KOReader on the Kobo) ----------

@app.route("/opds/<token>")
def opds_feed(token):
    if not check_token(token, "kobo"):
        abort(404)

    # Newest first, so a just-uploaded book is at the top on the Kobo.
    # id breaks ties: uploaded_at only has one-second precision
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
