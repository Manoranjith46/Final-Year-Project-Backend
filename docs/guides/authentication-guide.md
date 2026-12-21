# EV-MASRE Core Backend — Authentication & Session Guide (Phase 4)

---

## 1. Password Hashing & Registration

- **Algorithm:** Argon2id (`argon2-cffi`, `time_cost=2`, `memory_cost=65536`, `parallelism=2`), executed off the async event loop via `asyncio.to_thread()`.
- **Policy:** `12–128` characters (configurable), requires uppercase + lowercase + digit, **never** silently truncated.
- **Rehashing:** `needs_rehash()` upgrades outdated hashes transparently on successful login.
- **Endpoint:** `POST /api/v1/auth/register` (`201 Created`). Public registration creates a standard non-privileged user only (cannot assign roles or workspaces).

---

## 2. Login, Access Tokens & Session Validation

- **Access Token (`JWT`):** `15 minutes` default lifetime, explicit algorithm allowlist (`JWT_ALLOWED_ALGORITHMS`; `none` strictly forbidden), validates `iss`, `aud`, `exp`, `iat`, `sub`, `sid`, `typ="access"`, `jti`.
- **Minimal Claims:** Contains no passwords, credentials, or mutable roles/permissions.
- **Immediate Revocation Check:** `get_current_user()` verifies `user_sessions.revoked_at IS NULL` and `users.is_active = TRUE` against PostgreSQL on every protected request. Therefore, logout, replay revocation, and password reset invalidate previously issued access tokens **immediately** (not only at expiry).

---

## 3. Refresh Token Rotation, Replay Detection & Cookies

- **Storage:** High-entropy CSPRNG token (`32 bytes` URL-safe); **only SHA-256 `refresh_token_digest`** is stored in `user_sessions`.
- **Transport:** `HttpOnly` cookie (`ev_masre_refresh`), `Path=/api/v1/auth`, `SameSite=lax`, `Secure=true` in production.
- **Rotation:** `POST /api/v1/auth/refresh` locks the session row (`SELECT ... FOR UPDATE`), revokes the consumed token, and issues a new token in the same `family_id`.
- **Replay Detection:** Presenting an already-revoked/consumed refresh token immediately revokes the **entire `family_id`** and persists `auth.refresh.replay_detected` in `audit_events`.
- **Browser Concurrency:** Frontend clients should serialize concurrent refresh calls (single-flight lock) to prevent accidental replay revocation.

---

## 4. Logout & Password Recovery

- **`POST /api/v1/auth/logout` (`204 No Content`):** Revokes the active session family idempotently, clears the refresh cookie, and writes `auth.logout`.
- **`POST /api/v1/auth/password-reset/request` (`200 OK`):** Always returns a generic message (no account enumeration). Stores SHA-256 `token_digest` in `password_reset_tokens` (single-use, `30 min` TTL).
- **`POST /api/v1/auth/password-reset/confirm` (`200 OK`):** Locks token row (`FOR UPDATE`), verifies unused & unexpired, updates Argon2id hash, consumes token, and revokes **all** active sessions for the user.
- **Live Delivery Status:** Default notifier is `DisabledPasswordResetNotifier` (no real email sent, no tokens logged). Automated tests use `RecordingPasswordResetNotifier`.

---

## 5. Key Rotation Note

Production must inject `JWT_SIGNING_KEY` (`>= 32` chars) via secrets manager (never hardcoded or in `.env`). Planned rotation uses an explicit `JWT_ALLOWED_ALGORITHMS` allowlist and external secret rotation; multi-`kid` JWKS infrastructure is not introduced in Phase 4.

