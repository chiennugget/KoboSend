# Send to Kobo

#### Video demo: (https://www.youtube.com/watch?v=r_aHE9gy1dQ)

Send to Kobo is a small website that sends books from a phone to a Kobo e-reader. Nothing has to be installed on the Kobo, and there is no cable or account.

I've been a Kobo user for a few years, and one pain point was getting books onto the device itself. There are some websites that already dabble in wireless uploading of ebooks, but I found them lacking in certain areas, such as ease of use, bulk uploading etc.

## How it works

1. The Kobo opens `/k` and shows a QR code and a five-character code, such as `K7RMX`.
2. The phone scans the QR code, or opens the home page and types the code.
3. The phone picks one or more books and sends them.
4. The Kobo's page lists the books. Tapping one downloads it.
5. Fifteen minutes after the last send, the code stops working. The books are then deleted.

## Files

- **`app.py`** is the Flask application: settings, database functions, saving books and all the routes.
- **`schema.sql`** creates three tables. `transfers` holds the codes and when they expire. `sent_books` holds the books sent to each code. `wrong_guesses` counts wrong codes.
- **`templates/layout.html`** is the frame shared by the phone pages.
- **`templates/index.html`** is the home page, with instructions and the box for the code.
- **`templates/send.html`** is where books are chosen. It also lists what has been sent.
- **`templates/kobo.html`** is the page the Kobo shows.
- **`templates/error.html`** is shown for a missing page or too many wrong codes.
- **`static/styles.css`** has a few styles on top of Bootstrap.
- **`static/script.js`** warns about uploads that are too large before they start, and shows when one is running.
- **`deploy/setup.sh`** installs or updates the app on a server, and **`deploy/sendtokobo.service`** keeps it running there.
- **`requirements.txt`** lists the libraries the app needs.
- **`.env.example`** shows which settings go in `.env`.

## Design choices

**Codes instead of accounts.** Typing on an e-reader is slow and tedious, so I opted for a short code instead of logins. The code leaves out 0, O, 1, I and L, because they are easy to confuse.

**Protection against guessing.** Five characters from a set of 31 give about 28.6 million codes (31⁵), and each lasts only 15 mins. After 20 wrong codes in 15 minutes, a visitor is blocked, even if the next code is right. The limit is kept per IP address, so everyone on one home network shares it. This protects against malicious intent of the website.


**Deleting without a scheduled task.** The website deletes expired books whenever someone opens `/k` or sends something. An expired book can stay on the disk until then, but it can't be downloaded.

**A separate, plain page for the Kobo.** Kobo browser is old, so I kept the page displayed there minimal. The QR code is drawn as an HTML table of black and white squares, because the Kobo didn't show it as a picture in testing. The page reloads every ten seconds while it waits, and stops once books arrive so a reload can't interrupt a download.

**Limits.** One upload can be 100 MB, and the server stops accepting books when 250 MB is stored, so visitors can't fill the disk.

## Inital plan
**A larger sync project with a library** I wanted to make a full webapp with an inbuilt reader, library for storing books, syncing stats and more. But eventually found that that was really tough to do with the stock Kobo software. I wanted it to be accessible to as many people as possible, so I decided on this stripped back version which runs easily and is as easy to follow as possible.

**AI use** I used claude for planning and layout of the code. I used it to brainstorm a few ideas and used it to generate TODOs and help with understanding unfamiliar code and how to tackle certain issues.
