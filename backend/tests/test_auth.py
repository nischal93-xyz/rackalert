"""Slice 2: auth, TOTP 2FA, recovery codes, step-up, rate limits, audit trail."""

from __future__ import annotations

import pytest
from fastapi import Request
from pydantic import BaseModel
from sqlalchemy import text, update
from sqlalchemy.exc import DatabaseError

from rackalert import clock
from rackalert.api.deps import DB, Ctx, CurrentUser, enforce_step_up
from rackalert.audit import AuditImmutableError, verify_chain
from rackalert.domain import Priority, SafetyAction
from rackalert.models import AuditLog, User
from rackalert.security import recovery, totp
from rackalert.security.passwords import PasswordService, WeakPassword, check_policy
from rackalert.security.ratelimit import SlidingWindowLimiter

from .conftest import PASSWORD, enroll_2fa, freeze_at, login, next_code, signup


# --------------------------------------------------------------- primitives
class TestPrimitives:
    def test_argon2id_hash_format_and_verify(self):
        ps = PasswordService(time_cost=1, memory_kib=1024, parallelism=1)
        h = ps.hash("a-long-enough-password")
        assert h.startswith("$argon2id$")
        assert ps.verify(h, "a-long-enough-password")
        assert not ps.verify(h, "wrong-password-here")
        assert not ps.verify(None, "anything-at-all-x")
        assert not ps.verify("not-a-hash", "anything-at-all-x")

    def test_rehash_detected_on_param_change(self):
        weak = PasswordService(time_cost=1, memory_kib=1024, parallelism=1)
        strong = PasswordService(time_cost=2, memory_kib=2048, parallelism=1)
        assert strong.needs_rehash(weak.hash("a-long-enough-password"))

    @pytest.mark.parametrize(
        "pw", ["short", "aaaaaaaaaaaaaaa", "password1234", "alice-is-my-password"]
    )
    def test_password_policy(self, pw):
        with pytest.raises(WeakPassword):
            check_policy(pw, "alice@example.com")

    def test_totp_rfc6238_vector(self):
        # RFC 6238 Appendix B, SHA-1, T=59 -> 94287082 (8 digits); we use 6 digits -> 287082
        import base64
        from datetime import UTC, datetime

        secret = base64.b32encode(b"12345678901234567890").decode()
        assert totp.code_at(secret, datetime.fromtimestamp(59, UTC)) == "287082"

    def test_totp_window_and_replay(self):
        secret = totp.new_secret()
        now = freeze_at(1_800_000_000)
        code = totp.code_at(secret, now)
        res = totp.verify(secret, code, None, now)
        assert res.ok
        # same code again -> replay
        again = totp.verify(secret, code, res.step, now)
        assert not again.ok and again.replay
        # previous step's code is also rejected once a newer step was used
        from datetime import timedelta

        prev = totp.code_at(secret, now - timedelta(seconds=30))
        assert not totp.verify(secret, prev, res.step, now).ok
        # next step accepted (drift window)
        nxt = totp.code_at(secret, now + timedelta(seconds=30))
        assert totp.verify(secret, nxt, res.step, now).ok
        # two steps ahead rejected
        far = totp.code_at(secret, now + timedelta(seconds=90))
        assert not totp.verify(secret, far, None, now).ok

    @pytest.mark.parametrize("bad", ["", "12345", "1234567", "abcdef", None])
    def test_totp_malformed(self, bad):
        assert not totp.verify(totp.new_secret(), bad, None, clock.utcnow()).ok

    def test_recovery_codes_unique_and_hashed(self):
        codes = recovery.generate()
        assert len(codes) == 10 == len(set(codes))
        assert all(len(c) == 11 and c[5] == "-" for c in codes)
        assert recovery.digest(codes[0].upper()) == recovery.digest(codes[0])
        assert recovery.looks_like_recovery_code(codes[0])
        assert not recovery.looks_like_recovery_code("123456")

    def test_rate_limiter(self):
        t = [0.0]
        rl = SlidingWindowLimiter(2, 10, clock=lambda: t[0])
        assert rl.hit("k") and rl.hit("k")
        assert not rl.hit("k")
        assert rl.retry_after("k") >= 1
        t[0] = 10.1
        assert rl.hit("k")
        rl.reset("k")
        assert rl.hit("k") and rl.hit("k")


