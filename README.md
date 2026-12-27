# Send to Kobo

Send books from your phone or computer to your Kobo over Wi-Fi. There's no cable, no account and nothing to install.

**Website: [sendkobo.duckdns.org](https://sendkobo.duckdns.org)**

## How to use it

1. **On your Kobo,** connect to Wi-Fi, open the web browser and go to **sendkobo.duckdns.org**. It shows a QR code and a 5-character code.
2. **On your phone,** scan the QR code. You can also open [sendkobo.duckdns.org](https://sendkobo.duckdns.org) on any device and type the code.
3. **Choose your books** and tap **Send**.
4. **Back on your Kobo,** the books appear within about 10 seconds. Tap each one to download it.

To send more, use the same code again, then tap **Refresh** on the Kobo.

## Good to know

- **Time limit:** a code lasts 15 minutes, and sending books restarts the 15 minutes. When it runs out, the books are deleted from the server, so download them before then. Books already on your Kobo stay there.
- **File types:** EPUB, PDF, MOBI, CBZ, CBR, TXT and RTF.
- **Size:** up to 100 MB at a time.
- **Privacy:** anyone who has your code can see and download the books you sent with it until it expires, so don't share it.

## If something goes wrong

| Problem | Try this |
|---|---|
| "That code is wrong or has expired" | Check the code on the Kobo. If it's old, tap **Refresh** there to get a new one |
| The books don't appear on the Kobo | Tap **Refresh**, and check that both devices show the same code |
| "Too many wrong codes" | Wait 15 minutes, then try again |
| "The server is full right now" | Wait 15 minutes, then try again |
| "A Kobo can't open this type of file" | Convert the book to EPUB first |

## Run your own copy

The code is in [`kobosend-code`](kobosend-code), and its [README](kobosend-code/README.md) explains how it works and has a video demo. It's a Flask app that needs Python 3 on a Mac or Linux computer.

```bash
cd kobosend-code
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env     # then open .env and fill in SECRET_KEY
.venv/bin/flask run --host 0.0.0.0 --port 5001
```

Keep the Kobo and phone on the same Wi-Fi as the computer. On the Kobo, open the computer's network address with the port, such as `http://192.168.1.110:5001`.

To put it online, use `deploy/setup.sh` on an Ubuntu 24.04 server that already runs [Caddy](https://caddyserver.com). The steps are at the top of that file.
