# Running Peligrosa (Telegram bot)

The bot uses long polling: it needs outbound internet only (Telegram, Groq),
no public address, no webhook, no open port.

## 1. What you need

- A Telegram bot token (BotFather).
- A Groq API key.
- A machine with Docker (any small VPS is enough to start).

## 2. First start

```bash
git clone https://github.com/sevilstan/Peligrosa.git && cd Peligrosa
cp .env.example .env
# edit .env: TELEGRAM_BOT_TOKEN, GROQ_API_KEY, POSTGRES_PASSWORD
docker compose up -d --build
docker compose logs -f bot
```

On every start the bot container first runs `alembic upgrade head` (applies
new migrations, never destructive on its own), then starts the bot. Characters
come from the `characters/` YAML files: every time the bot starts it creates
the database row of each new YAML file (so it shows up in Telegram) and
refreshes the texts of existing ones. A character you deactivated stays
inactive; nothing is ever deleted. To do it by hand: `python -m scripts.sync_characters`.

> `docker-compose.yml` and the Dockerfile were written but **not built or run
> in the development session** (no Docker daemon there). Run the first start
> yourself and watch the log before announcing the bot.

## 3. Updating

```bash
git pull
docker compose up -d --build   # migrations run automatically
```

## Credits (free trial, credits, subscription)

Off by default (`CREDITS_ENABLED=false` = no limits). **Turn it on in
production**, otherwise cost is unbounded. When on: a new user gets
`TRIAL_CREDITS` once, a message costs `MESSAGE_COST`, a group message
`MESSAGE_COST` for every character in the group, creating a group `GROUP_CREATE_COST` (free for
subscribers). A failed AI reply is refunded. Users see their balance with
`/credits`. An operator listed in `ADMIN_TELEGRAM_IDS` can give credits with
`/grant <telegram_id> <credits>`. Operators are never charged themselves
(messages, groups, pictures), so they can test everything freely.

### Selling with Telegram Stars

`/buy` shows what is on sale; payment is in Stars only (Telegram requires it
for digital goods, no payment provider token is needed). Everything is set in
`.env`: `CREDIT_PACKS` (`name:credits:stars,...`, the name is optional), `SUB_PRICE_STARS`, `SUB_DAYS`,
`SUB_DAILY_MESSAGE_CAP`, `SUB_GROUP_CREATE_FREE`, `SUB_BONUS_CREDITS`.
Nothing is unlimited: a subscriber has a daily message cap.

- Telegram approves each payment with us for only 10 seconds; the bot answers
  quickly and delivers only after `successful_payment`.
- Delivery is idempotent (the Telegram charge id is unique) and saved in one
  transaction with the credits. A payment for something no longer on sale is
  stored as `needs_review` and logged as an error with its charge id.
- `/refund <telegram_charge_id>` (operators): Telegram returns the Stars first;
  only if that works the credits/subscription days are taken back.
- Telegram requires `/terms`, `/support` and `/paysupport`. Set
  `SUPPORT_CONTACT`, and have a professional review the terms text in
  `app/telegram/texts.py` (`terms_text`) before going live. You are responsible
  for disputes. Test payments in Telegram's test environment first.

## Privacy: what users can delete

Users do **not** have a "delete all my data" or "download my data" command.
They can delete a chat with a character (`/delete`): that removes the chat, its
messages and what that character remembers about them, and nothing else.
Credits, payments, the credit history, the image ledger and the account row
(Telegram id, credit balance, subscription end) are accounting records and are
out of reach of that: payment records may have to be kept by law, and keeping
the row stops a deleted account from taking a new free trial.

Other requests about a user's data (erasure, a copy) go through support
(`SUPPORT_CONTACT`, `/support`) and are handled by the operator. The operator
tool for erasure is `UserDataService.delete_all` (every chat and message, the
characters' memories of the user, the user's own memory records, relationship
and mood data; it keeps the account row and the accounting records, and logs
`User data deleted: user_id=...`). A full data export is planned as an
admin-only feature of a future admin panel. Backups taken earlier still contain
old data until they expire: set a backup retention period and say so in your
privacy policy. Have the terms (`terms_text`) reviewed before going live.

### Training data and backups

Chats may be used to train models (the terms say so). A deleted chat is gone
from the database and so from new exports; to keep that true:

- Build datasets only with `python -m scripts.export_training_data --out
  file.jsonl`: it skips users whose data an operator wiped (and deactivated users)
  and replaces user ids with pseudonyms (needs `TRAINING_EXPORT_SALT`). Chat
  text can still contain personal details: protect exports like personal data.
