# Varsis with Docker Compose

The app's own Docker setup: PostgreSQL, the backend and the frontend (nginx) as containers, plus Caddy for HTTPS on
a server. Everything for it is in this folder (the compose files and your settings in `.env`), except the
`Caddyfile`, which is in `../caddy/` with Caddy's Dockerfile.
Run every `docker compose` command **in this folder** (`docker`): Compose reads the `.env` next to the
compose files, both for the `${...}` values in them and for the backend's settings. The backend gets only its own
variables from it, by name (`environment` in `compose.yml`).

![Request path through the containers: Caddy (HTTPS, Coraza WAF) → frontend nginx (Vue files, /api proxy) → backend uvicorn + FastAPI → PostgreSQL, with Mailpit for dev email and the DATA_DIR folders on the host](architecture.svg)

Every request goes through Caddy, then nginx. nginx serves the Vue app's files itself and passes only `/api/…` on to
uvicorn in the backend container; only the backend talks to the database. Containers reach each other by service
name (`frontend:80`, `backend:8000`, `db:5432`), and only over the networks they share: `edge` (Caddy, nginx), `app`
(nginx, the backend, Mailpit) and `db` (the backend and PostgreSQL, with no way out to the internet). So Caddy can't
reach the backend directly, and nginx can't reach the database. Only Caddy publishes ports to the outside. Mailpit
runs only with `--profile dev`. The containers are named `varsis-…` (the project name in `compose.yml`).

## Run on your computer

```bash
cd docker
cp ../.env.example .env        # then set SECRET_KEY, POSTGRES_PASSWORD, ADMIN_EMAILS (and SMTP for production)
docker compose --profile dev up --build
```

`--profile dev` adds Mailpit, which catches the emails the app sends (sign-up links). Leave it out in production,
where `.env` has real SMTP values.

All data is stored in folders under `DATA_DIR` (default `/varsis`): `postgres`, `music`, `covers`. The security log
is in `LOG_DIR/backend` (default `/var/log/varsis/backend`). The backend runs as user ID 10001, so these three have to
belong to it (once, before the first start):

```bash
sudo mkdir -p /varsis/music /varsis/covers /var/log/varsis/backend
sudo chown -R 10001:10001 /varsis/music /varsis/covers /var/log/varsis/backend
sudo chmod 700 /var/log/varsis/backend    # only root and the backend can read the security log
```

| Service | URL |
|---|---|
| App | http://localhost:8080 |
| Mailpit (dev emails, with `--profile dev`) | http://localhost:8025 |

## Deploy with HTTPS

On a server with a public address, add `compose.https.yml` to the compose file:

```bash
docker compose -f compose.yml -f compose.https.yml up -d --build
```

It starts Caddy on ports 80 and 443, which gets a Let's Encrypt certificate for `DOMAIN` (set it in `.env`, e.g.
`DOMAIN=music.example.com`) and renews it. The app is then only reachable at `https://DOMAIN`; port 8080 is closed.
Before the first start, the domain's DNS record must point at the server and ports 80 and 443 must be open. Needs
Docker Compose 2.24 or newer.

## Deploying on a server, step by step

From an empty Linux server to `https://music.example.com`. Caddy (from `compose.https.yml`) gets the
certificate and is the only thing reachable from outside. Replace `music.example.com`, `example.com` and
`SERVER_IP` with your own values.

### What you need

- A server with a public IP address where you can open ports 80 and 443. Nothing else may be listening on them
  (check with `sudo ss -tlnp | grep -E ':(80|443) '`).
- A domain whose DNS records you can edit.
- An account at a mail provider that offers SMTP (Resend, Brevo, Mailgun…). The app sends sign-up and
  password-reset mails.
- Enough disk for the music: lossless albums are 300-500 MB each, and every user may upload `DEFAULT_QUOTA_GB`.

### 1. DNS

Add an `A` record for `music.example.com` that points at `SERVER_IP`.

On Cloudflare, set the record to **DNS only** (grey cloud). Proxied (orange) records reject requests over 100 MB,
which breaks uploads: the upload page sends parts of up to 500 MB.

### 2. Email sender

1. At the mail provider, add a sending domain. A subdomain such as `mail.example.com` keeps it apart from other
   mail on the domain.
2. Add the DNS records the provider shows (SPF, DKIM) and wait until the provider marks the domain as verified.
   Without them, sign-up mails land in spam.
3. Create an SMTP password or API key. You need it in step 4.

### 3. Prepare the server

```bash
curl -fsSL https://get.docker.com | sudo sh      # Docker with the compose plugin
docker compose version                           # needs 2.24 or newer
sudo apt install -y git
sudo ufw allow OpenSSH && sudo ufw allow 80,443/tcp && sudo ufw enable
```

