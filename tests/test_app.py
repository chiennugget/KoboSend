import io
import os
import re
import sys
import tempfile
import zipfile

import pytest
import segno

# Use a temporary folder, so the tests never touch the real database or books.
# This has to happen before app.py is imported
os.environ["DATA_FOLDER"] = tempfile.mkdtemp()
os.environ["SECRET_KEY"] = "test"
os.environ["ONLINE"] = "0"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as kobo  # noqa: E402

KOBO_BROWSER = "Mozilla/5.0 (Linux; U; Android 2.0; en-us;) AppleWebKit/538.1 (Kobo Touch)"


# ---------- Helpers ----------

@pytest.fixture(autouse=True)
def empty_app():
    """Start every test with no transfers, books or files."""
    con = kobo.get_db()
    for table in ("sent_books", "transfers", "wrong_guesses"):
        con.execute(f"DELETE FROM {table}")
    con.commit()
    con.close()
    for name in os.listdir(kobo.UPLOAD_FOLDER):
        os.remove(os.path.join(kobo.UPLOAD_FOLDER, name))


@pytest.fixture
def client():
    return kobo.app.test_client()


@pytest.fixture
def code():
    return kobo.create_transfer()


def run_sql(sql, *values):
    con = kobo.get_db()
    rows = con.execute(sql, values).fetchall()
    con.commit()
    con.close()
    return rows


def make_epub(title, details_size=0):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as epub:
        epub.writestr(
            "META-INF/container.xml",
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="book.opf"/></rootfiles></container>',
        )
        epub.writestr(
            "book.opf",
            '<package xmlns="http://www.idpf.org/2007/opf"><metadata'
            f' xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{title}</dc:title></metadata>'
            "</package>" + " " * details_size,
        )
    return data.getvalue()


def send_books(client, code, *books):
    """Send (filename, contents) pairs and return the page that follows."""
    files = [(io.BytesIO(contents), name) for name, contents in books]
    page = client.post(f"/send?code={code}", data={"files": files}, follow_redirects=True)
    return page.get_data(as_text=True)


def get_links(client, code):
    """Return the download links on the Kobo's page."""
    page = client.get(f"/k/{code}").get_data(as_text=True)
    return re.findall(r'class="book" href="(.*?)"', page)


def expire(code):
    run_sql("UPDATE transfers SET expires_at = datetime('now', '-1 second') WHERE code = ?", code)


# ---------- Sending and downloading ----------

def test_book_goes_from_phone_to_kobo(client):
    # The Kobo and the phone are two separate browsers
    phone = kobo.app.test_client()
    code = client.get("/k").headers["Location"].split("/")[-1]
    assert get_links(client, code) == []

    book = make_epub("Project Hail Mary")
    page = send_books(phone, code, ("hail_mary.epub", book))
    assert "Sent 1 book." in page
    assert "Project Hail Mary" in page

    [link] = get_links(client, code)
    assert link.endswith("/hail_mary.epub")
    download = client.get(link)
    assert download.data == book
    assert download.mimetype == "application/epub+zip"
    assert "filename=hail_mary.epub" in download.headers["Content-Disposition"]


def test_several_books_with_the_same_name(client, code):
    page = send_books(client, code, ("book.pdf", b"one"), ("book.pdf", b"two"))
    assert "Sent 2 books." in page
    assert [client.get(link).data for link in get_links(client, code)] == [b"one", b"two"]


def test_same_book_to_two_kobos(client, code):
    other = kobo.create_transfer()
    for c in (code, other):
        assert "Sent 1 book." in send_books(client, c, ("a.txt", b"same"))


def test_code_ignores_case_and_spaces(client, code):
    assert client.get(f"/send?code=%20{code.lower()}%20").status_code == 200


def test_unsupported_file_is_skipped_and_the_rest_sent(client, code):
    page = send_books(client, code, ("virus.exe", b"x"), ("NOTES.TXT", b"y"))
    assert "virus.exe: a Kobo can&#39;t open this type of file." in page
    assert "Sent 1 book." in page
    assert len(os.listdir(kobo.UPLOAD_FOLDER)) == 1


def test_no_file_chosen(client, code):
    assert "Choose at least one book." in send_books(client, code, ("", b""))


def test_non_english_filename(client, code):
    page = send_books(client, code, ("三体.pdf", b"x"))
    assert "三体" in page
    [link] = get_links(client, code)
    assert re.search(r"/book_[0-9a-f]{8}\.pdf$", link)
    assert client.get(link).status_code == 200


def test_filename_cannot_escape_the_folder(client, code):
    send_books(client, code, ("../../evil.txt", b"x"))
    [name] = os.listdir(kobo.UPLOAD_FOLDER)
    assert re.fullmatch(r"[0-9a-f]{32}\.txt", name)


def test_title_is_escaped(client, code):
    page = send_books(client, code, ("a.epub", make_epub("&lt;script&gt;alert(1)&lt;/script&gt;")))
    assert "<script>alert" not in page
    assert "&lt;script&gt;alert" in page


@pytest.mark.parametrize("contents", [
    b"not a zip file",
    make_epub(""),
    make_epub("Too big", details_size=2 * 1024 * 1024),
])
def test_unreadable_epub_uses_its_filename(client, code, contents):
    assert "My Book" in send_books(client, code, ("My_Book.epub", contents))


