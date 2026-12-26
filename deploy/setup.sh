#!/bin/bash
# Installs or updates Send to Kobo on an Ubuntu 24.04 server that already runs Caddy.
# Safe to run again: it keeps .env, the database and the books.
#
#   sudo bash deploy/setup.sh                       install the app only
#   sudo bash deploy/setup.sh your-name.duckdns.org also put it online at that address
set -euo pipefail

domain=${1:-}
app=/opt/sendtokobo
source=$(dirname "$(cd "$(dirname "$0")" && pwd)")

fail() { echo "$1" >&2; exit 1; }
[[ $EUID -eq 0 ]] || fail "Run this with sudo."
[[ -z $domain || $domain =~ ^[a-z0-9.-]+\.[a-z]+$ ]] || fail "That doesn't look like a web address: $domain"

echo "== App"
# The app gets its own user, which can't log in or read other apps' data
id sendtokobo >/dev/null 2>&1 || useradd --system --home-dir "$app" --shell /usr/sbin/nologin sendtokobo
mkdir -p "$app"
# The code belongs to root, so the app can't change itself
rm -rf "$app/templates" "$app/static"
cp -r "$source"/{app.py,schema.sql,requirements.txt,templates,static} "$app/"
chown -R root:root "$app"/{app.py,schema.sql,requirements.txt,templates,static}
chmod -R u=rwX,go=rX "$app"/{app.py,schema.sql,requirements.txt,templates,static}
[[ -x $app/.venv/bin/python ]] || python3 -m venv "$app/.venv"
"$app/.venv/bin/pip" install -q -r "$app/requirements.txt"

if [[ ! -f $app/.env ]]; then
    (umask 077; python3 -c 'import secrets; print(f"SECRET_KEY={secrets.token_hex(32)}\nONLINE=1")' > "$app/.env")
fi
chown root:sendtokobo "$app/.env"
chmod 640 "$app/.env"

install -m 644 "$source/deploy/sendtokobo.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable -q sendtokobo
systemctl restart sendtokobo

started=
for _ in {1..15}; do
    if curl -fs -o /dev/null http://127.0.0.1:8001/; then started=1; break; fi
    sleep 1
done
[[ $started ]] || fail "The app didn't start. Look at: sudo journalctl -u sendtokobo -n 50"
echo "The app is running."

[[ $domain ]] || exit 0

echo "== Web address"
# Each site gets its own file, so other sites on this server aren't touched
mkdir -p /etc/caddy/sites
cat > /etc/caddy/sites/sendtokobo.caddy <<CADDY
# Caddy gets and renews the HTTPS certificate by itself
$domain {
	reverse_proxy 127.0.0.1:8001
}

# Send http:// visitors to https:// with a 301. Caddy's own redirect is a 308, which
# the Kobo's old browser doesn't know: it shows a blank page
http://$domain {
	redir https://$domain{uri} 301
}
CADDY
grep -q '^import /etc/caddy/sites/' /etc/caddy/Caddyfile || {
    cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.before-sendtokobo
    printf '\nimport /etc/caddy/sites/*.caddy\n' >> /etc/caddy/Caddyfile
}
# Check the settings first: a mistake here would take every site down
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1 ||
    fail "Caddy doesn't accept the settings. Nothing was reloaded."
systemctl reload caddy
echo "Done. Open https://$domain"