Also open ports 80 and 443 in the hosting provider's own firewall, if it has one. The commands below use
`docker compose` and run in the `docker` folder; put `sudo` in front unless your user is in the `docker` group.

### 4. Configure

```bash
git clone https://github.com/grobolsek/varsis-app.git && cd varsis-app/docker
cp ../.env.example .env
openssl rand -hex 32     # run twice: one value for SECRET_KEY, one for POSTGRES_PASSWORD
```

Set these in `.env` (in the `docker` folder):

| Variable | Value |
|---|---|
| `SECRET_KEY`, `POSTGRES_PASSWORD` | the two values from `openssl`. Never reuse the ones from a development `.env` |
| `DOMAIN` | `music.example.com`, without `https://`. `APP_URL` is then ignored |
| `COMPOSE_FILE` | `compose.yml:compose.https.yml` (add this line), so that every `docker compose` command uses both files |
| `ADMIN_EMAILS` | your own address; more than one separated by commas |
| `DATA_DIR` | the folder for all data, on the disk with the most free space (`df -h` lists them). Default `/varsis` |
| `DEFAULT_QUOTA_GB` | upload space per user. Lower it on a small disk |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS` | from the mail provider. Port 587 with `SMTP_TLS=true`, or port 465 |
| `SMTP_FROM` | an address on the sending domain from step 2, e.g. `varsis@mail.example.com` |

Example for Resend: `SMTP_HOST=smtp.resend.com`, `SMTP_PORT=587`, `SMTP_USER=resend`, `SMTP_PASS=<API key>`,
`SMTP_TLS=true`.

### 5. Start

```bash
# Your DATA_DIR and LOG_DIR. The backend runs as user 10001; only it and root may read the security log.
sudo mkdir -p /varsis/music /varsis/covers /var/log/varsis/backend
sudo chown -R 10001:10001 /varsis/music /varsis/covers /var/log/varsis/backend
sudo chmod 700 /var/log/varsis/backend
docker compose up -d --build
docker compose ps                         # backend and db turn "healthy" after a few seconds
docker compose logs caddy | grep -i certificate
curl -I https://music.example.com         # HTTP/2 200
```

Caddy asks Let's Encrypt for the certificate on the first start; this takes up to a minute and needs step 1 to be
done. The certificate is kept in `DATA_DIR/caddy` and renewed automatically.

### 6. First login

1. Open `https://music.example.com` and sign up with **every** address in `ADMIN_EMAILS` straight away, then click
   the link in the confirmation mail. An admin address without an account can be registered by anyone.
2. Check that the mail arrived in the inbox, not in spam.
3. Test from a phone on mobile data: log in, upload an album, play a track and seek in it.

Other people sign up themselves; you approve them under account menu → **Admin**.

## Updating

```bash
git pull                     # in the docker folder
docker compose up -d --build
```

If your `music` and `covers` folders are from before the backend ran as user 10001 (they belong to root), give them
to it once: `sudo chown -R 10001:10001 /varsis/music /varsis/covers` (your `DATA_DIR`).

### Containers named `docker-…`: once, before the first `up` with this version

`compose.yml` names the project `varsis`. Containers started before that are called `docker-backend-1` and so on, and
`docker compose` no longer sees them. Stop them by their old name **before** starting the new ones: otherwise two
PostgreSQL servers would run on the same data folder, which can damage the database (and the new Caddy wouldn't get
ports 80 and 443).

```bash
git pull
docker compose -p docker down     # the old containers; everything in DATA_DIR stays
sudo mkdir -p /var/log/varsis/backend && sudo chown 10001:10001 /var/log/varsis/backend && sudo chmod 700 /var/log/varsis/backend
docker compose up -d --build
docker ps --format '{{.Names}}'   # only varsis-… names
```

## Monitoring

`compose.monitoring.yml` adds:

| Service | What it does |
|---|---|
| Prometheus | Every 15 s, reads the metrics of the backend, Caddy, PostgreSQL (postgres-exporter), the server (node-exporter) and each container (cAdvisor). Keeps them 30 days (at most 5 GB) and checks the alert rules in `monitoring/prometheus/rules/` |
| Alertmanager | Sends the alerts: email, critical ones also as a push message, and a heartbeat every 5 minutes |
| Grafana | Dashboards. Only on the server's `127.0.0.1:3000` (SSH tunnel: `ssh -L 3000:localhost:3000 server`, then http://localhost:3000) |

None of them is reachable from the internet. They have their own network, `monitoring`; Prometheus is also on `app` and
`edge` (it reads the backend's and Caddy's metrics), postgres-exporter on `db`. The backend's `/metrics` is only
reachable from those networks: nginx passes only `/api/` on. What each alert means and what to do:
[`monitoring/runbooks.md`](../monitoring/runbooks.md).