# ---------- Codes ----------

def test_wrong_code(client):
    page = client.get("/send?code=ZZZZZ", follow_redirects=True).get_data(as_text=True)
    assert "That code is wrong or has expired." in page


def test_missing_code_goes_home(client):
    assert client.get("/send").headers["Location"] == "/"


def test_too_many_wrong_codes_blocks_correct_ones_too(client, code):
    for _ in range(kobo.MAX_WRONG_GUESSES):
        assert client.get("/send?code=ZZZZZ").status_code == 302
    assert client.get(f"/send?code={code}").status_code == 429
    assert client.get(f"/k/{code}").status_code == 429

    # Other visitors aren't affected, and the block ends after 15 minutes
    other = {"REMOTE_ADDR": "10.0.0.9"}
    assert client.get(f"/send?code={code}", environ_overrides=other).status_code == 200
    run_sql("UPDATE wrong_guesses SET guessed_at = datetime('now', '-16 minutes')")
    assert client.get(f"/send?code={code}").status_code == 200


def test_code_only_opens_its_own_books(client, code):
    send_books(client, code, ("secret.txt", b"x"))
    [link] = get_links(client, code)
    other = kobo.create_transfer()
    assert client.get(link.replace(code, other)).status_code == 404


# ---------- Expiry ----------

def test_expired_code_gives_the_kobo_a_new_one(client, code):
    expire(code)
    page = client.get(f"/k/{code}", follow_redirects=True)
    assert "Here is a new one." in page.get_data(as_text=True)
    assert not page.request.path.endswith(code)


def test_expired_books_cannot_be_downloaded(client, code):
    send_books(client, code, ("a.txt", b"x"))
    [link] = get_links(client, code)
    expire(code)
    assert client.get(link).headers["Location"] == "/k"


def test_expired_books_are_deleted_and_others_kept(client, code):
    other = kobo.create_transfer()
    send_books(client, code, ("old.txt", b"old"))
    send_books(client, other, ("new.txt", b"new"))
    expire(code)

    client.get("/k")

    assert len(os.listdir(kobo.UPLOAD_FOLDER)) == 1
    assert [row["original_name"] for row in run_sql("SELECT * FROM sent_books")] == ["new.txt"]
    assert run_sql("SELECT * FROM transfers WHERE code = ?", code) == []


def test_sending_restarts_the_timer(client, code):
    run_sql("UPDATE transfers SET expires_at = datetime('now', '+1 minute')")
    send_books(client, code, ("a.txt", b"x"))
    assert run_sql("SELECT expires_at > datetime('now', '+14 minutes') FROM transfers")[0][0]


# ---------- Limits ----------

def test_upload_too_large(client, code, monkeypatch):
    monkeypatch.setitem(kobo.app.config, "MAX_CONTENT_LENGTH", 100)
    page = send_books(client, code, ("a.txt", b"x" * 200))
    assert "more than 100 MB" in page
    assert code in page  # still on the same code
    assert os.listdir(kobo.UPLOAD_FOLDER) == []


def test_full_server(client, code, monkeypatch):
    monkeypatch.setattr(kobo, "MAX_STORED_BYTES", 100)
    assert "The server is full" in send_books(client, code, ("a.txt", b"x" * 200))
    assert os.listdir(kobo.UPLOAD_FOLDER) == []


# ---------- Pages ----------

def test_home_page_sends_a_kobo_to_its_own_page(client):
    assert client.get("/").status_code == 200
    kobo_page = client.get("/", headers={"User-Agent": KOBO_BROWSER})
    assert kobo_page.headers["Location"] == "/k"


def test_kobo_page_reloads_only_while_waiting(client, code):
    assert 'http-equiv="refresh"' in client.get(f"/k/{code}").get_data(as_text=True)
    send_books(client, code, ("a.txt", b"x"))
    assert 'http-equiv="refresh"' not in client.get(f"/k/{code}").get_data(as_text=True)


@pytest.mark.parametrize("host, port, online, address", [
    ("192.168.1.5:5001", "5001", False, "http://192.168.1.5:5001"),
    ("192.168.1.5", "5001", False, "http://192.168.1.5:5001"),  # what the Kobo sends
    ("example.com", "8000", True, "http://example.com"),
])
def test_qr_code_has_the_right_address(client, code, monkeypatch, host, port, online, address):
    monkeypatch.setattr(kobo, "ONLINE", online)
    page = client.get(
        f"/k/{code}", headers={"Host": host}, environ_overrides={"SERVER_PORT": port}
    ).get_data(as_text=True)
    assert f"or go to {address} and enter" in page

    # Rebuild the QR code from the table and compare it with a correct one
    rows = re.findall(r"<tr>(.*?)</tr>", page)
    drawn = [["dark" in square for square in re.findall(r"<td(.*?)>", row)] for row in rows]

    qr_code = segno.make(f"{address}/send?code={code}")
    assert drawn == [[bool(square) for square in row] for row in qr_code.matrix_iter(border=4)]


def test_unknown_page(client):
    page = client.get("/nothing-here")
    assert page.status_code == 404
    assert "This page doesn&#39;t exist." in page.get_data(as_text=True)
