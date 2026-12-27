import os
import secrets
import sqlite3
import uuid
import xml.etree.ElementTree as ET
import zipfile

import segno
from dotenv import load_dotenv
from flask import (
    Flask,
    abort,
    flash,
    make_response,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.utils import secure_filename

# Load variables from .env into the environment
load_dotenv()

app = Flask(__name__)

# Signs the cookie that carries flash messages
app.config["SECRET_KEY"] = os.environ["SECRET_KEY"]
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

# Set ONLINE=1 in the server's .env. Leave it out at home, where there is no HTTPS
ONLINE = os.environ.get("ONLINE") == "1"
if ONLINE:
    app.config["SESSION_COOKIE_SECURE"] = True
    # The host's load balancer passes on the visitor's real IP address and http/https
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

# Reject uploads over 100 MB (Flask returns 413)
app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024

# Stop accepting books when this much is stored, so the server's disk can't fill up
MAX_STORED_BYTES = 250 * 1024 * 1024

# The database and the books live next to app.py. The tests use a different folder
DATA_FOLDER = os.environ.get("DATA_FOLDER", app.root_path)
DATABASE = os.path.join(DATA_FOLDER, "library.db")
UPLOAD_FOLDER = os.path.join(DATA_FOLDER, "uploads")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

# File types a Kobo can open without extra software, and the mimetype each is served with
MIMETYPES = {
    ".epub": "application/epub+zip",
    ".pdf": "application/pdf",
    ".mobi": "application/x-mobipocket-ebook",
    ".cbz": "application/vnd.comicbook+zip",
    ".cbr": "application/vnd.comicbook-rar",
    ".txt": "text/plain",
    ".rtf": "application/rtf",
}

# Transfer codes: no 0/O or 1/I/L, which look alike on the Kobo's screen
CODE_LETTERS = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
CODE_LENGTH = 5

# Wrong codes one visitor may enter in 15 minutes
MAX_WRONG_GUESSES = 20


# ---------- Database ----------

def get_db():
    con = sqlite3.connect(DATABASE)
    con.row_factory = sqlite3.Row
    # SQLite ignores REFERENCES unless this is switched on for each connection
    con.execute("PRAGMA foreign_keys = ON")
    return con


def init_db():
    """Create any missing tables."""
    con = get_db()
    with app.open_resource("schema.sql", "r") as f:
        con.executescript(f.read())
    con.close()


init_db()


# ---------- Transfers ----------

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
    """Return the transfer with this code, or None if it's wrong or expired.

    Every wrong code is counted. Someone who enters too many gets a 429 error,
    even for a correct code, so trying codes until one works isn't practical.
    """
    ip = request.remote_addr
    con = get_db()
    try:
        guesses = con.execute(
            "SELECT COUNT(*) FROM wrong_guesses"
            " WHERE ip = ? AND guessed_at > datetime('now', '-15 minutes')",
            (ip,),
        ).fetchone()[0]
        if guesses >= MAX_WRONG_GUESSES:
            abort(429)

        transfer = con.execute(
            "SELECT * FROM transfers WHERE code = ? AND expires_at > datetime('now')",
            (code.strip().upper(),),
        ).fetchone()
        if transfer is None:
            con.execute("INSERT INTO wrong_guesses (ip) VALUES (?)", (ip,))
            con.commit()
        return transfer
    finally:
        con.close()


def restart_timer(transfer_id):
    """Give a transfer a fresh 15 minutes."""
    con = get_db()
    con.execute(
        "UPDATE transfers SET expires_at = datetime('now', '+15 minutes') WHERE id = ?",
        (transfer_id,),
    )
    con.commit()
    con.close()


def delete_expired():
    """Delete expired transfers with their books, and old wrong guesses.

    This runs when someone opens /k or sends books, so the server needs no scheduled task.
    """
    con = get_db()
    # Collect the ids first: a transfer that expires while this runs has to wait for next time
    expired = con.execute(
        "SELECT id FROM transfers WHERE expires_at <= datetime('now')"
    ).fetchall()

    for transfer in expired:
        books = con.execute(
            "SELECT stored_name FROM sent_books WHERE transfer_id = ?", (transfer["id"],)
        ).fetchall()
        for book in books:
            try:
                os.remove(os.path.join(UPLOAD_FOLDER, book["stored_name"]))
            except FileNotFoundError:
                pass  # already gone

        # The books go first, because they refer to the transfer
        con.execute("DELETE FROM sent_books WHERE transfer_id = ?", (transfer["id"],))
        con.execute("DELETE FROM transfers WHERE id = ?", (transfer["id"],))

    con.execute("DELETE FROM wrong_guesses WHERE guessed_at <= datetime('now', '-15 minutes')")
    con.commit()
    con.close()


# ---------- Books ----------

def get_books(transfer_id):
    """Return the books sent to a transfer, oldest first."""
    con = get_db()
    books = con.execute(
        "SELECT * FROM sent_books WHERE transfer_id = ? ORDER BY id", (transfer_id,)
    ).fetchall()
    con.close()
    return books


def get_chosen_files():
    """Return the files picked in the form's "files" field."""
    # An empty file picker still sends one file with a blank name, so skip those
    return [f for f in request.files.getlist("files") if f.filename]


def storage_is_full():
    """True if there is no room left for this request's books."""
    stored = sum(entry.stat().st_size for entry in os.scandir(UPLOAD_FOLDER))
    return stored + (request.content_length or 0) > MAX_STORED_BYTES


def read_from_epub(epub, name):
    """Read one small file inside an EPUB."""
    # A tiny EPUB can unpack to gigabytes, so check the size before reading
    if epub.getinfo(name).file_size > 1024 * 1024:
        raise ValueError(f"{name} is too big")
    return epub.read(name)


def get_epub_title(path):
    """Return the title written inside an EPUB, or None if it can't be read."""
    # An EPUB is a zip file. container.xml says where the book's details are,
    # and those details include a <dc:title>
    try:
        with zipfile.ZipFile(path) as epub:
            container = ET.fromstring(read_from_epub(epub, "META-INF/container.xml"))
            details_path = container.find(".//{*}rootfile").get("full-path")
            details = ET.fromstring(read_from_epub(epub, details_path))
            title = details.findtext(".//{http://purl.org/dc/elements/1.1/}title")
            return " ".join(title.split()) or None
    except Exception:
        return None  # damaged or unusual file: the filename is used instead


def save_book(file, transfer_id):
    """Save one book for a transfer. Returns an error message, or None if it worked."""
    base, ext = os.path.splitext(file.filename)
    ext = ext.lower()
    if ext not in MIMETYPES:
        return f"{file.filename}: a Kobo can't open this type of file."

    # secure_filename() removes non-English letters, which can leave nothing: "三体" becomes ""
    safe_base = secure_filename(base) or f"book_{uuid.uuid4().hex[:8]}"
    original_name = safe_base + ext

    # Two people can send the same filename, so each file is stored under a random one
    stored_name = uuid.uuid4().hex + ext
    path = os.path.join(UPLOAD_FOLDER, stored_name)
    file.save(path)

    title = None
    if ext == ".epub":
        title = get_epub_title(path)
    if title is None:
        title = base.replace("_", " ")

    con = get_db()
    con.execute(
        "INSERT INTO sent_books (title, original_name, stored_name, transfer_id)"
        " VALUES (?, ?, ?, ?)",
        (title, original_name, stored_name, transfer_id),
    )
    con.commit()
    con.close()
    return None


# ---------- Errors ----------

@app.errorhandler(404)
def handle_not_found(e):
    return render_template("error.html", message="This page doesn't exist."), 404


@app.errorhandler(413)
def handle_too_large(e):
    flash("Those books add up to more than 100 MB. Send them in smaller batches.", "danger")
    return redirect(url_for("send", code=request.args.get("code")))


@app.errorhandler(429)
def handle_too_many_guesses(e):
    return render_template("error.html", message="Too many wrong codes. Try again in 15 minutes."), 429


# ---------- Phone pages ----------

@app.route("/")
def index():
    # The Kobo's browser names itself, so a Kobo can skip straight to its own page
    if "Kobo" in request.headers.get("User-Agent", ""):
        return redirect(url_for("kobo_start"))
    return render_template("index.html")


@app.route("/send", methods=["GET", "POST"])
def send():
    # The code is in the address (/send?code=K7RMX), so the QR code can link straight here
    code = request.args.get("code", "").strip()
    if not code:
        return redirect(url_for("index"))

    transfer = get_transfer(code)
    if transfer is None:
        flash("That code is wrong or has expired. Check the code on the Kobo.", "danger")
        return redirect(url_for("index"))

    if request.method == "POST":
        delete_expired()

        files = get_chosen_files()
        if not files:
            flash("Choose at least one book.", "danger")
        elif storage_is_full():
            flash("The server is full right now. Try again in 15 minutes.", "danger")
        else:
            # Before saving, so the transfer can't expire halfway through
            restart_timer(transfer["id"])

            errors = [save_book(file, transfer["id"]) for file in files]
            sent = errors.count(None)
            for error in errors:
                if error:
                    flash(error, "danger")
            if sent:
                flash(f"Sent {sent} {'book' if sent == 1 else 'books'}.", "success")

        # Redirect, so reloading the page doesn't send the books again
        return redirect(url_for("send", code=transfer["code"]))

    return render_template(
        "send.html",
        code=transfer["code"],
        books=get_books(transfer["id"]),
        file_types=",".join(MIMETYPES),
        max_bytes=app.config["MAX_CONTENT_LENGTH"],
    )


# ---------- Kobo pages (opened in the Kobo's own browser) ----------

def get_site_address():
    """Return the address a phone should use, such as http://192.168.1.110:5001"""
    address = request.host_url.rstrip("/")
    # The Kobo's browser leaves the port (:5001) out of the address it reports, so put it back.
    # Online there is no port to add
    port = request.environ["SERVER_PORT"]
    if not ONLINE and ":" not in request.host and port != "80":
        address += f":{port}"
    return address


@app.route("/k")
def kobo_start():
    delete_expired()
    # Redirect, so the code is in the address and reloading keeps the same one
    return redirect(url_for("kobo_page", code=create_transfer()))


@app.route("/k/<code>")
def kobo_page(code):
    transfer = get_transfer(code)
    if transfer is None:
        flash("The last code expired. Here is a new one.")
        return redirect(url_for("kobo_start"))

    site_address = get_site_address()
    send_link = site_address + url_for("send", code=transfer["code"])
    page = make_response(render_template(
        "kobo.html",
        code=transfer["code"],
        books=get_books(transfer["id"]),
        site_address=site_address,
        # Rows of 1s (black) and 0s (white), with a white border of 4 squares
        qr_code=segno.make(send_link).matrix_iter(border=4),
    ))
    # Always ask the server for this page, so new books show up
    page.headers["Cache-Control"] = "no-store"
    return page


@app.route("/k/<code>/<int:book_id>/<filename>")
def kobo_download(code, book_id, filename):
    # The filename is only there because the Kobo expects the address to end in one
    transfer = get_transfer(code)
    if transfer is None:
        flash("The last code expired. Here is a new one.")
        return redirect(url_for("kobo_start"))

    # Checking transfer_id too means a code only opens its own books
    con = get_db()
    book = con.execute(
        "SELECT * FROM sent_books WHERE id = ? AND transfer_id = ?", (book_id, transfer["id"])
    ).fetchone()
    con.close()
    if book is None:
        abort(404)

    ext = os.path.splitext(book["stored_name"])[1]
    return send_from_directory(
        UPLOAD_FOLDER,
        book["stored_name"],
        mimetype=MIMETYPES[ext],
        as_attachment=True,
        download_name=book["original_name"],
    )
