# Peligrosa Platform Architecture Plan

**Status:** Proposed architecture — awaiting review  
**Scope:** Website, shared API, identity, central credit wallet, blog, and future web chat  
**Repository:** `sevilstan/Peligrosa`

This document records the agreed product and architecture direction. It is a planning document only: it does not implement code, create migrations, change production services, or authorize deployment.

---

## 1. Product decisions

1. Peligrosa will have one platform identity per user, represented by the existing `users.id` UUID.
2. Telegram and the website will use the same user record, conversations, character memories, subscription state, and credit balance where applicable.
3. The website will **not** offer Telegram Stars as a checkout/payment method.
4. Telegram Stars purchases will remain inside the Telegram bot. Credits purchased there will be added to the user's central Peligrosa wallet and will also be visible and spendable on the website after the Telegram account is linked.
5. A user spending credits on either platform reduces the same balance immediately. There must not be separate Telegram and website wallets.
6. Website payment methods (for example, card payments) can be added independently later. Any successful purchase must credit the same central wallet.
7. Website blog content will be dynamic and stored in the existing PostgreSQL database, not committed as static content files.
8. The existing Telegram bot, PostgreSQL data, and operational admin service must be preserved.

## 2. Target architecture

```text
                         Visitors / Members
                                |
                      https://peligrosa.app
                                |
                    Next.js 15 Website (existing)
                    - Public pages and blog
                    - /admin editorial interface
                    - Account and future web chat
                    - Next.js BFF / server routes
                                |
                  HTTPS /api requests (server-side)
                                |
                   api.peligrosa.app (planned)
                      Shared FastAPI application
                    - Authentication and identity
                    - Account linking
                    - Central wallet services
                    - Blog API and admin API
                    - Future web chat API
                                |
                       Existing PostgreSQL
                    - users and credit_transactions
                    - conversations and messages
                    - character and user memories
                    - Telegram payment records
                    - new blog tables
                                ^
                                |
                    Existing Telegram bot
                    - Telegram chat and groups
                    - Telegram Stars invoices
                    - Telegram account linking
                    - Uses the same wallet services/rules

Existing operational admin service remains separate:
- Current internal admin UI and daily reports remain available.
- It is not replaced by the website editorial panel.
- Telegram operator IDs remain separate from website user roles.
```

### Existing VPS services

The current deployment already has the website, Telegram bot, PostgreSQL, operational admin service, and Caddy reverse proxy. The shared FastAPI API is a **planned new service**, not an existing running service.

Proposed API deployment:
- Container/service name: `peligrosa-api` (confirm naming against current Compose conventions).
- Internal bind: `127.0.0.1:8001` or private Docker networking only.
- Public hostname: `api.peligrosa.app`, routed through Caddy.
- Reuse the existing PostgreSQL service and network where safely possible.
- Do not create a second PostgreSQL instance.
- Keep production database ports private.

The Next.js website should call the API through server-side code/BFF for authenticated operations. The browser should not receive provider secrets or long-lived backend credentials.

## 3. Shared identity and authentication

### 3.1 Existing identity foundation

The current `users` model already has:
- `id`: internal UUID primary key.
- `telegram_id`: nullable and unique.
- `email`: nullable and unique.
- `password_hash`: nullable.
- Existing profile, language, activity, credit, and subscription fields.

The nullable Telegram/email fields allow Telegram-first and web-first accounts in principle. However, the existing email/password columns are not proof that registration, login, verification, or session endpoints already exist. Inspect the actual implementation before designing migrations.

### 3.2 Supported sign-in methods