Prometheus also checks Caddy, so run monitoring together with `compose.https.yml` (without it, `TargetDown` fires for
Caddy).

### 1. Outside services

- **Uptime check** from outside the server, e.g. UptimeRobot (free): an HTTPS monitor of
  `https://music.example.com/api/health` every 5 minutes that expects `"ok":true`, with the certificate-expiry
  reminder on. It is the only check that sees DNS, the certificate, the firewall and the whole server the way a
  visitor does; Prometheus can't report that its own server is down.
- **Heartbeat** for the dead man's switch, e.g. healthchecks.io: a check with period 5 minutes and grace 10 minutes
  that notifies you. You need its ping URL.
- **Push**: a service that takes Alertmanager's webhook, e.g. an [ntfy](https://ntfy.sh) topic with a long random
  name, subscribed in the ntfy app. You need its URL.
- **Email**: at Resend, a second API key with "Sending access" only, for the alerts. If the app's key is revoked or
  rate-limited, the alerts still go out.

### 2. Data folders and secret files

```bash
# Your DATA_DIR. Prometheus and Alertmanager run as UID 65534, Grafana as 472.
sudo mkdir -p /varsis/prometheus /varsis/alertmanager /varsis/grafana
sudo chown 65534:65534 /varsis/prometheus /varsis/alertmanager && sudo chown 472:472 /varsis/grafana

mkdir -p secrets
openssl rand -base64 24 | tr -d '\n' > secrets/grafana_admin_password
openssl rand -hex 24 | tr -d '\n' > secrets/postgres_exporter_password
cp ../monitoring/alertmanager/alertmanager.yml.example secrets/alertmanager.yml   # then put your address in it
# Paste each value and press Enter (read -s keeps it out of the screen and the shell history):
read -rs V && printf '%s' "$V" > secrets/alertmanager_smtp_password && unset V   # the Resend key for alerts
read -rs V && printf '%s' "$V" > secrets/alertmanager_push_url && unset V        # the push URL
read -rs V && printf '%s' "$V" > secrets/alertmanager_heartbeat_url && unset V   # the heartbeat ping URL
sudo chown 472 secrets/grafana_admin_password
sudo chown 65534 secrets/postgres_exporter_password secrets/alertmanager*
sudo chmod 400 secrets/*
```

The files in `secrets/` aren't in git and reach only the container that needs them (as `/run/secrets/…`), not the
backend and not `docker inspect`. Check `secrets/alertmanager.yml` with the command in its first lines.

### 3. A database role for the exporter

postgres-exporter logs in as its own role, which may only read statistics (`pg_monitor`). Once:

```bash
docker compose up -d db
printf "CREATE ROLE postgres_exporter LOGIN PASSWORD '%s'; GRANT pg_monitor TO postgres_exporter; GRANT CONNECT ON DATABASE varsis TO postgres_exporter;" \
  "$(sudo cat secrets/postgres_exporter_password)" | docker compose exec -T db psql -U varsis
```

### 4. Start and check

Add the file to `COMPOSE_FILE` in `.env`: `COMPOSE_FILE=compose.yml:compose.https.yml:compose.monitoring.yml`. Then:

```bash
docker compose up -d
docker compose exec prometheus promtool query instant http://localhost:9090 'up'   # every target 1
curl -s https://music.example.com/metrics | grep -c '^# HELP'                     # 0: the metrics aren't public
docker compose stop backend      # test: a TargetDown email (and push) within about 3 minutes
docker compose start backend
```

From another computer, `nmap music.example.com` should show only ports 22, 80 and 443.

### Changing the configuration

| Changed | Then |
|---|---|
| `monitoring/prometheus/` (scrape targets, alert rules) | `docker compose kill -s HUP prometheus` reloads it. Run the rule tests first (command in `monitoring/prometheus/tests/alerts_test.yml`) |
| `secrets/alertmanager.yml` | `docker compose kill -s HUP alertmanager` |
| An alert you're working on | Silence it for a while: see [`monitoring/runbooks.md`](../monitoring/runbooks.md) |

Grafana applies its admin password only when its database is first created. To change it later, write the new one
to the file and run:
`sudo cat secrets/grafana_admin_password | docker compose exec -T grafana grafana cli admin reset-admin-password --password-from-stdin`

## Security logs

Kept 90 days, in `LOG_DIR` (default `/var/log/varsis`), one JSON object per line:

| File | What |
|---|---|
| `backend/security.log` | The backend's security events: logins and failed logins, sign-ups, password and email changes, admin actions, refused access, rate limits. A new file each day (UTC) |
| `caddy/access.log` | Every request: the visitor's address, method, path, status, time. `token` in a query string is replaced and the `Referer` header left out (old email links had their token there); cookies are redacted |
| `caddy/waf.log` | The requests the WAF (Coraza with the OWASP Core Rule Set) matched: the rules, the URI with its query string and the matched value. Not filtered like the access log, but passwords and link tokens don't get there: the WAF doesn't inspect those fields, and links carry their token after `#`, which browsers never send |

- **One request, every log:** Caddy gives each request an id (`request_id`; `unique_id` in `waf.log`; also in
  nginx's `docker compose logs frontend` and in `security.log`): `sudo grep -h <id> /var/log/varsis/*/*.log`.
- **Never logged:** passwords, cookies, email-link tokens, request bodies, query strings (in the backend's log), and
  account email addresses (ids instead). An address without an account appears as `email_ref`, an HMAC of it that
  can't be reversed without `SECURITY_LOG_KEY` (or `SECRET_KEY`, when that isn't set).
- **Who can read them:** root (and the backend its own folder: `chmod 700` above). Caddy creates its files readable
  by root only.
- **Personal data:** IP addresses, user ids and `email_ref` are personal data. The legal basis is the legitimate
  interest in network and information security (GDPR, recital 49); keep the 90 days, and mention the security
  logging and how long it is kept in the privacy notice.
- **Clocks:** finding one request in several logs needs the right time. `timedatectl` should say "System clock
  synchronized: yes" (Ubuntu's systemd-timesyncd does this by default). The logs are in UTC.
- **IPv6 visitors** must appear with their own address, not as a `172.x` Docker address: from an IPv6 connection,
  `curl -6 https://music.example.com/api/health`, then `sudo tail -n 1 /var/log/varsis/caddy/access.log`.
  `compose.https.yml` gives the `edge` network IPv6 for this; it needs Docker's `ip6tables` (on by default since
  Docker 27).

## Backups

All state is in `DATA_DIR` (`postgres`, `music`, `covers`, `caddy`) and in `docker/.env`.

```bash
docker compose exec -T db pg_dump -U varsis varsis | gzip > varsis-db-$(date +%F).sql.gz
```

Copy that file, `DATA_DIR/music`, `DATA_DIR/covers`, `.env` and `secrets/` to another machine (for example with
`rsync`), on a schedule. Prometheus' and Grafana's folders and `LOG_DIR` aren't needed to restore the app. To restore
on an empty `DATA_DIR`: `docker compose up -d db`, then
`gunzip -c varsis-db-<date>.sql.gz | docker compose exec -T db psql -U varsis varsis`, copy `music` and `covers` back,
then `docker compose up -d`.

## Moving to another server

1. Do steps 3 and 4 on the new server, but copy the old `docker/.env` over instead of writing a new one
   (`POSTGRES_PASSWORD` has to match the copied database).
2. On the old server: `docker compose down`.
3. Copy the whole `DATA_DIR` to the same path on the new server, as root so that file owners are kept:
   `sudo rsync -a /varsis/ root@NEW_SERVER:/varsis/`.
4. Point the DNS record at the new server (step 1), then start it (step 5).

## When something doesn't work

| Symptom | Cause |
|---|---|
| The browser can't find the site, but `dig +short music.example.com @1.1.1.1` prints the server's address | Your own DNS resolver looked the name up before the record existed and remembers that for up to 30 minutes. Wait, or try from a phone on mobile data |
| No certificate; `docker compose logs caddy` shows failed challenges | The DNS record doesn't point at this server (or is proxied), a typo in `DOMAIN`, or port 80/443 is closed in a firewall |
| `caddy` doesn't start: "address already in use" | Another web server holds port 80 or 443: `sudo ss -tlnp \| grep -E ':(80\|443) '`, then stop it |
| The backend keeps restarting | `docker compose logs backend`: usually a `SECRET_KEY` shorter than 32 characters, or `SMTP_USER` set without `SMTP_TLS=true`. `PermissionError: '/var/log/varsis/security.log'`: `LOG_DIR/backend` must belong to user 10001 (step 5) |
| A monitoring container keeps restarting | `docker compose logs <service>`: usually a file in `secrets/` it can't read (owner, see Monitoring step 2) or a mistake in `secrets/alertmanager.yml` |
| No sign-up mail | `docker compose logs backend`; check the SMTP values and that the sending domain is verified at the provider |
| Uploads over 100 MB fail | The DNS record is proxied by Cloudflare. Set it to DNS only |
| Changing `POSTGRES_PASSWORD` broke the app | The password is only applied when the database is first created. Change it inside too: `docker compose exec db psql -U varsis -c "ALTER USER varsis PASSWORD '...'"` |
