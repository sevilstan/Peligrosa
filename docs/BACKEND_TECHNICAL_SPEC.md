# Peligrosa Backend Technical Specification

**Status:** Proposed — review required before implementation  
**Companion document:** `docs/PLATFORM_ARCHITECTURE_PLAN.md`  
**Repository:** `sevilstan/Peligrosa`  
**Scope:** Complete backend plan for website, Telegram, identity, wallet, CMS, administration, observability, and future web chat.

> This is a design specification, not an implementation. Existing production code, migrations, data, and deployment must be inspected before any change. Names and endpoint examples below are proposals until reconciled with the actual repository.

---

## 0. Non-negotiable product rules

1. One Peligrosa person/account is identified internally by one `users.id` UUID.
2. Telegram and website use the same user record and the same central credit wallet.
3. There is no separate web wallet and no Telegram-only wallet.
4. Spending credits on either surface changes the same balance atomically.
5. Telegram Stars checkout stays inside Telegram. **The website must not show Telegram Stars as a payment method.**
6. Telegram Stars purchases completed in the bot credit the central wallet and are visible in the website balance/history after account linking.
7. Future website card/payment-provider purchases, if enabled, credit that same wallet only after verified server-side payment confirmation.
8. Google, Telegram, and email/password are supported sign-in methods. They are identity proofs, not separate Peligrosa accounts when explicitly linked.
9. Never auto-merge accounts merely because email addresses match.
10. Public blog content is database-backed; drafts and scheduled unpublished posts are private.
11. The current Telegram bot, operational admin service, PostgreSQL data, and production behavior must remain working throughout rollout.
12. No secrets, raw passwords, provider tokens, session cookies, raw link codes, or private message bodies in ordinary application logs.
13. Any feature that touches personal data, memory, or model-training datasets requires a documented privacy/consent policy.

## 1. Current-state facts to verify before coding

The inspection report on `origin/main` found:
- `users` has UUID `id`, nullable unique `telegram_id`, nullable unique `email`, nullable `password_hash`, `credits`, profile/status fields and timestamps.
- Email/password columns exist but the report found no implemented web registration/login flow. Do not treat the columns as a working auth system.
- Telegram middleware creates/loads users by Telegram ID.
- `conversations`, `messages`, `conversation_participants`, memory, character, payment and image tables already exist.
- `credit_transactions` and `star_payments` exist; inspect their actual columns, constraints and current service behavior before extending them.
- Current Telegram bot startup runs Alembic migrations before starting the bot.
- Existing operational admin is a separate FastAPI app with a single shared admin password, signed cookie, login limiter, health and daily report UI; it is not a role-based CMS API.
- Website is Next.js 15 App Router / React 19 / TypeScript and currently uses static blog data.
- A shared FastAPI API is planned but not yet confirmed as a running service.