# ---------------------------------------------------------- signup / login
class TestSignupLogin:
    def test_first_user_is_admin_then_engineer(self, client):
        assert signup(client)["role"] == "admin"
        assert signup(client, email="bob@example.com", name="Bob")["role"] == "engineer"

    def test_duplicate_email_case_insensitive(self, client):
        signup(client)
        r = client.post(
            "/api/auth/signup",
            json={"email": "ALICE@example.com", "password": PASSWORD, "display_name": "A"},
        )
        assert r.status_code == 409

    def test_weak_password_rejected(self, client):
        r = client.post(
            "/api/auth/signup",
            json={"email": "x@example.com", "password": "short", "display_name": "X"},
        )
        assert r.status_code == 422
        assert r.json()["detail"]["code"] == "weak_password"

    def test_signup_can_be_disabled(self, settings):
        from fastapi.testclient import TestClient

        from rackalert.app import create_app

        settings.allow_signup = False
        with TestClient(create_app(settings), base_url="https://testserver") as c:
            r = c.post(
                "/api/auth/signup",
                json={"email": "x@example.com", "password": PASSWORD, "display_name": "X"},
            )
            assert r.status_code == 403

    def test_signup_invite_code(self, settings):
        from fastapi.testclient import TestClient
        from pydantic import SecretStr

        from rackalert.app import create_app

        settings.signup_code = SecretStr("friends-2026")
        body = {"email": "x@example.com", "password": PASSWORD, "display_name": "X"}
        with TestClient(create_app(settings), base_url="https://testserver") as c:
            opts = c.get("/api/auth/options").json()
            assert opts == {"signup": True, "invite_code_required": True}
            r = c.post("/api/auth/signup", json=body)
            assert r.status_code == 403 and r.json()["detail"]["code"] == "invalid_invite_code"
            r = c.post("/api/auth/signup", json={**body, "invite_code": "wrong"})
            assert r.status_code == 403
            r = c.post("/api/auth/signup", json={**body, "invite_code": " friends-2026 "})
            assert r.status_code == 201

    def test_options_without_invite_code(self, client):
        opts = client.get("/api/auth/options").json()
        assert opts == {"signup": True, "invite_code_required": False}

    def test_client_ip_behind_trusted_proxy(self, settings):
        from fastapi.testclient import TestClient

        from rackalert.app import create_app

        settings.trusted_proxy_hops = 1
        body = {"email": "x@example.com", "password": PASSWORD, "display_name": "X"}
        with TestClient(create_app(settings), base_url="https://testserver") as c:
            # The proxy appended the real client; the left entry is client-supplied.
            r = c.post(
                "/api/auth/signup", json=body, headers={"X-Forwarded-For": "6.6.6.6, 198.51.100.9"}
            )
            assert r.status_code == 201
            ctx = c.app.state.ctx
            with ctx.db.SessionLocal() as db:
                from sqlalchemy import select

                from rackalert.models import AuditLog

                ip = db.execute(
                    select(AuditLog.ip).where(AuditLog.action == "auth.signup")
                ).scalar_one()
            assert ip == "198.51.100.9"

    def test_login_sets_hardened_cookies(self, client):
        signup(client)
        r = login(client)
        assert r.status_code == 200
        cookies = r.headers.get_list("set-cookie")
        sess = next(c for c in cookies if c.startswith("ra_session="))
        assert "HttpOnly" in sess and "Secure" in sess and "SameSite=lax" in sess
        csrf_c = next(c for c in cookies if c.startswith("ra_csrf="))
        assert "HttpOnly" not in csrf_c and "SameSite=strict" in csrf_c
        assert client.get("/api/auth/me").json()["email"] == "alice@example.com"

    def test_session_token_not_stored_in_plaintext(self, client, app):
        signup(client)
        login(client)
        token = client.cookies.get("ra_session")
        with app.state.ctx.db.SessionLocal() as db:
            rows = db.execute(text("SELECT token_hash FROM user_sessions")).all()
        assert rows and all(token not in r[0] for r in rows)

    def test_bad_password_and_unknown_user_same_error(self, client):
        signup(client)
        r1 = login(client, password="wrong-password-123")
        r2 = login(client, email="nobody@example.com")
        assert r1.status_code == r2.status_code == 401
        assert r1.json() == r2.json()

    def test_me_requires_auth(self, client):
        assert client.get("/api/auth/me").status_code == 401

    def test_logout_revokes_session(self, client):
        signup(client)
        login(client)
        token = client.cookies.get("ra_session")
        assert client.post("/api/auth/logout").status_code == 204
        client.cookies.set("ra_session", token)
        assert client.get("/api/auth/me").status_code == 401

    def test_login_rate_limited(self, client):
        signup(client)
        codes = [login(client, password="wrong-password-123").status_code for _ in range(6)]
        assert codes[:5] == [401] * 5
        assert codes[5] == 429
        # even the right password is refused while limited
        assert login(client).status_code == 429

    def test_idle_timeout(self, client):
        signup(client)
        login(client)
        clock.advance(9 * 3600)
        assert client.get("/api/auth/me").status_code == 401


