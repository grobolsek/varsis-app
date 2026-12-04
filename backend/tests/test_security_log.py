"""Security log and metrics: each event is written when its action happens, and no secret is ever logged."""

import io
import json
import logging
import os
import re
import secrets
import wave
from pathlib import Path

from prometheus_client.parser import text_string_to_metric_families

from app.audit import email_ref

ADMIN = os.environ["ADMIN_EMAILS"]
SECURITY_LOG = Path(os.environ["SECURITY_LOG_FILE"])


def call(client, method: str, url: str, cookie: str | None = None, **kwargs):
    """Send a request as the user whose session cookie is given (as nobody without one)."""
    client.cookies.clear()  # the test client would otherwise send the last cookie it got
    headers = {"Cookie": f"session={cookie}"} if cookie else {}
    return client.request(method, url, headers=headers, **kwargs)


def log_in(client, email: str, password: str) -> str:
    """Log in and return the session cookie."""
    r = call(client, "POST", "/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.cookies["session"]


def link_token(mails) -> str:
    """The token of the link in the last email sent."""
    return re.search(r"#token=(\S+)", mails[-1].get_content()).group(1)


def wav() -> bytes:
    """A short WAV file. Random samples, so it is never a duplicate of an earlier run's upload."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(secrets.token_bytes(1600))
    return buf.getvalue()


def metric(families: dict, name: str, **labels) -> float:
    """The value of one sample from /metrics."""
    return next(
        s.value for family in families.values() for s in family.samples if s.name == name and s.labels == labels
    )


def test_email_ref():
    """Unknown addresses become a keyed pseudonym: stable, case-insensitive, not the address or its plain hash."""
    ref = email_ref("Someone@Example.com")
    assert re.fullmatch(r"[0-9a-f]{16}", ref)
    assert ref == email_ref("someone@example.com")
    assert ref != email_ref("someone-else@example.com")


def test_events_are_logged_without_secrets(client, mails, caplog):
    """Run the account flows of the security-logging issue and check the log and /metrics afterwards."""
    caplog.set_level(logging.DEBUG)
    p1, p2, p3 = (secrets.token_urlsafe(12) for _ in range(3))
    wrong = f"wrong-{secrets.token_urlsafe(8)}"
    new_email = f"new-{secrets.token_hex(4)}@example.com"
    user_email = f"user-{secrets.token_hex(4)}@example.com"
    unknown = f"nobody-{secrets.token_hex(4)}@example.com"
    tokens, cookies = [], []

    # The admin signs up and verifies the email; a wrong password, an unknown email, then a real login.
    assert call(client, "POST", "/api/auth/register", json={"email": ADMIN, "password": p1}).status_code == 201
    tokens.append(link_token(mails))
    assert call(client, "POST", "/api/auth/verify", json={"token": tokens[-1]}).json()["approved"]
    assert call(client, "POST", "/api/auth/login", json={"email": ADMIN, "password": wrong}).status_code == 401
    assert call(client, "POST", "/api/auth/login", json={"email": unknown, "password": wrong}).status_code == 401
    admin = log_in(client, ADMIN, p1)
    cookies.append(admin)

    # Password reset by email: the old session stops working.
    assert call(client, "POST", "/api/auth/forgot-password", json={"email": ADMIN}).status_code == 200
    tokens.append(link_token(mails))
    r = call(client, "POST", "/api/auth/reset-password", json={"token": tokens[-1], "password": p2})
    assert r.status_code == 200
    assert call(client, "GET", "/api/auth/me", cookie=admin).status_code == 401  # a cookie that was ended
    assert call(client, "GET", "/api/auth/me", cookie="forged.session.cookie").status_code == 401
    assert call(client, "GET", "/api/auth/me").status_code == 401  # no cookie: not a security event
    admin = log_in(client, ADMIN, p2)
    cookies.append(admin)

    # Settings: a wrong current password, then a new email and a new password.
    r = call(client, "POST", "/api/account/password", admin, json={"current": wrong, "new": p3})
    assert r.status_code == 400
    r = call(client, "POST", "/api/account/email", admin, json={"email": new_email, "password": p2})
    assert r.status_code == 200
    tokens.append(link_token(mails))
    assert call(client, "POST", "/api/auth/confirm-email", json={"token": tokens[-1]}).status_code == 200
    r = call(client, "POST", "/api/account/password", admin, json={"current": p2, "new": p3})
    assert r.status_code == 200
    admin = r.cookies["session"]
    cookies.append(admin)

    # A second user: waits for approval, is approved, tries an admin page, the admin's track and playlist.
    assert call(client, "POST", "/api/auth/register", json={"email": user_email, "password": p1}).status_code == 201
    tokens.append(link_token(mails))
    assert call(client, "POST", "/api/auth/verify", json={"token": tokens[-1]}).status_code == 200
    assert call(client, "POST", "/api/auth/login", json={"email": user_email, "password": p1}).status_code == 403
    users = call(client, "GET", "/api/admin/users", admin).json()
    user_id = next(u["id"] for u in users if u["email"] == user_email)
    admin_id = next(u["id"] for u in users if u["email"] == new_email)
    assert call(client, "PATCH", f"/api/admin/users/{user_id}", admin, json={"is_approved": True}).status_code == 200
    user = log_in(client, user_email, p1)
    cookies.append(user)
    assert call(client, "GET", "/api/admin/users", user).status_code == 403

    files = [
        ("files", ("song.wav", wav(), "audio/wav")),
        ("files", ("broken.flac", b"not audio at all", "audio/flac")),
        ("files", ("album.cue", b"FILE song.wav WAVE", "text/plain")),
    ]
    r = call(client, "POST", "/api/upload", admin, files=files)
    assert r.status_code == 200 and len(r.json()["imported"]) == 1, r.text
    track_id = r.json()["imported"][0]["id"]
    playlist_id = call(client, "POST", "/api/playlists", admin, json={"name": "mine"}).json()["id"]
    assert call(client, "PATCH", f"/api/tracks/{track_id}", user, json={"title": "x"}).status_code == 403
    assert call(client, "GET", f"/api/playlists/{playlist_id}", user).status_code == 404

    # Admin rights, logging out, deleting the account.
    assert call(client, "PATCH", f"/api/admin/users/{user_id}", admin, json={"is_admin": True}).status_code == 200
    assert call(client, "POST", "/api/auth/logout", user).status_code == 200
    assert call(client, "POST", "/api/account/logout-everywhere", admin).status_code == 200
    admin = log_in(client, new_email, p3)
    cookies.append(admin)
    assert call(client, "DELETE", f"/api/admin/users/{user_id}", admin).status_code == 204

    # A third user, approved, deletes their own account.
    third_email = f"third-{secrets.token_hex(4)}@example.com"
    assert call(client, "POST", "/api/auth/register", json={"email": third_email, "password": p1}).status_code == 201
    tokens.append(link_token(mails))
    assert call(client, "POST", "/api/auth/verify", json={"token": tokens[-1]}).status_code == 200
    users = call(client, "GET", "/api/admin/users", admin).json()
    third_id = next(u["id"] for u in users if u["email"] == third_email)
    assert call(client, "PATCH", f"/api/admin/users/{third_id}", admin, json={"is_approved": True}).status_code == 200
    third = log_in(client, third_email, p1)
    cookies.append(third)
    assert call(client, "POST", "/api/account/delete", third, json={"password": p1}).status_code == 204

    # Password guessing against one address runs into the limit (10 per 15 minutes).
    codes = [
        call(client, "POST", "/api/auth/login", json={"email": unknown, "password": wrong}).status_code
        for _ in range(11)
    ]
    assert codes[-1] == 429

    log_text = SECURITY_LOG.read_text()
    events = [json.loads(line) for line in log_text.splitlines()]
    names = {e["event"] for e in events}
    assert names >= {
        "sys_startup",
        "user_created",
        "user_updated",
        "authn_login_fail",
        "authn_login_success",
        "authn_token_created",
        "authn_password_change",
        "session_use_after_expire",
        "authn_token_invalid",
        "authn_reauth_fail",
        "authz_fail",
        "malicious_direct_reference",
        "upload_validation",
        "privilege_permissions_changed",
        "session_logout",
        "authn_token_revoked",
        "user_deleted",
        "excess_rate_limit_exceeded",
    }, names

    # A request's events carry where it came from, and never the query string.
    fail = next(e for e in events if e["event"] == "authn_login_fail" and "email_ref" in e)
    assert fail["email_ref"] == email_ref(unknown) and "user_id" not in fail
    assert {"ts", "level", "srcip", "path", "request_id", "user_agent"} <= fail.keys()
    assert fail["path"] == "/api/auth/login" and fail["level"] == "WARN"
    assert {"user_id", "reason"} <= next(e for e in events if e["event"] == "session_use_after_expire").keys()
    upload = next(e for e in events if e["event"] == "upload_validation")
    assert upload["unreadable"] == 1  # broken.flac; the .cue file is normal in an album folder

    # A deleted account: who deleted it, from where. CRITICAL when it was an admin's (the second user was by then).
    deleted = {e["target_id"]: e for e in events if e["event"] == "user_deleted"}
    assert deleted.keys() == {user_id, third_id}
    assert deleted[user_id]["level"] == "CRITICAL" and deleted[user_id]["actor_id"] == admin_id
    assert deleted[third_id]["level"] == "WARN" and deleted[third_id]["actor_id"] == third_id
    assert all({"srcip", "request_id", "path"} <= e.keys() for e in deleted.values())

    # Never logged: passwords, link tokens, session cookies, email addresses. Nor in any other logger's output.
    for secret in [p1, p2, p3, wrong, *tokens, *cookies, ADMIN, new_email, user_email, third_email, unknown]:
        assert secret not in log_text
        assert secret not in caplog.text

    # Each app metric moved, and no label holds an email address.
    text = call(client, "GET", "/metrics").text
    assert "@" not in text
    families = {f.name: f for f in text_string_to_metric_families(text)}
    assert metric(families, "varsis_logins_total", result="success") >= 4
    assert metric(families, "varsis_logins_total", result="bad_credentials") >= 2
    assert metric(families, "varsis_logins_total", result="unapproved") >= 1
    assert metric(families, "varsis_rate_limited_total", limiter="login_email") >= 1
    assert metric(families, "varsis_signups_total") >= 2
    assert metric(families, "varsis_mail_sent_total", result="ok") >= 4
    assert metric(families, "varsis_upload_files_total", result="imported") >= 1
    assert metric(families, "varsis_upload_files_total", result="unreadable") >= 1
    assert metric(families, "varsis_upload_files_total", result="unsupported") >= 1
    assert metric(families, "varsis_upload_bytes_total") > 0
    assert metric(families, "varsis_upload_duration_seconds_count") >= 1
    assert metric(families, "varsis_db_pool_size") > 0
    assert metric(families, "varsis_users", state="pending") >= 0
    assert any(s.name == "varsis_build_info" and s.labels["version"] for f in families.values() for s in f.samples)
    assert metric(families, "http_requests_total", handler="/api/auth/login", method="POST", status="4xx") >= 1
