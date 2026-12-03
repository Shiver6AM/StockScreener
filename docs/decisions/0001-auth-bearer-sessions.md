# 0001: Bearer-token sessions stored in Postgres

**Status:** accepted (Phase 0)

## Context
Small multi-user app (owner plus up to two family members). There's no public sign-up, and the app is reached only over Tailscale. The Streamlit MVP calls the API from its server process. A later Next.js PWA will call it from the browser.

## Decision
- Accounts are created by an admin with the CLI (`stockscreener create-user`). Passwords are hashed with argon2.
- Login returns an opaque random token (`secrets.token_urlsafe(32)`). Only its SHA-256 hash is stored (`user_sessions`), with expiry (default 14 days) and revocation.
- Clients send `Authorization: Bearer <token>`.

## Consequences
- Simple, works the same for Streamlit and a future PWA, and sessions can be revoked server-side. One indexed DB lookup per request is negligible at this scale.
- No JWT key management. If a cookie-based browser flow is wanted later (Next.js), the same session table can back an HttpOnly cookie.

## Addendum (2026-12-03): sign-in can be parked
At the owner's request, `AUTH_DISABLED=true` (in `.env`) lets requests without a valid token act
as the first admin account, and the Streamlit UI skips its login page when `/auth/me` answers
without a token. Tokens still work and still identify their user. Default is `false`. It is
only acceptable while the app is reachable just by the owner (ports bound to the Tailscale IP);
set it back to `false` and redeploy before sharing the app.