# ------------------------------------------------------------------- CSRF
class TestCsrf:
    def test_mutation_without_csrf_header_rejected(self, client):
        signup(client)
        login(client)
        del client.headers["X-CSRF-Token"]
        r = client.post("/api/auth/2fa/setup")
        assert r.status_code == 403
        assert r.json()["detail"]["code"] == "csrf_failed"

    def test_mutation_with_wrong_csrf_rejected(self, client):
        signup(client)
        login(client)
        client.headers["X-CSRF-Token"] = "forged"
        assert client.post("/api/auth/2fa/setup").status_code == 403


# ------------------------------------------------------------------- 2FA
class TestTwoFactor:
    def test_setup_returns_qr_and_uri(self, client):
        signup(client)
        login(client)
        r = client.post("/api/auth/2fa/setup").json()
        assert r["otpauth_uri"].startswith("otpauth://totp/RackAlert:alice%40example.com")
        assert r["qr_svg"].startswith("data:image/svg+xml")
        assert len(r["secret"]) == 32

    def test_secret_encrypted_at_rest(self, client, app):
        signup(client)
        login(client)
        secret, _ = enroll_2fa(client)
        with app.state.ctx.db.SessionLocal() as db:
            enc = db.execute(text("SELECT totp_secret_enc FROM users")).scalar_one()
        assert secret not in enc

    def test_enable_with_wrong_code(self, client):
        signup(client)
        login(client)
        client.post("/api/auth/2fa/setup")
        r = client.post("/api/auth/2fa/enable", json={"code": "000000"})
        assert r.status_code == 400

    def test_enable_issues_ten_recovery_codes(self, client):
        signup(client)
        login(client)
        _, codes = enroll_2fa(client)
        assert len(codes) == 10
        me = client.get("/api/auth/me").json()
        assert me["totp_enabled"] and me["recovery_codes_left"] == 10

    def test_enable_revokes_other_sessions(self, client, app):
        from fastapi.testclient import TestClient

        signup(client)
        with TestClient(app, base_url="https://testserver") as other:
            login(other)
            login(client)
            enroll_2fa(client)
            assert other.get("/api/auth/me").status_code == 401
        assert client.get("/api/auth/me").status_code == 200

    def test_login_requires_totp_after_enrollment(self, client):
        freeze_at(1_800_000_000)
        signup(client)
        login(client)
        secret, _ = enroll_2fa(client)
        client.post("/api/auth/logout")
        r = login(client)
        assert r.status_code == 401
        assert r.json()["detail"]["code"] == "mfa_required"
        r = login(client, code=next_code(secret))
        assert r.status_code == 200

    def test_login_totp_replay_rejected(self, client):
        freeze_at(1_800_000_000)
        signup(client)
        login(client)
        secret, _ = enroll_2fa(client)
        code = next_code(secret)
        client.post("/api/auth/logout")
        assert login(client, code=code).status_code == 200
        client.post("/api/auth/logout")
        r = login(client, code=code)
        assert r.status_code == 401
        assert r.json()["detail"]["code"] == "code_replayed"

    def test_enrollment_code_cannot_be_replayed_for_login(self, client):
        freeze_at(1_800_000_000)
        signup(client)
        login(client)
        r = client.post("/api/auth/2fa/setup")
        secret = r.json()["secret"]
        code = totp.code_at(secret, clock.utcnow())
        client.post("/api/auth/2fa/enable", json={"code": code})
        client.post("/api/auth/logout")
        assert login(client, code=code).json()["detail"]["code"] == "code_replayed"

    def test_recovery_code_single_use(self, client):
        freeze_at(1_800_000_000)
        signup(client)
        login(client)
        _, codes = enroll_2fa(client)
        client.post("/api/auth/logout")
        assert login(client, code=codes[0].upper()).status_code == 200
        assert client.get("/api/auth/me").json()["recovery_codes_left"] == 9
        client.post("/api/auth/logout")
        assert login(client, code=codes[0]).json()["detail"]["code"] == "code_replayed"

    def test_totp_lockout_after_repeated_failures(self, client):
        freeze_at(1_800_000_000)
        signup(client)
        login(client)
        secret, _ = enroll_2fa(client)
        client.post("/api/auth/logout")
        client.app.state.ctx.login_limiter.limit = 100
        for _ in range(5):
            assert login(client, code="000000").json()["detail"]["code"] == "invalid_code"
        r = login(client, code=next_code(secret))
        assert r.json()["detail"]["code"] == "2fa_locked"
        clock.advance(301)
        assert login(client, code=totp.code_at(secret, clock.utcnow())).status_code == 200

    def test_disable_requires_step_up(self, client):
        freeze_at(1_800_000_000)
        signup(client)
        login(client)
        secret, _ = enroll_2fa(client)
        r = client.post("/api/auth/2fa/disable", json={})
        assert r.status_code == 428
        r = client.post("/api/auth/2fa/disable", json={"code": next_code(secret)})
        assert r.status_code == 200
        assert not r.json()["totp_enabled"]

    def test_regenerate_recovery_codes(self, client):
        freeze_at(1_800_000_000)
        signup(client)
        login(client)
        secret, old = enroll_2fa(client)
        r = client.post("/api/auth/2fa/recovery-codes", json={"code": next_code(secret)})
        new = r.json()["recovery_codes"]
        assert len(new) == 10 and not set(new) & set(old)

    def test_sessions_list_and_revoke(self, client, app):
        from fastapi.testclient import TestClient

        signup(client)
        with TestClient(app, base_url="https://testserver") as other:
            login(other)
            login(client)
            sess = client.get("/api/auth/sessions").json()
            assert len(sess) == 2
            target = next(s for s in sess if not s["current"])
            assert client.delete(f"/api/auth/sessions/{target['id']}").status_code == 204
            assert other.get("/api/auth/me").status_code == 401
            assert client.delete("/api/auth/sessions/nope").status_code == 404