Before implementation, re-check current `main`, pending PRs (including #59/#60), and deployment state. A report from an earlier branch is not proof that code has since merged.

## 2. Backend architecture and service boundaries

### 2.1 Planned runtime services

| Service | Responsibility | State |
|---|---|---|
| `peligrosa-web` | Next.js website, public blog, account UI, CMS UI, BFF | Existing |
| `peligrosa-api` | Shared FastAPI application for web/API features | Planned |
| `peligrosa-bot` | Telegram bot, Telegram updates, Stars invoices | Existing |
| `peligrosa-db` | Existing PostgreSQL | Existing |
| `peligrosa-admin` | Current internal operational reports/admin | Existing; preserve |
| `peligrosa-caddy` | HTTPS and reverse proxy | Existing |

The API and bot can share domain/service modules and the same database. They must not duplicate business rules for identity, wallet, conversation authorization, or memory isolation.

### 2.2 FastAPI module layout proposal

Adapt to existing project conventions; do not reorganize the whole repository just to match this example.

```text
app/
  api/
    main.py
    dependencies/
      auth.py
      roles.py
      rate_limits.py
    routers/
      health.py
      auth.py
      users.py
      identities.py
      wallet.py
      blog_public.py
      blog_admin.py
      media.py
      conversations.py       # later phase
  services/
    auth_service.py
    identity_link_service.py
    wallet_service.py
    blog_service.py
    media_service.py
    audit_service.py
    email_service.py
  models/
  schemas/
  database/
  security/
  observability/
```

Suggested boundaries:
- Routers validate HTTP input/output and call services.
- Services implement domain rules and transactions.
- Models define persistence.
- Schemas define request/response contracts.
- Dependencies enforce authentication, role checks, rate limits and ownership.
- Telegram handlers call the same domain services; they should not call their own parallel wallet implementation.
- The Next.js application must never connect directly to PostgreSQL.

### 2.3 API conventions

- Prefix: `/api/v1`.
- JSON request/response schemas with explicit validation.
- UTC timestamps in ISO 8601.
- UUIDs represented as strings.
- Stable machine-readable error codes, e.g. `AUTH_INVALID_CREDENTIALS`, `WALLET_INSUFFICIENT_CREDITS`.
- Pagination uses documented cursor or page/limit semantics with hard maximums.
- Never return internal stack traces or database errors.
- Add request/correlation ID to every response and structured log.
- OpenAPI may be disabled or access-protected in production; keep schema generation available in development/CI.

---

## 3. Authentication and account management

### 3.1 Supported sign-in methods

The website should offer:
- **Continue with Google**
- **Continue with Telegram**
- **Continue with email**
- Registration and password reset paths for email users.

All successful authentication methods resolve to a Peligrosa internal user and create the same application session format.

### 3.2 Provider identity table

Prefer a separate identity table so one user can connect multiple sign-in methods. Proposed logical schema:

`user_identities`
- `id` UUID primary key.
- `user_id` UUID foreign key to `users.id`.
- `provider` enum/string: `google`, `telegram`, optionally future providers.
- `provider_subject` string: immutable provider subject/user ID.
- `provider_email` nullable, informational only.
- `provider_email_verified` nullable boolean.
- `created_at`, `last_used_at`, optional `revoked_at`.
- Unique constraint on (`provider`, `provider_subject`).
- Index on `user_id`.

Do not use provider email as the unique identity key. The provider's stable subject is the identity key. Existing `users.telegram_id` can remain during a compatibility phase; decide whether it remains canonical or is gradually represented by `user_identities`. Do not maintain two conflicting sources of truth.

### 3.3 Google sign-in

Use Google's current supported OpenID Connect / Identity Services flow.

Required server-side validation:
- Validate signature against Google's published keys using a maintained library.
- Validate `iss`, `aud` (the configured client ID), `exp`, and `nonce` where applicable.
- Validate the OAuth/OIDC `state` and use PKCE where the selected flow supports/requires it.
- Use Google's stable `sub` as `provider_subject`.
- Treat email as profile/contact data; only treat it as verified if the verified claim is present and validated.
- Never trust an email, name, picture, or user ID posted by browser JavaScript without verifying the provider credential.
- Do not put Google client secrets in frontend code. Public client IDs are not secrets; client secrets remain server-side.

Proposed endpoints (final callback strategy to be chosen):
- `GET /api/v1/auth/google/start` or a Next.js BFF start route.
- `GET /api/v1/auth/google/callback` (server-side callback).
- Optional token-verification endpoint only if the chosen Google SDK flow requires it; do not accept arbitrary unsigned profile JSON.

### 3.4 Telegram sign-in

Prefer Telegram's currently supported Login/OIDC integration for website sign-in, after verifying current official requirements and BotFather configuration at implementation time.

Required validation:
- Verify ID token signature and issuer using the official provider metadata/JWKS.
- Validate audience/client ID, expiry, nonce and state.
- Use PKCE/state protections appropriate to the flow.
- Use stable Telegram subject/user ID as `provider_subject`.
- Do not trust a client-submitted Telegram ID or username.
- Keep bot account-link deep-link challenges separate from OIDC login challenges.

Do not assume Telegram Login OIDC is identical to the older Telegram Login Widget. If the legacy widget is selected for compatibility, implement its documented HMAC verification and freshness checks, and record why it was chosen.

### 3.5 Email/password authentication

Registration:
- Normalize email consistently (trim, canonical case handling; do not apply provider-specific Gmail dot/plus transformations).
- Enforce unique email at the database level.
- Validate password length and reject known compromised/common passwords where feasible.
- Hash with Argon2id using maintained libraries and current recommended parameters.
- Never store or log plaintext passwords.
- Send email verification with a high-entropy, single-use, expiring token; store only a hash.
- Do not expose whether an email exists in login/reset responses where account enumeration is a risk.
- Define whether unverified accounts may browse, chat, or purchase.

Login:
- Verify password hash using constant-time library behavior.
- Apply per-IP and per-account rate limits, progressive delay/temporary lock policy, and monitoring.
- Use generic invalid-credentials errors.
- Record security audit event without recording the password or raw request body.

Password reset:
- Return a generic response regardless of whether the email exists.
- Use single-use, expiring, hashed reset token.
- Revoke active sessions or offer session revocation after successful reset.
- Notify the account owner of security-sensitive changes.

Proposed endpoints:
- `POST /api/v1/auth/register`
- `POST /api/v1/auth/login`
- `POST /api/v1/auth/logout`
- `POST /api/v1/auth/refresh` (only if refresh-token architecture is selected)
- `POST /api/v1/auth/email/verify`
- `POST /api/v1/auth/email/resend-verification`
- `POST /api/v1/auth/password/forgot`
- `POST /api/v1/auth/password/reset`
- `GET /api/v1/auth/sessions`
- `DELETE /api/v1/auth/sessions/{session_id}`

### 3.6 Application sessions and cookies

Recommended browser pattern:
- Next.js BFF holds the browser-facing session in an HttpOnly cookie.
- Cookies are `Secure` in production, `HttpOnly`, and use a deliberately selected `SameSite` policy.
- Prefer a host-only cookie for `peligrosa.app` if the BFF proxies API calls. Do not broaden cookie domain to `.peligrosa.app` unless a concrete cross-subdomain need is proven.
- Protect cookie-authenticated state-changing endpoints against CSRF (anti-CSRF token and/or strict Origin checks, plus appropriate SameSite).
- Rotate session IDs after login, privilege changes and reauthentication.
- Support server-side revocation and logout.
- Keep access/refresh credentials out of localStorage and browser-readable JavaScript.
- Do not store provider access tokens unless a specific feature needs them; if stored, encrypt and scope them.

A signed cookie alone is not automatically a secure session strategy. Choose either opaque server-side sessions or a carefully designed token/session approach and document expiry, rotation, revocation and CSRF behavior.

### 3.7 Account linking and unlinking

Linking must happen from an authenticated Peligrosa session:
- User selects “Connect Google” or “Connect Telegram”.
- Backend creates state/nonce/PKCE context and verifies provider proof.
- Provider identity is attached to the currently authenticated `users.id`.
- If the identity is already linked to a different user, reject and start a deliberate recovery process. Never silently merge accounts.
- Require reauthentication for unlinking a sign-in method or changing critical account details.
- Prevent removal of the last usable login method unless another recovery method is established.
- Send a security notification after link/unlink changes.
- Audit the action without storing provider secrets.

Telegram deep-link account linking:
- Generate cryptographically random, high-entropy, single-use code.
- Store only a hash, associated user ID, purpose, expiry (e.g. 10 minutes), creation metadata and consumed timestamp.
- Put only the opaque code in the bot deep link; no email, internal UUID, balance or personal data.
- Bot verifies and consumes it server-side.
- Rate-limit creation and attempts; invalidate on logout/account change.
- If Telegram ID already belongs to another Peligrosa account, stop; do not merge automatically.

### 3.8 Roles and authorization

Initial website roles:
- `user`
- `editor`
- `admin`

Requirements:
- Default role on registration is always `user`.
- Never accept a role from public registration input.
- First-admin bootstrap must be a one-time controlled operator action (e.g. a deployment command or protected database procedure), not a public endpoint.
- Only admin can grant/revoke privileged roles.
- Protect against removing/demoting the last admin.
- Enforce role checks server-side on every CMS mutation.
- Editors may manage blog content but not manage accounts, roles, wallet adjustments or system settings unless explicitly granted.
- Admin role is not equivalent to Telegram operator ID.
- Existing operational admin login remains separate and unchanged in initial rollout.

### 3.9 Account profile and settings

Proposed endpoints:
- `GET /api/v1/me`
- `PATCH /api/v1/me`
- `GET /api/v1/me/identities`
- `POST /api/v1/me/identities/{provider}/link`
- `DELETE /api/v1/me/identities/{identity_id}`
- `GET /api/v1/me/sessions`
- `DELETE /api/v1/me/sessions/{session_id}`

Only return safe profile fields. Never return password hashes, provider tokens, internal security metadata, or other users' data.

---

## 4. Central wallet, credits and payment records

### 4.1 Central wallet rule

The single wallet belongs to `users.id`. Existing `users.credits` is the current balance candidate; verify its semantics before relying on it.

Examples:
- User starts with 500 credits.
- Website spends 100 → shared balance 400.
- Telegram spends 50 → shared balance 350.
- Both platforms display 350 after refreshing/receiving an update.

No platform-specific balance columns or duplicated wallet tables.

### 4.2 Wallet domain service

One shared wallet service must be called by:
- Telegram message/image flows.
- Website web chat/image flows in the future.
- Telegram Stars payment fulfillment.
- Future website payment fulfillment.
- Explicitly authorized admin adjustments/refunds.

Proposed operations:
- `get_balance(user_id)`
- `debit(user_id, amount, reason, idempotency_key, metadata)`
- `credit(user_id, amount, reason, idempotency_key, metadata)`
- `refund(original_transaction_id, ...)`
- `list_transactions(user_id, cursor, limit)`

### 4.3 Atomicity and idempotency

- Use a single PostgreSQL transaction for balance change and ledger insert.
- Debit must be conditional/locked so two concurrent clients cannot overspend.
- Reject if balance is insufficient; never allow negative balance unless a documented product decision explicitly permits it.
- Every logical operation has an idempotency key.
- Enforce unique idempotency/payment references in PostgreSQL.
- Duplicate Telegram updates, payment webhooks, browser retries and queue retries must not duplicate credit/debit.
- Use decimal/integer credit units only; avoid floating-point balances.
- Record source/channel as metadata, not as separate wallet.
- Reconcile cached/current balance against the transaction ledger.

Inspect `credit_transactions` first. Reuse it if it can represent grants, spends, refunds, purchases, admin adjustments and idempotency. Add columns or a separate idempotency table only when necessary; do not create a competing ledger.

### 4.4 Wallet API

- `GET /api/v1/me/wallet`
- `GET /api/v1/me/wallet/transactions?cursor=...`
- Internal service operations for debit/credit; do not expose arbitrary public “add credits” endpoints.
- Admin adjustment endpoint, if needed, requires admin role, reason, audit event and idempotency.

Response should include balance and currency/unit definition, not private payment secrets.

### 4.5 Telegram Stars

- Stars checkout remains inside the Telegram bot only.
- Website UI must not offer Telegram Stars.
- Bot validates Telegram's successful payment update before fulfillment.
- Record invoice/payload and Telegram charge/provider references according to current official API.
- Verify expected currency (XTR), amount, product and associated Peligrosa user.
- Fulfill exactly once; payment event and wallet credit are transactionally/idempotently recorded.
- Handle pre-checkout validation, successful payment, duplicate updates, refunds and support flow.
- Never credit from a client-side “success” screen or unverified callback.
- Telegram Stars purchase increases the central wallet; website reads the same balance.
- Follow current Telegram terms and digital-goods requirements; re-check official documentation before implementation.

### 4.6 Future website payments

Card or other website payment providers are not selected yet.
- Create checkout session server-side.
- Bind provider session to internal user, product, amount, currency and idempotency reference.
- Verify webhook signatures and event freshness.
- Do not credit on redirect/query parameters.
- Handle duplicate, delayed, failed, disputed and refunded events.
- Successful fulfillment credits the same central wallet.
- Website must not display Telegram Stars as a payment choice.

Pricing, tax, refund policy, payment provider and legal requirements remain separate decisions.

---

## 5. Blog CMS and content API

### 5.1 Public features

- Dynamic TR/EN blog list and article pages.
- Public API returns published content only.
- Category/tag filtering, pagination and search.
- Per-locale slug, title, excerpt, Markdown body and SEO metadata.
- Canonical/hreflang, Article JSON-LD, Open Graph, sitemap and RSS.
- Related posts may be added after basic publishing is stable.

### 5.2 Editorial features

- `/admin` Next.js UI, noindex and absent from public sitemap.
- Login, role-protected routes and server-side permission checks.
- Draft, scheduled, published, unpublished and soft-deleted states.
- Create/edit/preview/publish/unpublish/schedule.
- TR/EN translation association.
- Slug collision validation.
- Category/tag CRUD.
- Cover image with required alt text.
- Markdown editor with safe preview.
- Revision history and conflict detection.
- Autosave only after server-side auth and rate limiting.
- Audit trail for publish, delete, role and media actions.

### 5.3 Suggested data model

Choose one translation strategy after reviewing the website's current static content and SEO requirements. Recommended simple starting point:

- `blog_posts`: one row per language version.
- `translation_group_id`: shared UUID for translations of the same article.
- `language`: `tr` or `en`.
- `slug`: unique per locale (global uniqueness is also acceptable if simpler).
- `title`, `excerpt`, `content_md`, `seo_title`, `seo_description`.
- `status`, `published_at`, `scheduled_at`.
- `category_id`, `author_user_id`.
- `cover_image_key`, `cover_alt`.
- `created_at`, `updated_at`, `deleted_at`.

Additional tables:
- `blog_categories`
- `blog_tags`
- `blog_post_tags`
- `blog_revisions` if revision history is approved.

The alternative is a parent article table plus a translation table. Use only one coherent approach.

### 5.4 Blog API

Public examples:
- `GET /api/v1/blog/posts?lang=tr&page=1`
- `GET /api/v1/blog/posts/{slug}?lang=tr`
- `GET /api/v1/blog/categories?lang=tr`
- `GET /api/v1/blog/tags?lang=tr`
- `GET /api/v1/blog/rss.xml?lang=tr`

Editor/admin examples:
- `GET /api/v1/admin/blog/posts`
- `POST /api/v1/admin/blog/posts`
- `GET /api/v1/admin/blog/posts/{id}`
- `PATCH /api/v1/admin/blog/posts/{id}`
- `DELETE /api/v1/admin/blog/posts/{id}` (soft delete)
- `POST /api/v1/admin/blog/posts/{id}/publish`
- `POST /api/v1/admin/blog/posts/{id}/unpublish`
- Category/tag CRUD and media upload routes.

Use Pydantic validation, ownership/role checks, safe Markdown rendering and optimistic concurrency (e.g. version or updated timestamp). Public reads must never reveal drafts.

### 5.5 Media

- Use Cloudflare R2 as the planned object store.
- Browser requests upload authorization from the backend; use short-lived signed upload URLs if appropriate.
- Validate allowed formats, actual file signatures, size, dimensions and image decoding.
- Generate safe object keys; never trust user-provided filesystem paths.
- Store object key, MIME, dimensions, byte size, alt text and ownership metadata.
- Do not store uploads in the container filesystem.
- Restrict upload/delete to authorized editors/admins.
- Define image processing, CDN URL and deletion/orphan cleanup behavior.

---

## 6. Future web chat and shared conversation services

Web chat is a future phase, but backend design must not force a second chat system.

- Reuse existing `conversations`, `messages`, participant, character and memory services.
- A web request derives `user_id` from the authenticated session; never trust a user ID sent by the browser.
- Every conversation read/write verifies ownership through the internal user ID.
- Web and Telegram may open the same conversation only if product UX explicitly supports it; otherwise both can create separate conversations under the same user identity.
- Character memories remain user-scoped across that user's conversations, and isolated from every other user.
- Character-to-character/group reply behavior stays in the existing domain/orchestration layer, not duplicated in the web frontend.
- Source/channel metadata may identify `telegram` or `web`, without creating separate memory or wallet scopes.
- Image generation and history use existing services/storage rules.
- Rate-limit expensive actions and debit through the central wallet service.
- Do not return internal provider prompts, credentials, hidden chain-of-thought, or private system instructions to clients.

---

## 7. Logging, audit trail and observability

Logging must support debugging, cost analysis, abuse detection and future opt-in research without collecting unnecessary sensitive content.

### 7.1 Structured application logs

Use structured JSON logs to stdout/stderr so Docker collects them. Suggested fields:
- `timestamp` UTC
- `level`
- `service` (api, bot, web, admin, worker)
- `environment` (dev, staging, prod)
- `event` / `event_name`
- `request_id` / `correlation_id`
- `trace_id` when tracing is enabled
- `user_id` internal UUID when necessary and access-controlled
- `conversation_id` when necessary
- `channel` (telegram/web/internal)
- `route` or operation name
- `status_code`
- `duration_ms`
- `provider` and model name where relevant
- `input_tokens`, `output_tokens` if supplied by provider
- `provider_cost_usd` or normalized cost estimate with source/assumption
- `credits_charged`
- `error_code` and safe error category

Do not log:
- Passwords, password hashes, reset/verification tokens.
- OAuth authorization codes, ID/access/refresh tokens, client secrets.
- Session cookies, API keys, bot tokens, R2 credentials.
- Raw account-link challenges.
- Full payment payloads containing sensitive data.
- Full private conversation messages or hidden prompts by default.
- Unfiltered request/response bodies.

Use allowlisted log fields, not automatic full-object serialization.

### 7.2 Separate log categories

1. **Operational logs:** service start/stop, errors, health, latency, database connectivity.
2. **Security logs:** login success/failure, provider link/unlink, password reset, role changes, suspicious rate limits, session revocation.
3. **Business/audit events:** blog publish/delete, wallet credit/debit/refund, payment fulfillment, admin adjustment.
4. **AI usage/cost events:** provider/model, token counts, generation type, latency, retry count, cost and credit charge.
5. **Optional conversation analytics:** only privacy-reviewed, minimized, consent-aware events. Raw message content is not ordinary telemetry.

These categories may be stored in separate tables or systems based on retention and access needs. Do not make one giant unstructured log table the source of truth for payments or wallet balances.

### 7.3 AI request/response observability

For each AI operation, capture a metadata record:
- operation ID and correlation ID
- user ID and conversation ID (restricted access)
- channel (Telegram/web)
- character ID
- provider and model
- operation kind (chat, summary, memory extraction, reflection, image prompt, etc.)
- input/output token counts when available
- provider request ID when safe
- estimated/actual provider cost and currency
- charged credits
- latency, retries, timeout, success/failure
- prompt/template version and application version
- structured error category

Do not persist full prompts/responses in ordinary logs. If a separate content dataset is ever needed for quality evaluation or training, it requires explicit product/legal/privacy review, documented retention and access controls, and appropriate user consent/notice. Exclude passwords, payment information and other sensitive personal data. Provide deletion/retention behavior that honors the product's privacy commitments.

### 7.4 Audit events

Create an append-oriented audit trail for high-impact actions:
- login and logout events (without credentials)
- account linking/unlinking
- email/password changes
- session revocation
- role grants/revocations
- blog create/update/publish/unpublish/delete
- media upload/delete
- wallet adjustments/refunds
- payment fulfillment/refund
- account deletion requests and completion

Suggested fields:
- `id`
- `occurred_at`
- `actor_user_id` nullable for system action
- `target_user_id` nullable
- `action`
- `resource_type`
- `resource_id`
- `request_id`
- `source_channel`
- `result`
- minimal redacted metadata / reason

Audit records must not contain secrets or full private message text. Access is restricted to authorized operators. Define retention and tamper-resistance appropriate to operational risk.

### 7.5 Storage and retention

Initial practical deployment:
- Docker JSON logs to stdout/stderr with rotation limits.
- Central structured log viewer/collector can be added later; do not depend on manually SSH-ing into containers for every investigation.
- Business ledger and audit records live in PostgreSQL with explicit retention policy.
- Avoid storing duplicate raw provider payloads unless required for payment dispute/reconciliation; redact and restrict any retained payload.
- Document retention by log category and implement cleanup/rotation.
- Keep production logs out of public website/static directories.

### 7.6 Metrics and dashboards

Track:
- API request count, error rate, latency percentiles.
- Bot update handling success/failure and queue/processing lag if applicable.
- Database connection usage, slow queries, pool saturation.
- Login attempts, failures, lockouts, provider callback failures.
- New users by signup method and locale (aggregate reporting).
- Active users, conversations, messages and groups.
- Wallet credits sold, spent, refunded, granted; current outstanding credits.
- AI spend split by chat, summaries, memory, reflection/background jobs, image generation and provider.
- Tokens and estimated/actual cost by provider/model/character/operation.
- Cost per message/image and per active user.
- Telegram Stars payments: successful/failed/refunded totals, without exposing sensitive payment data.
- Blog views and publishing health only if privacy-friendly analytics are selected.

Admin dashboard must aggregate data; it should not expose private message bodies by default. Apply role checks and audit access to sensitive metrics.

### 7.7 Tracing and error reporting

- Add request correlation IDs across Next.js BFF → FastAPI → domain service → provider call.
- Consider OpenTelemetry-compatible traces/metrics when deployment complexity justifies it.
- Capture unhandled exceptions in a monitored error system with PII scrubbing.
- Never include environment variables, credentials, cookies or raw request bodies in error reports.
- Add health/readiness endpoints that do not disclose secrets or detailed internal configuration.

---

## 8. Security baseline

### 8.1 Network and secrets

- PostgreSQL must remain private; do not publish its port to the internet.
- API is exposed only through Caddy/reverse proxy and appropriate firewall/network policy.
- Keep admin operational service bound to localhost/private network as it is today.
- Use separate least-privilege credentials for services where feasible.
- Store secrets in server-side environment/secrets management; never commit `.env`.
- Rotate secrets and document emergency rotation.
- Keep production, staging and local credentials separate.
- Do not send secrets in chat, logs, screenshots, or PR descriptions.

### 8.2 Web application security

- Validate all inputs server-side.
- Use parameterized ORM/database queries.
- Escape output and sanitize Markdown/HTML.
- Apply CSRF protection for cookie-authenticated mutations.
- Apply restrictive CORS allowlist only if cross-origin browser requests are actually needed.
- Set secure headers (CSP, HSTS after HTTPS readiness, frame protections, content type protections, referrer policy).
- Apply rate limits to auth, link, media, blog and expensive AI routes.
- Restrict request size, upload size and processing time.
- Prevent IDOR by checking ownership on every resource.
- Do not expose stack traces, internal IDs unnecessarily, provider details or secrets.

### 8.3 Abuse and cost controls

- Per-IP and per-account limits for registration, login, password reset and account linking.
- Per-user quotas/rate limits for expensive AI and image operations.
- Server-side credit validation before paid actions.
- Idempotent retries and bounded provider timeouts.
- Circuit-breaker/fallback policy for provider outages where appropriate.
- Admin alerts for unusual spend, repeated failures, payment anomalies and account takeover signals.

### 8.4 Privacy and user rights

- Document what account, payment, conversation, memory and usage data is collected and why.
- Minimize personal data and restrict internal access.
- Provide account/session management and clear deletion/export policy decisions before launch.
- Keep payment records only as required for accounting, fraud prevention and legal obligations; deletion policy must account for mandatory retention.
- Do not use conversations for model training by default without an explicit, informed, documented consent process and opt-out/deletion policy.
- Do not infer or store sensitive personal traits for marketing or training.
- Define data processing and retention for Google, Telegram, email provider, R2, AI providers and monitoring vendors.

---

## 9. Email and notification subsystem

Email is required for email verification and password reset; later it can support receipts and account security notifications.

- Select a transactional email provider after comparing deliverability, cost and regional availability.
- Verify sender domain (SPF, DKIM, DMARC).
- Use templates for verification, password reset, new login/security event, account-link change and later receipts.
- Use one-time expiring tokens stored as hashes.
- Do not include passwords or sensitive account details in email.
- Track delivery status and provider message ID without logging message secrets.
- Rate-limit sends and prevent enumeration/abuse.
- Provide localized Turkish and English templates.
- Queue/retry transient provider failures without sending duplicates.

---

## 10. Database, migrations and backup safety

### 10.1 Database rules

- Reuse the existing PostgreSQL service and volume.
- Do not create a second production database for the website.
- Do not change existing table semantics without compatibility review.
- Add indexes/constraints deliberately and test query plans for high-traffic paths.
- Keep migrations backward-compatible where possible.
- Use explicit foreign-key deletion behavior.
- Do not store uploaded image bytes in PostgreSQL; store object metadata/keys.

### 10.2 Migration ownership

Current bot startup runs `alembic upgrade head`. The API must not independently run migrations at startup.

Before introducing API:
1. Inspect exact current Compose command and startup ordering.
2. Confirm only one migration runner can execute at deployment.
3. Prefer a controlled one-shot migration job in a later reviewed deployment change.
4. Do not modify bot startup migration behavior casually.
5. Test migration on a disposable/test database.
6. Verify backup and restore before production migration.

### 10.3 Backup and recovery

Before schema or production deployment changes:
- Take a PostgreSQL backup.
- Verify backup file is non-empty and can be restored to a test instance.
- Define retention and off-server storage.
- Back up critical object storage metadata/configuration and understand R2 object recovery/versioning options.
- Document rollback/forward-fix steps.
- Never use `docker compose down -v`, volume deletion, or broad destructive cleanup against production.
- Keep changes isolated to the relevant project/Compose stack.

### 10.4 Connection pools

Bot, admin and API share PostgreSQL. Set conservative API pool sizes and monitor total connections. Include overflow, worker count and database max connections in capacity planning. Do not assume each service's default pool is harmless.

---

## 11. Next.js website and BFF contract

- Keep website as Next.js App Router.
- Server-side `API_BASE_URL`; no private API URL/token in `NEXT_PUBLIC_*`.
- One typed API client generated from FastAPI OpenAPI where practical.
- BFF routes handle authenticated browser mutations and session cookies.
- Browser never connects directly to PostgreSQL.
- Public blog pages can use ISR/tag/path caching.
- Publishing/unpublishing triggers authenticated revalidation with a high-entropy secret or signed request.
- Revalidation endpoint validates allowed paths/tags and cannot be abused as an arbitrary cache purge.
- Sitemap, RSS, canonical/hreflang and OG metadata read from published API data.
- Define a bounded stale cache behavior during API outages; never return unpublished content as fallback.
- Middleware must correctly handle locale routes and locale-independent `/admin` routes.
- Keep admin noindex and out of sitemap.

---

## 12. Testing and quality gates

Required test layers:
1. Unit tests for auth, role checks, wallet calculations, blog state transitions and sanitization.
2. Database integration tests for unique identities, foreign keys, atomic wallet debit/credit and idempotency.
3. API tests for auth callbacks, session cookies, CSRF, permissions and public/private blog visibility.
4. Telegram payment tests for duplicate updates, invalid currency/amount, wrong user, refunds and replay.
5. Cross-platform wallet tests: web debit then Telegram balance read; Telegram debit then web balance read; concurrent debit race.
6. Account-link tests: expired token, replay, token hash, identity already attached elsewhere, unlink last method.
7. Security tests for IDOR, XSS/Markdown, CSRF, rate limits, file upload validation and role escalation.
8. End-to-end tests for Google, Telegram and email flows using test credentials/mocks; never put production credentials in CI.
9. Migration tests from a sanitized copy of the current schema and data shape.
10. Regression tests for existing Telegram bot and operational admin behavior.

CI gates:
- Formatting/lint/type checks.
- Existing test suite plus new tests.
- Migration upgrade test.
- Dependency/security scanning where available.
- No secrets in repository.
- PR review before merge.
- Production deploy only after explicit approval and backup verification.

---

## 13. Deployment and release strategy

1. Inspect live services and Compose files; record current image tags, networks, volumes, ports and health checks.
2. Create a staging/test environment or isolated test database.
3. Add API skeleton with health endpoint only; no schema migration.
4. Deploy API privately and verify Caddy routing/health without exposing database.
5. Add auth and provider callbacks with test clients first.
6. Add central wallet API only after proving the bot and API call the same wallet service/transaction semantics.
7. Add blog schema and read endpoints.
8. Add CMS endpoints and website UI.
9. Enable features gradually using configuration/feature flags where appropriate.
10. Monitor errors, auth failures, wallet reconciliation and provider spend.
11. Roll back application images if needed; do not roll back by deleting database volumes. Database rollback requires a migration-specific plan.

No deployment, service restart, schema migration, payment action or destructive operation is authorized by this design document.

---

## 14. Phased implementation plan and ownership

| Phase | Work | Primary owner |
|---|---|---|
| 0 | Inspect current main, PR #59/#60, live Compose, auth/wallet/migrations; finalize contracts | ChatGPT coordinates; Bot Dev inspects backend; Web Dev inspects frontend |
| 1 | FastAPI skeleton, health/readiness, config, internal Docker service | Telegram/Bot Dev |
| 2 | Session/auth foundation, email verification/reset, roles, audit | Telegram/Bot Dev |
| 3 | Google OIDC and Telegram Login/OIDC; provider identity mapping and secure linking | Telegram/Bot Dev |
| 4 | Shared wallet service audit/refactor, idempotency, cross-platform tests | Telegram/Bot Dev |
| 5 | Blog models/migrations and public API | Telegram/Bot Dev |
| 6 | Blog admin API, media/R2, publish/revalidation events | Telegram/Bot Dev |
| 7 | Website BFF, sign-in UI, account settings, blog CMS and dynamic public blog | Web Dev |
| 8 | Admin metrics/log views and operational observability | Bot Dev + Web Dev |
| 9 | Future web chat reusing existing domain services | Shared, after separate approval |

Keep each phase in small, reviewable PRs. Avoid two agents editing the same files/branch simultaneously. The API contract is agreed first; Web Dev consumes it and Bot Dev implements it.

---

## 15. Definition of done

### Identity
- User can sign in with Google, Telegram or email/password.
- All methods map to one internal Peligrosa user after explicit linking.
- Matching email does not silently merge accounts.
- Sessions can be revoked and sensitive account changes are audited.
- Admin/editor privileges cannot be self-assigned.

### Wallet
- Telegram and website show one identical balance.
- Spending from either platform updates the same balance atomically.
- Concurrent spends cannot overspend.
- Duplicate payment events cannot duplicate credits.
- Telegram Stars are only offered inside Telegram, never as website checkout.
- Telegram Stars credits are visible on the website after account linking.
- Future web payment provider credits the same wallet after verified webhook only.

### Blog
- Authorized editor/admin can create, edit, preview and publish TR/EN content.
- Public API returns published posts only.
- Translation versions are linked.
- Media is stored in R2 and validated.
- SEO, sitemap and cache revalidation work.

### Operations and privacy
- Logs are structured, correlated and redacted.
- AI cost can be broken down by operation category/provider/model.
- Audit events exist for sensitive actions.
- Private message bodies and secrets are not written to ordinary logs.
- Backups are restorable and migrations have one owner.
- Existing Telegram bot, operational admin and production database remain intact.

---

## 16. Open questions to resolve before implementation

- Confirm current auth/session implementation (likely absent based on inspected main; verify again).
- Confirm whether `users.telegram_id` remains canonical or migrates to provider identity mapping.
- Inspect exact `credit_transactions` and `star_payments` schemas and current wallet code.
- Choose Google and Telegram OIDC callback strategy and provider configuration.
- Choose transactional email provider.
- Decide session storage (database-backed opaque sessions versus another reviewed design).
- Decide blog translation schema and category/tag localization.
- Confirm R2 bucket, CDN domain, upload limits and retention.
- Decide log/audit retention and monitoring stack based on VPS capacity and budget.
- Define consent, retention and deletion policy before any conversation-content dataset is created.
- Confirm backups and restore procedure.
- Review pending PRs and actual production deployment before implementation.

**Explicit exclusions:** website Telegram Stars checkout; separate website wallet; second production PostgreSQL; automatic account merge; replacement of current operational admin; production deployment; unreviewed migrations; destructive database/volume operations.