- Before each new training run, run `--deleted-pseudonyms` and remove those
  users from every older export you keep.
- After **restoring a backup**, run `python -m scripts.reapply_deletions
  <file>`; the bot logs `User data deleted: user_id=...` for every deletion, so
  `grep "User data deleted" bot.log > deleted_users.txt` is enough. Keep these
  log lines for as long as you keep backups. Delete old backups on a schedule.
- A model that was already trained on someone's chats cannot be "untrained":
  decide the policy for that with a legal adviser before the first training run.

### Operator commands

Only Telegram ids in `ADMIN_TELEGRAM_IDS` can use them; everyone else just
gets "unknown command".
- `/stats`: last-24-hour users, messages, credits spent, Stars earned and
  pictures, plus all-time payments and how many pictures the cache saved.
  Counts only, no names or message text.
- `/grant <telegram_id> <credits>`: give credits.
- `/refund <charge id>`: return a Stars payment (see Selling with Telegram Stars).

## Monitoring basics

- `GET /health` answers 200 when the bot's database works, 503 otherwise;
  `GET /stats` shows AI calls, failures, average seconds and prompt/answer
  sizes per day (no user text). Enable with `HEALTH_PORT` (compose sets 8080,
  reachable only inside the container; `docker ps` shows healthy/unhealthy).
- Point an uptime service at `/health` through a reverse proxy only if you
  need outside checks; never publish the port directly.
- Counters live in memory and restart with the bot.
- **Error alerts:** set `ADMIN_TELEGRAM_IDS` and every operator gets a Telegram
  message for each ERROR our code logs (unhandled errors, AI provider failures,
  "payment received but not delivered") and a "Bot started" message after each
  restart. Operators must press /start in the bot once, otherwise Telegram
  refuses the message (logged as a warning). The same problem is sent once per
  `ALERT_DEDUP_SECONDS` with a count of held-back repeats; `ALERT_MAX_PER_HOUR`
  caps the total. Alerts contain the logger name and message only, never a
  traceback or user text. They cannot tell you the whole bot or server is down:
  also point an outside uptime service at `/health`. Database backups are a
  separate, still-open item.

## 4. Rate limits and cost (important before real users)

### Roleplay API provider

Set `AI_PROVIDER=roleplay` and `ROLEPLAY_API_KEY` in `.env` (never in chat or git).
On the trial key use `AI_MAX_CONCURRENT_REQUESTS=2` and
`AI_MAX_REQUESTS_PER_MINUTE=60`; after the first top-up the limits are 8 and 300.
The bot logs an ERROR (operator Telegram alert) on 402 out-of-credit, on 401 bad
key, and when the `X-Balance-USD` header falls below `ROLEPLAY_LOW_BALANCE_USD`
(at most once per 6 hours). Prompts and replies are never logged.