# ------------------------------------------------------------------ step-up
class CriticalIn(BaseModel):
    code: str | None = None
    priority: int = 1


@pytest.fixture
def critical_app(app):
    @app.post("/api/_test/ack")
    def _ack(body: CriticalIn, request: Request, user: CurrentUser, ctx: Ctx, db: DB):
        stepped = enforce_step_up(
            ctx,
            db,
            user,
            request,
            body.code,
            action=SafetyAction.ACKNOWLEDGE,
            target="alarm:TEST",
            priority=Priority(body.priority),
        )
        return {"step_up": stepped}

    return app


class TestStepUp:
    def test_requires_enrollment(self, client, critical_app):
        signup(client)
        login(client)
        r = client.post("/api/_test/ack", json={})
        assert r.status_code == 403
        assert r.json()["detail"]["code"] == "2fa_enrollment_required"

    def test_p2_does_not_need_step_up(self, client, critical_app):
        signup(client)
        login(client)
        r = client.post("/api/_test/ack", json={"priority": 2})
        assert r.status_code == 200 and r.json() == {"step_up": False}

    def test_p1_needs_fresh_code_and_rejects_replay(self, client, critical_app):
        freeze_at(1_800_000_000)
        signup(client)
        login(client)
        secret, _ = enroll_2fa(client)
        r = client.post("/api/_test/ack", json={})
        assert r.status_code == 428
        assert r.json()["detail"]["code"] == "step_up_required"
        code = next_code(secret)
        r = client.post("/api/_test/ack", json={"code": code})
        assert r.status_code == 200 and r.json() == {"step_up": True}
        r = client.post("/api/_test/ack", json={"code": code})
        assert r.status_code == 403
        assert r.json()["detail"]["code"] == "code_replayed"

    def test_step_up_wrong_code_audited(self, client, critical_app):
        freeze_at(1_800_000_000)
        signup(client)
        login(client)
        enroll_2fa(client)
        assert client.post("/api/_test/ack", json={"code": "123456"}).status_code == 403
        log = client.get("/api/audit", params={"action": "auth.step_up"}).json()
        assert log[0]["outcome"] == "failure"
        assert log[0]["details"]["reason"] in ("invalid_code", "code_replayed")

    def test_recovery_code_works_for_step_up(self, client, critical_app):
        freeze_at(1_800_000_000)
        signup(client)
        login(client)
        _, codes = enroll_2fa(client)
        r = client.post("/api/_test/ack", json={"code": codes[3]})
        assert r.status_code == 200
        log = client.get("/api/audit", params={"action": "auth.step_up"}).json()
        assert log[0]["details"]["method"] == "recovery_code"