Planned sign-in options:
1. Continue with Google.
2. Continue with Telegram (prefer Telegram's current supported Login/OIDC flow; verify current provider requirements during implementation).
3. Continue with email and password.

All successful methods establish a Peligrosa session for one internal `users.id`.

Provider tokens are used to verify identity with the provider; they are not the Peligrosa application's own session token.

### 3.3 Provider identity mapping

Prefer a dedicated provider identity mapping (for example, `user_identities`) rather than treating provider email as the identity key:

- `user_id`
- `provider` (google, telegram)
- `provider_subject` (stable provider-specific subject / Telegram user identifier)
- timestamps and relevant verification metadata

Enforce uniqueness on `(provider, provider_subject)`.

Do not automatically merge accounts merely because email addresses match. Account linking must require an authenticated session for the account being linked and a fresh proof from the provider being linked. If the provider identity already belongs to another Peligrosa account, stop and use a deliberate recovery/support process; do not silently move it.

### 3.4 Account linking flows

**Telegram-first user adds website access**
1. User starts in Telegram and already has a Peligrosa `users.id`.
2. User chooses a secure website/account-link flow.
3. The flow proves control of the Telegram account and allows the user to add/verify an email and password or link Google.
4. The existing user row is updated; do not create a duplicate account.

**Web-first user links Telegram**
1. User signs into the website.
2. User chooses “Connect Telegram”.
3. Backend creates a short-lived, single-use, high-entropy linking challenge.
4. Website opens the official bot deep link carrying an opaque one-time token.
5. Bot verifies the challenge server-side and links the Telegram identity to the already-authenticated Peligrosa user.
6. Challenge is consumed and cannot be replayed.

Store only a hash of one-time challenges. Give them a short expiry (for example, 10 minutes), single-use semantics, and rate limits. Do not put personal data or internal user IDs in a deep-link token.

If the Telegram identity or email is already attached to another account, do not auto-merge. Require a deliberate account-recovery process that protects credits, payments, conversations, and memories.

### 3.5 Sessions and security

Proposed web session design:
- Secure, HttpOnly, appropriately scoped cookies.
- SameSite policy selected for the actual BFF/callback flow.
- CSRF protection for cookie-authenticated state-changing requests.
- Short-lived access/session credentials and a safe renewal/revocation design.
- Password hashing with a modern password-hashing algorithm (Argon2id is the proposed default).
- Email verification and password reset flows.
- Login and linking rate limits.
- Never log passwords, raw provider tokens, session cookies, or raw linking challenges.

The exact OAuth/OIDC callback, state, nonce, PKCE, cookie, and CSRF design must be documented before implementation.

### 3.6 Roles

Use the shared user identity for website roles, initially:
- `user`
- `editor`
- `admin`

Only authorized administrators may grant or revoke privileged roles. Define a safe first-admin bootstrap procedure outside public registration; never allow users to self-select admin. Protect against accidentally removing the last administrator.

Keep website roles separate from Telegram operator configuration such as `ADMIN_TELEGRAM_IDS`.

The existing operational admin service uses its own single-password signed-cookie mechanism and should remain unchanged during this project unless a separately reviewed migration is approved.

## 4. Central credit wallet

### 4.1 One wallet, not one wallet per platform

The existing `users.credits` field is the shared displayed balance. It belongs to the Peligrosa user, not to Telegram or the website.

Example:
- Starting balance: 500 credits.
- Spend 100 on website: remaining balance is 400.
- Spend 50 in Telegram: remaining balance is 350.
- Both clients read the same current balance.

The website must not maintain a separate credit balance, and Telegram must not maintain a platform-specific copy.

### 4.2 One shared wallet service

All credit operations must go through one backend wallet/domain service used by both the Telegram bot and the shared API. Do not duplicate debit/credit business logic in Next.js or in separate platform-specific implementations.

The service should support:
- Read balance for the authenticated `user_id`.
- Atomic debit for a validated action.
- Credit from a confirmed purchase or grant.
- Refund/reversal with a reference to the original transaction.
- Transaction history.
- Internal reason/source metadata (for example, Telegram chat, web chat, image generation, Stars purchase, card purchase, admin adjustment).

### 4.3 Consistency and concurrency

A balance update must be atomic in PostgreSQL. Concurrent requests from Telegram and web must not both spend the same credits.

Implementation should use a transaction-safe approach (for example, a conditional atomic update or row locking) and reject a debit if the available balance is insufficient.

Use `credit_transactions` as the auditable ledger after inspecting its current schema and semantics. Do not create a duplicate ledger if the existing table already covers the required use cases.

Each credit operation needs an idempotency strategy so retries, duplicate Telegram updates, webhook retries, and browser resubmissions cannot double-credit or double-debit. Enforce appropriate uniqueness at the database level for external payment references and operation keys.

The balance and ledger must be updated in the same database transaction. Define how reconciliation detects any mismatch between `users.credits` and the ledger.

### 4.4 Payment channel policy

**Telegram**
- Telegram Stars (XTR) purchases remain inside the Telegram bot.
- Validate successful payment using Telegram's official payment update flow before crediting.
- Record provider payment identifiers and make fulfillment idempotent.
- Handle refunds/support according to current Telegram requirements.
- No Telegram Stars checkout button or Telegram-payment option on the website.

**Website**
- The website may later support card or other approved web payment providers.
- A confirmed website payment credits the exact same central wallet.
- Provider checkout/session creation and webhook verification happen server-side.
- Never credit on a browser redirect alone; wait for verified provider confirmation.

Payment provider selection, pricing, taxes, refunds, and legal/compliance requirements are separate decisions and are not finalized by this document.

## 5. Blog and editorial CMS

### 5.1 Website experience

Existing Next.js blog pages are currently static and read from `src/data`. Preserve the existing design and SEO features while replacing the static content source with API-backed data.

Public website:
- `/[locale]/blog` list page.
- `/[locale]/blog/[slug]` article page.
- Turkish and English content.
- Category/tag filtering, pagination, and search can be phased.
- Canonical URLs, hreflang, Article JSON-LD, Open Graph, sitemap, and RSS should use published content.
- Drafts must never be returned from public endpoints.

Admin/editor website:
- `/admin` route, excluded from public sitemap and indexed search.
- Login and role-protected dashboard.
- Post list with status/language filters and search.
- Create/edit drafts, preview, publish, unpublish, schedule, and soft-delete.
- Category and tag management.
- Cover image upload and required alt text.
- SEO title/description and slug editing.
- Turkish/English translation association.
- Revision history and safe autosave/concurrent-edit handling.

The website admin panel is an editorial CMS. It does not replace the existing internal operational admin service.

### 5.2 Proposed data model

Final names and fields must be checked against existing conventions before migration. Proposed logical entities:

- `blog_posts`: shared article identity and publication metadata, author reference, category, status, timestamps, soft-delete metadata.
- `blog_post_translations`: per-language title, slug, excerpt, Markdown content, SEO fields, and cover media metadata; unique language/slug constraints.
- `blog_categories`: localized category names/slugs or a translation structure.
- `blog_tags`: localized tag names/slugs or a translation structure.
- `blog_post_tags`: many-to-many association.
- `blog_revisions`: optional revision history, introduced only if its value justifies the added complexity.

An alternative is one `blog_posts` row per language with a shared `translation_group_id`. Choose one coherent model; do not implement both. The chosen model must support one article's TR/EN versions being linked while each translation has its own slug and SEO metadata.

Use foreign keys and indexes appropriate to public listing queries and admin filtering. Author references should handle account deletion according to a documented retention policy.

### 5.3 Content and media

- Markdown can be stored as source content, but render it with a maintained, safe renderer and sanitize/allowlist HTML to prevent XSS.
- Validate upload MIME type, actual file content, size, dimensions, and authorization.
- Store blog media in Cloudflare R2 (planned), not inside an ephemeral application container.
- Store object keys and metadata in the database; generate stable public/CDN URLs through a controlled media URL strategy.
- Do not mix blog media with existing character/image-generation storage without an explicit storage design.

### 5.4 Proposed API surface

Versioned API prefix: `/api/v1`.

Public read endpoints (examples):
- `GET /blog/posts?lang=tr&page=1&category=...`
- `GET /blog/posts/{slug}?lang=tr`
- `GET /blog/categories?lang=tr`
- `GET /blog/tags?lang=tr`
- `GET /blog/rss.xml?lang=...`
- Sitemap data or a dedicated sitemap endpoint as agreed with the Next.js implementation.

Authenticated editorial endpoints (examples):
- `GET /admin/blog/posts`
- `POST /admin/blog/posts`
- `GET /admin/blog/posts/{id}`
- `PATCH /admin/blog/posts/{id}`
- `DELETE /admin/blog/posts/{id}` (soft delete)
- `POST /admin/blog/posts/{id}/publish`
- `POST /admin/blog/posts/{id}/unpublish`
- `POST /admin/blog/media`
- Category/tag CRUD endpoints.

Authenticated account/wallet endpoints (examples):
- `GET /me`
- `GET /me/wallet`
- `GET /me/wallet/transactions`
- Account linking and unlinking endpoints with fresh proof and anti-replay protections.

These are illustrative contracts, not finalized endpoint names. Generate TypeScript types from the actual FastAPI OpenAPI schema once the API is implemented.

## 6. Website integration and cache revalidation

- Use a server-side `API_BASE_URL`; do not expose private API configuration as `NEXT_PUBLIC_*`.
- Use a single typed API client in the Next.js project.
- Prefer Next.js BFF/server routes for authenticated browser actions. Keep backend credentials and provider tokens out of browser JavaScript.
- Public blog pages may use Next.js caching/ISR.
- On publish, unpublish, or edit, the backend or trusted publishing workflow should trigger a signed, secret-protected Next.js revalidation endpoint.
- Revalidation requests must authenticate the caller and validate the target path/tag.
- Sitemap and Open Graph metadata must be generated from published content.
- Define a bounded stale-cache/fallback strategy if the API is temporarily unavailable; never serve drafts as fallback.

## 7. Shared API and database deployment

- Add the API as a separate application container using the existing Python project and database, after confirming the correct Dockerfile, dependency, settings, and Compose structure.
- Keep API connection-pool limits conservative because the bot and admin already use PostgreSQL connections.
- API must not run Alembic migrations independently at startup.
- There must be one controlled migration runner per deployment. The current bot startup invokes `alembic upgrade head`; inspect and deliberately manage this behavior before introducing another service.
- Prefer a controlled one-shot migration/deploy step in the longer term, but do not change the current bot startup process without a reviewed migration plan.
- Test every migration against a test database first.
- Take and verify a backup before production schema changes.
- Initial schema changes should be additive and backward-compatible.
- Do not run destructive Compose commands, remove volumes, recreate the production database, or expose PostgreSQL publicly.
- Keep the current operational admin service isolated and working.

## 8. Privacy, memory, and authorization boundaries

- Every conversation, message, credit, and memory access must be scoped to the authenticated internal `user_id`.
- Character memory remains user-scoped and must never leak between different Peligrosa users.
- Web API endpoints must call the existing domain services (for example, conversation and memory services) rather than reimplementing authorization or bypassing isolation.
- A website user must not be able to access another user's conversation, image history, wallet, or memory by changing an ID in a request.
- Do not log private message content, passwords, raw tokens, or payment secrets by default.
- Define retention, deletion, and consent rules before using conversations for future model training.

## 9. Implementation phases

Keep the work in small, reviewable PRs. Do not combine the entire platform into one large PR.

1. **Discovery and design:** inspect current `origin/main`, existing migrations/models/services, website repo, and unmerged PRs #59 and #60. Record which changes are not yet in main. Finalize contracts without assuming unmerged code exists.
2. **API skeleton:** health/version endpoint, configuration, internal Docker networking, no schema changes.
3. **Identity/auth:** provider identity mapping, email auth, Google and Telegram sign-in, session handling, role bootstrap, account linking.
4. **Central wallet integration:** expose the existing wallet behavior safely through shared services; add atomicity/idempotency only where the current implementation lacks it. Verify Telegram and web consume one balance.
5. **Blog data and public API:** additive migrations, public published-only reads, tests.
6. **Editorial API:** role-protected CRUD, media upload, publish workflow, audit/revisions as agreed.
7. **Website CMS and dynamic blog:** admin UI, editor, BFF, public dynamic pages, SEO and revalidation.
8. **Future web chat:** reuse the same user, conversation, message, character, memory, and wallet services; do not build a parallel chat system.

Each PR should include tests, migration notes (if applicable), rollback considerations, and explicit confirmation that existing Telegram flows remain compatible.

## 10. Acceptance criteria

- A Telegram user can access the website and, after securely linking/signing in, sees the same Peligrosa account.
- A linked user's credit balance is identical on Telegram and website.
- Spending credits on either surface atomically reduces that one balance.
- Duplicate payment/webhook/update processing cannot grant credits twice.
- Website does not show Telegram Stars as a payment option.
- Telegram Stars purchases made inside the bot credit the shared wallet.
- Website card payments, if introduced, credit the same wallet only after verified provider confirmation.
- Google, Telegram, and email sign-in all resolve to one internal Peligrosa identity when explicitly linked.
- Provider identities are never silently merged based only on matching email.
- Public blog endpoints return published content only.
- Admin/editor operations enforce server-side roles.
- Blog translations are linked and each locale has its own SEO-friendly slug.
- Existing Telegram bot, operational admin service, PostgreSQL data, and current production deployment remain intact.

## 11. Open decisions before implementation

- Inspect current wallet and `credit_transactions` semantics to determine whether the existing ledger is sufficient.
- Inspect exact current auth/session code (the nullable email/password columns alone do not mean auth is implemented).
- Select and verify the current Google and Telegram authentication integration requirements.
- Choose the final blog translation schema (`translation_group_id` rows versus separate translation table).
- Confirm R2 bucket, public delivery domain, upload limits, and image processing policy.
- Confirm the Next.js BFF cookie domain and callback/revalidation security design.
- Review PRs #59 and #60 and any other pending work before implementation.
- Confirm production backup/restore procedure and migration ownership.

---

**Non-goals for this plan:** no website Telegram Stars checkout, no second PostgreSQL database, no separate website credit wallet, no replacement of the current operational admin service, no automatic account merging, and no production deployment or destructive database operation.
