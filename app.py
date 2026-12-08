import hmac
import os
import uuid
import sqlite3
import hashlib
import ebookmeta
import secrets

from dotenv import load_dotenv
from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from werkzeug.utils import secure_filename

# Load variables from .env into the environment
load_dotenv()

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ["SECRET_KEY"]


# Reject uploads over 100 MB (Flask returns 413)
app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024

# Upload folder lives next to app.py, so it works on Mac and the server
UPLOAD_FOLDER = os.path.join(app.root_path, "uploads")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER

DATABASE = os.path.join(app.root_path, "library.db")

ALLOWED_EXTENSIONS = (
 ".epub", ".pdf", 
 ".mobi", ".azw", ".azw3", 
 ".cbz", ".cbr", ".djvu", 
 ".fb2", ".txt", ".rtf"  
) 

MIMETYPES = {
    ".epub": "application/epub+zip", 
    ".pdf": "application/pdf",
    ".mobi": "application/x-mobipocket-ebook"
}


@app.errorhandler(413)
def handle_file_too_large(e):
  flash('File is too large. Maximum allowed size is 100 MB.', 'danger')
  # Redirect back to the form or upload page
  return redirect(url_for("upload"))
    

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/upload", methods=["GET", "POST"])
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
        if ext.lower() not in ALLOWED_EXTENSIONS:
            flash("Not a valid file type", "danger")
            return redirect(url_for("upload"))

        # 5. If the name is taken, try book_1.epub, book_2.epub, ...
        counter = 1
        while os.path.exists(os.path.join(app.config["UPLOAD_FOLDER"], filename)):
            filename = f"{base}_{counter}{ext}"
            counter += 1

        save_path = os.path.join(app.config["UPLOAD_FOLDER"], filename)
        file.save(save_path)
        
        # filehash
        with open(save_path, "rb") as f:
            digest = hashlib.file_digest(f, "sha256")
        file_hash = digest.hexdigest()
        
        # author/title
        author = None
        title = base
        
        try:
            meta = ebookmeta.get_metadata(save_path)
            if meta.author_list:
                author = meta.author_list_to_string()
            if meta.title:
                title = meta.title
        except Exception as e:
            print(e)
            pass
            
        
        
        # Insert into library.db 
        con = get_db()
        try:
            con.execute("INSERT INTO books (title, author, filename, file_hash) VALUES (?,?,?,?)", (title, author, filename, file_hash))
            con.commit()
        
        except sqlite3.IntegrityError:
            os.remove(save_path)
            flash("The file has already been uploaded.", "danger")
            return redirect(url_for("library"))
        
        finally:
            con.close()
        
        
        
        flash(f"Uploaded {filename}", "success")
        return redirect(url_for("library"))

    else:
        return render_template("upload.html")




@app.route("/library")
def library():
    con = get_db()
    books = con.execute("SELECT * FROM books").fetchall()
    con.close()
    
    return render_template("library.html", books=books)


@app.route("/pair", methods=["GET", "POST"])
def pair():
    if request.method == "POST":
        # Generate token and hash for device
        token = secrets.token_urlsafe() 
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        
        
        # Get device name input 
        device_name = request.form.get("device_name")

        # Update table
        con = get_db()
        con.execute("INSERT INTO devices (token_hash, device_name) VALUES (?,?)", (token_hash, device_name))
        con.commit()
        con.close()
        
        link = url_for("opds_feed", token=token, _external=True)
        
        return render_template("pair_token.html", link=link)
        
    else:
        return render_template("pair.html")


def check_token(token): 
    
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    
    # Get token_hash from database
    con = get_db()
    hashes = con.execute("SELECT token_hash FROM devices").fetchall()
    con.close()
    
    hash_there = False
    
    for row in hashes:
        if hmac.compare_digest(row["token_hash"], token_hash):
            hash_there = True
            break
        
    if not hash_there:
        abort(404)

        
def get_db():
    con = sqlite3.connect(DATABASE)
    con.row_factory = sqlite3.Row
    return con


def get_mimetype(filename):
    root, ext = os.path.splitext(filename)
    ext = ext.lower()
    mimetype = MIMETYPES.get(ext, "application/octet-stream")
    return mimetype
    

@app.route("/opds/<token>")
def opds_feed(token):
    check_token(token)
    
    con = get_db()
    books = con.execute("SELECT * FROM books").fetchall()
    con.close()
    
    xml = render_template("opds.xml", books=books, token=token, get_mimetype=get_mimetype)
    return xml, 200, {"Content-Type": "application/atom+xml;profile=opds-catalog;kind=acquisition"}


@app.route("/opds/<token>/book/<int:book_id>")
def opds_download(token, book_id):
    check_token(token)
    
    con = get_db()
    book = con.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
    con.close()

    if book is None:
        abort(404)
        
    return send_from_directory(UPLOAD_FOLDER, book["filename"], mimetype=get_mimetype(book["filename"]), as_attachment=True)


if __name__ == "__main__":
    # TODO: run the app in debug mode
    ... 