# -------------------------------------------------------------------- audit
class TestAudit:
    def test_events_recorded_and_chain_valid(self, client):
        signup(client)
        login(client)
        login(client, password="wrong-password-123")
        login(client)
        actions = [e["action"] for e in client.get("/api/audit").json()]
        assert actions.count("auth.login") == 3
        assert "auth.signup" in actions
        v = client.get("/api/audit/verify").json()
        assert v["ok"] and v["entries"] >= 4

    def test_viewer_cannot_read_audit(self, client, app):
        signup(client)
        signup(client, email="bob@example.com", name="Bob")
        with app.state.ctx.db.SessionLocal() as db:
            db.execute(update(User).where(User.email == "bob@example.com").values(role="viewer"))
            db.commit()
        login(client, email="bob@example.com")
        assert client.get("/api/audit").status_code == 403

    def test_orm_update_and_delete_blocked(self, client, app):
        signup(client)
        with app.state.ctx.db.SessionLocal() as db:
            row = db.query(AuditLog).first()
            row.actor = "mallory@example.com"
            with pytest.raises(AuditImmutableError):
                db.commit()
            db.rollback()
            row = db.query(AuditLog).first()
            db.delete(row)
            with pytest.raises(AuditImmutableError):
                db.commit()

    def test_database_triggers_block_raw_sql(self, client, app):
        signup(client)
        with app.state.ctx.db.engine.connect() as conn:
            with pytest.raises(DatabaseError):
                conn.execute(text("UPDATE audit_log SET actor='mallory'"))
            conn.rollback()
            with pytest.raises(DatabaseError):
                conn.execute(text("DELETE FROM audit_log"))

    def test_tampering_detected_by_chain(self, client, app):
        signup(client)
        login(client)
        eng = app.state.ctx.db.engine
        with eng.begin() as conn:
            if eng.dialect.name == "postgresql":
                conn.execute(text("DROP TRIGGER audit_log_no_mutation ON audit_log"))
            else:
                conn.execute(text("DROP TRIGGER audit_log_no_update"))
            conn.execute(text("UPDATE audit_log SET actor='mallory' WHERE id=1"))
        with app.state.ctx.db.SessionLocal() as db:
            rep = verify_chain(db)
        assert not rep.ok and rep.first_bad_id == 1