All AI calls go through one limiter (`AI_MAX_REQUESTS_PER_MINUTE`, default 25
for Groq's free 30/min). Extra requests wait in line (the user sees "typing...");
after `AI_MAX_QUEUE_WAIT_SECONDS` (60) the user gets "try again".

Calls per user message: direct chat about 2-3 (reply, memory extraction,
sometimes a summary). Group chat with 4 members: up to 1 speaker choice + 4
replies + 1 memory extraction, plus a feelings reflection every 8 messages and
a character-to-character exchange in about 1 of 4 messages (up to 3 more calls).

So the free tier supports **a few active group users at a time**. Before a
public launch: a paid tier (raise the limits), or a cheaper model for the small
helper calls. Limits are per process: run ONE bot process per API key.

### Pictures in chats (Xavira)

How it works: the user presses "Request photo" (or `/photo`), or asks for a
picture in the chat. The bot offers it ("costs N credits, want one?"); on
"yes" the credits are charged, the picture is made and sent. On any failure
the credits are returned. Pictures are for personal chats only, and
subscribers pay credits for them too (messages are what a subscription covers).

Setup:
1. In the Xavira dashboard make one character per person (this costs 1-2
   Xavira credits each) and copy its id.
2. Put it in that character's YAML as `image_character_id: <id>`. The YAML
   must also state `profile: age:` (18 or more); without both, no picture is
   made for that character and the bot says so.
3. In `.env`: `IMAGES_ENABLED=true` and `XAVIRA_API_KEY=...`, then restart.
   `IMAGES_ENABLED=true` without a key stops the bot at startup on purpose.
4. With the provided `docker-compose.yml` the pictures live in the `images`
   volume and survive redeploys. Back that volume up too if you care about
   old pictures (the database only stores their file names).

What goes to Xavira: only a prompt built from a few fixed scene words (setting,
pose, outfit) and the character id. Nothing a user typed is sent. The chat AI
writes those scene words from the recent chat.

Saving Xavira credits: finished pictures are cached per character and scene.
After `IMAGE_CACHE_MIN_VARIANTS` different pictures exist for a scene, other
users asking for the same scene get one of those instead of a new one, and
nobody gets the same picture twice. The user still pays the same credits.
Errors that need you (key rejected, out of credit, unknown character id, low
balance) are logged as ERROR and arrive as operator alerts.

Groups: `/photo` in a group asks "who should send it?" (only members that can be
drawn are listed); the chosen member sends the picture, same price and cache.

Create art: `/art` (or the "Create art" button) asks the user to describe a
picture; they reply with text and are offered it for `ART_COST` credits
(default 10). The text goes to Xavira as written, only cleaned (control
characters removed, at most 300 characters). No word filter on our side:
content moderation is Xavira's job, and a refused picture returns the credits.
These pictures are never cached (each one is a new Xavira call, hence the higher
price) and nothing is written to the logs about the text. The character must
still have an image id and an adult `profile: age:`. They show up in the gallery.

Image ledger: every picture attempt is one row in `image_generations`
(updated, never duplicated). Generation and delivery are separate facts:
generation is ok / refused / failed (and whether it was a real Xavira call or a
cached picture); delivery is pending / delivered / failed and only exists when
a picture was made. A picture that was paid for at Xavira but not delivered by
Telegram keeps its recorded Xavira credits, and a cache reuse only counts after
delivery. Amounts are **Xavira credits, the provider's own unit, not money**:
set `XAVIRA_CREDITS_PER_IMAGE` to what one successful picture uses (0 = not
recorded; refused and failed calls are assumed to use none, so check this
against Xavira's billing). `/stats` shows calls, refused/failed, made but not
delivered, delivered cache hits, Xavira credits used and the characters with
the most calls. A delivered row also keeps the picture's file key: that is the record of which user
already received which picture, so the cache never gives someone the same
picture twice, even after they deleted the chat that held it (an undelivered
picture does not count). No prompt or chat text is stored. The ledger is accounting data
and is not removed by users.

Delivery: a picture is added to the chat history (and the gallery) only after
Telegram has delivered it. If delivery fails, nothing is saved, the credits are
refunded once and a cached picture is not counted as used. If the photo was
delivered but saving it fails, the user keeps it, nothing is refunded and an
ERROR is logged (operator alert).

My pictures: `/gallery` (or the "My pictures" menu button) shows every picture
the user received as a slider (‹ n/total ›, newest first, up to 200, wraps
around). It reads the picture messages of the user's own chats, so deleting a
chat also removes those pictures from the gallery. If
a file is missing from the `images` volume, that slide is skipped.

### Pictures in Cloudflare R2 (instead of the local folder)

By default pictures live in `IMAGE_STORAGE_DIR` (a Docker volume). To keep them
in R2 instead (they survive server loss and need no volume backup):

1. In Cloudflare: create a **private** bucket (do not enable public access or a
   public domain; pictures are only ever read through the bot).
2. Create an R2 API token with *Object Read & Write* limited to that one bucket.
3. In `.env`:
   ```
   IMAGE_STORAGE=r2
   R2_ACCOUNT_ID=...        # Cloudflare account id
   R2_ACCESS_KEY_ID=...
   R2_SECRET_ACCESS_KEY=...
   R2_BUCKET=...
   R2_PREFIX=               # optional folder inside the bucket
   ```
   A missing value stops the bot at start-up and names the setting.
4. Copy the existing pictures once (keeps every key, safe to repeat, deletes
   nothing locally; `--dry-run` only counts):
   ```
   docker compose run --rm bot python -m scripts.migrate_images_to_r2 --dry-run
   docker compose run --rm bot python -m scripts.migrate_images_to_r2
   ```
5. Restart the bot. Keep the local volume for a while as a fallback; switching
   back is `IMAGE_STORAGE=local`.

If R2 is unreachable the bot logs `R2 download failed` / `R2 upload failed`
(error class only, never keys or secrets): a picture that cannot be read is
skipped, a new picture that cannot be stored fails the request (the user's
credits are refunded as for any failed picture).

## Admin web panel (daily tracking)

A read-only page for the operator: per day (in `ADMIN_TIMEZONE`) new and active
users, messages, credits spent, Stars paid, pictures, Xavira calls, failures and
Xavira credits, plus totals and the top picture characters. **Counts only**:
no message text, no user names.

1. In `.env` set a password of at least 12 characters (the panel refuses to
   start without it) and keep `ADMIN_COOKIE_SECURE=true`:
   ```
   ADMIN_PANEL_PASSWORD=<a long random password>
   ADMIN_TIMEZONE=Europe/Istanbul
   ```
2. `docker compose up -d --build` starts the `admin` service next to the bot.
   It listens on `127.0.0.1:8000` of the server only: it is **not** on the
   internet until you decide how to expose it.
3. Reach it in one of two ways:
   - **SSH tunnel (simplest, no domain needed).** From your computer:
     `ssh -L 8000:127.0.0.1:8000 user@your-server`, then open
     `http://localhost:8000`. The browser treats localhost as secure, so keep
     `ADMIN_COOKIE_SECURE=true`.
   - **Your own domain with HTTPS.** Put Caddy or nginx in front (Caddy gets
     the certificate by itself): `panel.example.com { reverse_proxy 127.0.0.1:8000 }`
     and set `ADMIN_TRUST_PROXY=true` so login throttling sees real addresses.
     Never publish port 8000 over plain http: the password would travel in the open.
4. Five wrong passwords from one address, or thirty overall, lock the login
   for 15 minutes. Changing the password logs every session out.

`/health` on the panel returns no data, so it is fine for an uptime monitor.

## 5. Database connections

A reply keeps its database connection while the AI answers, so
`DB_POOL_SIZE + DB_MAX_OVERFLOW` (default 10 + 20) is the number of
conversations that can be in flight. PostgreSQL's default limit is 100
connections; keep the sum well below it.

## 6. Backups

User conversations, memories and payment records live in the `pgdata` volume.
`scripts/backup_db.sh` writes a compressed dump, checks it, and deletes backups
older than `BACKUP_KEEP_DAYS` (default 14) only after a new good one exists.
Files are readable by their owner only: they contain users' chats.

```bash
# every night at 03:00 (crontab -e), from the project folder on the server:
0 3 * * * cd /srv/peligrosa && scripts/backup_db.sh /srv/backups >> /var/log/peligrosa-backup.log 2>&1
```

### Off-site copy (do this before real users)

A backup on the same disk dies with the disk. `scripts/offsite_backup.sh` copies
the newest backup to another place with [rclone](https://rclone.org) and deletes
copies there older than `OFFSITE_KEEP_DAYS` (default 30), only after checking
that the upload arrived complete. It only ever deletes `peligrosa-*.sql.gz`.

1. Install rclone on the server and run `rclone config` once: add your storage
   (Cloudflare R2 is "S3 compatible", provider Cloudflare; a separate bucket and
   API token from the pictures bucket, please), then add a second remote of type
   **crypt** on top of it. Backups contain users' chats; the crypt remote
   encrypts them before they leave the server. **Write the crypt passwords down
   somewhere safe outside the server: without them the off-site copies are
   unreadable.**
2. In cron, run it right after the backup:
   ```bash
   0 3 * * * cd /srv/peligrosa && scripts/backup_db.sh /srv/backups && OFFSITE_REMOTE=r2crypt:peligrosa-backups scripts/offsite_backup.sh /srv/backups >> /var/log/peligrosa-backup.log 2>&1
   ```
3. To use an off-site copy, download it (`rclone copyto r2crypt:peligrosa-backups/<file> .`) and restore it as below.

### Restoring

`scripts/restore_db.sh` has two modes (run it from the project folder on the server).

- **Test (safe, does not touch live data).** Loads the backup into a scratch
  database, prints row counts, deletes the scratch database:
  ```bash
  scripts/restore_db.sh /srv/backups/peligrosa-<time>.sql.gz
  ```
  It ends with `RESTORE TEST PASSED`. Run it once now and then every few weeks:
  a backup you never restored is only a hope.
- **Real recovery (replaces the live database).** First proves the backup
  loads completely into a scratch database (a backup with invalid SQL is
  refused and nothing is touched), then saves a safety dump of the
  current data (`pre-restore-*.sql.gz`, next to the backup), stops the bot
  and the admin panel, loads the backup in one transaction, starts them again:
  ```bash
  scripts/restore_db.sh /srv/backups/peligrosa-<time>.sql.gz --replace --yes
  ```
  If loading fails after the live database was dropped, the script rolls back
  by itself from the safety dump and starts the bot again (exit code 1, "RESTORE
  FAILED, ROLLED BACK"). If even that fails it says so (exit code 3, "ROLLBACK
  FAILED TOO"), leaves the services stopped and prints the exact command that
  restores the safety dump by hand.

  Afterwards re-apply deletions made after the backup was taken (users whose
  data was wiped must not come back):
  ```bash
  grep "User data deleted" bot.log > deleted_users.txt   # keep these log lines as long as backups
  docker compose run --rm -v "$PWD/deleted_users.txt:/app/deleted_users.txt:ro" bot \
      python -m scripts.reapply_deletions /app/deleted_users.txt
  ```
  Then run the readiness check below.

Backups are removed after `BACKUP_KEEP_DAYS` (and off-site after
`OFFSITE_KEEP_DAYS`); your privacy policy should state these retention periods.

### Pictures on the local disk are NOT in the database backup

`backup_db.sh` saves PostgreSQL only. With `IMAGE_STORAGE=local` the pictures
live in Docker's `images` volume and need their own copy (with R2 this goes
away: the bucket is the copy, so prefer R2 for production). Until then:

```bash
docker run --rm -v peligrosa_images:/data:ro -v /srv/backups:/out alpine \
    tar czf /out/images-$(date -u +%Y%m%d).tar.gz -C /data .
```

(`docker volume ls | grep images` shows the real volume name; it starts with the
project folder's name.) Copy that file off the server like the database backups.
Lost pictures are not fatal (they are regenerated or skipped), but users who
paid for them would lose them.

## Readiness check after every deploy

```bash
docker compose ps                                     # bot, db, admin: running / healthy
docker compose exec bot python -m scripts.smoke_test
```

The second command prints `PASS` / `WARN` / `FAIL` / `INFO` lines and ends with
`READY` or `NOT READY` (exit code 1). In production (`APP_ENV=production`) it
fails when `AI_PROVIDER=groq`: Groq is for free local testing, the live bot uses
`roleplay`. Locally set `APP_ENV=development` in `.env` (docker-compose takes it
from there; the default is production). It checks: bot token and AI key set, the
environment, the health endpoint, operators and support contact, picture and
payment settings, R2 bucket and keys (when used: tells a missing bucket from wrong keys), database connection, that
migrations are at the latest revision, that characters are loaded, and which
characters still lack an `image_character_id`. It makes no AI or picture call
(costs nothing) and never prints secrets.

## 7. Secrets and logs

- `.env` is never committed. Rotate a token that was ever pasted into a chat or log.
- Logs contain error types and counts, never message text or API keys.
  Keep `DEBUG=False` and `SQL_ECHO=False` in production.

## 8. Not done yet (decisions for the owner)

- An outside uptime check on `/health` (alerts cannot report a dead server).
- The first real `docker compose up --build` (the image has not been built in
  the development environment) and a restore test.
- A second process or webhook mode (needed only at larger scale).


## Picture prices and cost tracking

A realistic-v2 picture costs about $0.0727 (e.g. $40 for 550 pictures). To earn $250
from those 550 pictures, run `python -m scripts.pricing --spend 40 --photos 550 --revenue 250`:
it prints the credits per picture needed in each pack (70 / 84 / 100 for the
100:50, 300:125 and 1000:350 packs) and the safe price (100, so every pack earns the target).

Chosen prices: a message costs 1 credit (a group message 1 per character) and a
picture (or "Create art") 50 credits (`IMAGE_COST=50`, `ART_COST=50`). With the four
packs (starter 600/250⭐, pro 1300/500⭐, premium 2900/1000⭐, diamond 7500/2500⭐)
one picture then brings about $0.27 (starter) down to $0.22 (diamond) net, roughly
3 to 3.7 times its cost. The 6.25x target above would need 100 credits, so 50 is a
deliberate trade for a lower price; revisit it once real Roleplay costs are known.

Recommended settings: `XAVIRA_MODEL=realistic-v2`, `XAVIRA_USD_BY_MODEL=realistic-v2:0.0727`,
`STAR_NET_USD=0.013` (verify with a real payout). Leave `IMAGE_COST_BY_MODEL` empty
unless a model needs its own price.
The admin daily report then shows revenue, picture cost and net per day (picture
cost only; Roleplay and memory calls are not tracked yet).
