# Runbooks

What to do when an alert arrives. Each alert's email links to its section here (`runbook_url` in
[`prometheus/rules/alerts.yml`](prometheus/rules/alerts.yml)). Commands run on the server, in the `docker` folder of
the repo.

First, for any alert:

```bash
docker compose ps                     # what is running, restarting or unhealthy
docker compose logs --since 30m backend caddy frontend
df -h; free -h
```

To silence an alert while you work on it (it comes back when the silence ends or the problem is gone):

```bash
docker compose exec alertmanager amtool --alertmanager.url=http://localhost:9093 \
  silence add alertname=DiskFillsIn24h --duration=2h --comment="moving music to the new disk"
docker compose exec alertmanager amtool --alertmanager.url=http://localhost:9093 silence query
```

## TargetDown

Prometheus can't fetch the metrics of one component (`job` says which) for 2 minutes. That job's other alerts are held
back meanwhile: they would only repeat this.

- `docker compose ps <service>`: stopped, restarting, or "unhealthy"? `docker compose logs --tail 100 <service>`.
- **backend:** usually the database (see PostgresDown) or a setting it refuses to start with (`SECRET_KEY`, SMTP);
  `security.log` not writable (`LOG_DIR/backend` must belong to UID 10001).
- **caddy:** also fires when monitoring runs without `compose.https.yml`. Otherwise the site is down: check certificates
  in `docker compose logs caddy`.
- **postgres-exporter:** its role or password (`secrets/postgres_exporter_password`, readable by UID 65534).
- Fix the cause, then `docker compose up -d <service>`.

## BackendHighErrorRate

More than 5 % of the backend's answers are server errors (5xx), for 10 minutes, with real traffic.

- `docker compose logs --since 15m backend | grep -i -B2 -A20 traceback`: the exception names the cause.
- Database trouble (PostgresDown, PostgresConnectionsHigh) or a full disk (DiskAlmostFull) are the usual ones.
- After an update: go back to the previous version (`git checkout <previous commit> && docker compose up -d --build`).

## BackendSlow

The slowest 5 % of the backend's answers take longer than a second, for 10 minutes. Uploads aren't counted.

- Which endpoint: in Grafana, or `docker compose exec prometheus promtool query instant http://localhost:9090
  'topk(5, histogram_quantile(0.95, sum by (handler, le) (rate(http_request_duration_seconds_bucket[10m]))))'`.
- Searches: the trigram indexes must exist (`\di` in `docker compose exec db psql -U varsis`).
- CPU or memory of the host (HostMemoryLow), or another container using it (`docker stats`).

## CaddyHighErrorRate

More than 5 % of what visitors get are server errors. Unlike BackendHighErrorRate, this includes nginx and Caddy
themselves: a 502 means Caddy can't reach nginx, or nginx can't reach the backend.

- `docker compose ps frontend backend`, then their logs.
- `tail -n 50 /var/log/varsis/caddy/access.log | jq '{status, uri: .request.uri}'`.

## DiskFillsIn24h

At the rate of the last 6 hours, a disk (`mountpoint`) is full within a day, and less than 30 % of it is free.

- What grows: `sudo du -xh --max-depth=2 /varsis | sort -h | tail` (your `DATA_DIR`), `docker system df`.
- Music: someone is uploading a lot (Admin page shows storage per user). Lower their limit, or add disk space.
- Docker: `docker image prune` (old images after updates). Logs rotate by themselves.

## DiskAlmostFull

Less than 10 % of a disk is free. When it is full, PostgreSQL stops writing and uploads fail.

- Same checks as DiskFillsIn24h, now. Free space first (`docker image prune -a` removes unused images), then add
  disk space or move `DATA_DIR` (docker/README.md, "Moving to another server" works for a new disk too).

## HostMemoryLow

Less than 10 % of the server's memory is available, for 15 minutes. The kernel kills processes when it runs out.

- `docker stats --no-stream`: which container. Prometheus, Grafana and cAdvisor have memory limits in
  `compose.monitoring.yml`; the backend grows with big imports.
- `sudo dmesg | grep -i oom`: what was killed already.

## PostgresDown

The exporter can't connect to PostgreSQL for a minute. The app can't work without it.

- `docker compose ps db`, `docker compose logs --tail 100 db`: a full disk, or a crash.
- If only the exporter fails (the app works): its role or password, see TargetDown.

## PostgresConnectionsHigh

More than 80 % of PostgreSQL's connections are in use, for 10 minutes. The app keeps a pool of 5 to 15.

- `docker compose exec db psql -U varsis -c "select usename, state, count(*) from pg_stat_activity group by 1, 2"`.
- Many `idle in transaction`: a stuck request; restarting the backend frees them.

## MailSendingFails

The app couldn't send an email in the last 30 minutes. Sign-up and password-reset links don't arrive.

- `docker compose logs --since 1h backend | grep -A5 "could not send"`.
- The SMTP values in `.env`, the API key at the provider (revoked? rate limit?), the sending domain still verified.

## UsersWaitingForApproval

Someone verified their email a day ago and waits for an admin. Sent in the morning only.

- Approve or reject them under account menu → Admin.

## PrometheusRuleFailures

Prometheus fails to evaluate some rules, so their alerts can't fire.

- `docker compose logs prometheus | grep -i "rule"`. Usually a rule changed without running the tests
  (`promtool test rules`, see `monitoring/prometheus/tests/`).

## PrometheusTSDBCompactionsFailing

Prometheus can't compact its stored data: the disk is full or the data is damaged.

- `docker compose logs prometheus`. If the data is damaged: stop Prometheus, delete `DATA_DIR/prometheus/*`
  (the metrics history is lost, nothing else), start it again.

## PrometheusNotificationsFailing

Prometheus can't hand alerts to Alertmanager. You see this in Grafana, not by email: Alertmanager is what sends.

- `docker compose ps alertmanager`, `docker compose logs alertmanager`: usually a mistake in
  `secrets/alertmanager.yml` (check it with amtool, see the file's first lines).

## AlertmanagerNotificationsFailing

Alertmanager can't send by one channel (`integration`). It comes by the other one: push when email fails, email when
push fails. It fires once sending has kept failing for 15 minutes (`alertmanager_notification_requests_failed_total`);
a failure that a retry got through doesn't fire it.

- `docker compose logs alertmanager | grep -i notify`.
- email: the Resend API key in `secrets/alertmanager_smtp_password` (alerts have their own key), `smtp_from` on a
  verified domain. webhook: the URL in `secrets/alertmanager_push_url` or `alertmanager_heartbeat_url`.

## Watchdog

Always firing, on purpose. Alertmanager sends it to the heartbeat service every 5 minutes. When the heartbeat service
warns you that it stopped, something between the server and your inbox is broken:

- The server is down or unreachable (the uptime check from outside says so too).
- Prometheus or Alertmanager is down: `docker compose ps prometheus alertmanager`.
