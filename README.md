# jobwatch — Phase 1: the watcher

Checks company job boards every ~3 minutes and sends a Telegram alert when a
**new** job matching your criteria appears.

```
job boards (ATS APIs) → fetch in parallel → SQLite: new or seen? → filter → Telegram
```

It reads the public JSON feeds that companies' own careers pages use
(Greenhouse, Lever, Ashby, Workday). It needs no login and has no account
that can get banned.

---

## Quick start (Windows PowerShell, from this folder)

```powershell
.venv\Scripts\Activate.ps1
```

Your prompt now starts with `(.venv)`. If PowerShell blocks the script, run
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.

```powershell
python -m jobwatch check
```

Shows what each board returns and which jobs your filters would match. Use it every time you edit `config.yaml`.

```powershell
python -m jobwatch --dry-run once
```

Runs one real cycle, printing alerts here instead of sending them. The **first** cycle only
memorises existing jobs ("seeding"), so you don't get 4,000 alerts for old postings.

```powershell
python -m jobwatch run
```

Runs forever. Stop with Ctrl+C.

## Telegram setup (5 minutes, you do this part)

1. In Telegram, open **@BotFather**, send `/newbot`, and choose a name and a username ending in `bot`.
   BotFather replies with a **token**. Treat it like a password.
2. Copy `.env.example` to `.env` and paste the token after `TELEGRAM_BOT_TOKEN=`.
3. Open your new bot in Telegram, press **Start**, and send it "hi".
4. Run `python -m jobwatch find-chat-id` and put the number it prints after `TELEGRAM_CHAT_ID=` in `.env`.
5. Run `python -m jobwatch test-telegram`. You should get a message on your phone.

From now on, `once` and `run` (without `--dry-run`) send alerts to Telegram.

## Commands

| Command | What it does |
|---|---|
| `check` | Fetch every board and show matches. No database, no alerts |
| `once` / `run` | One cycle / forever |
| `probe razorpay cred ...` | Find which ATS a company uses |
| `stats` | Board health, job counts, detection speed |
| `find-chat-id`, `test-telegram` | Telegram setup helpers |
| `--dry-run` | Print alerts instead of sending (put it *before* the command) |
| `-v` | Detailed logs |

Logs also go to `data/jobwatch.log`. The database is `data/jobs.db`.

## Adding companies

1. Open the company's careers page and click any job. The URL tells you the ATS:
   - `boards.greenhouse.io/<slug>` or `job-boards.greenhouse.io/<slug>` → `ats: greenhouse`
   - `jobs.lever.co/<slug>` → `ats: lever`
   - `jobs.ashbyhq.com/<slug>` → `ats: ashby`
   - `<tenant>.wdN.myworkdayjobs.com/<site>` → `ats: workday` (see `jobwatch/sources/workday.py`)
2. Or guess: `python -m jobwatch probe swiggy phonepe browserstack`.
3. Add a line under `companies:` in `config.yaml`, then run `check`.

If the URL shows something else (Darwinbox, Keka, Zoho, a custom site), that
company needs a new adapter: one new file in `jobwatch/sources/`.

## Tuning filters

Filters in `config.yaml` are **placeholders**. Replace them with your criteria.
The order is: title exclude → title include → location. Every stored job keeps
the reason it matched or not (`filter_reason` column), so you can always
answer "why didn't I get this one?".

Regex cheatsheet: `\b` = word boundary (`\bintern\b` won't match "International"),
`a|b` = either, `(s)?` = optional, `^...$` = the whole text.
When you change criteria, add rows to `tests/test_filters.py` for jobs you
must or must not see, and run `python -m pytest`.

## How the code is organised

| File | Job |
|---|---|
| `jobwatch/models.py` | `Job`: one shape for every ATS |
| `jobwatch/sources/*.py` | One adapter per ATS. `fetch` (network) is kept apart from `parse` (logic) |
| `jobwatch/filters.py` | Title and location rules, with a reason for every decision |
| `jobwatch/store.py` | SQLite: dedup memory + board health |
| `jobwatch/notify.py` | Telegram and console notifiers, message formatting |
| `jobwatch/watcher.py` | One cycle, plus the forever loop |
| `jobwatch/config.py` | Loads and validates `config.yaml` + `.env` |
| `tests/` | 26 tests. Parsers run against real saved responses in `tests/fixtures/` |

## The engineering decisions, and why

1. **APIs, not web pages.** JSON feeds change far less often than HTML, so there's less maintenance.
2. **Adapter pattern.** When an ATS changes, one file breaks, not the system.
3. **Seeding.** The first check of a board stores its jobs silently. This solves the "cold start" flood.
4. **Dedup by `uid`.** A job is alerted once, ever. Restarts are safe (idempotency).
5. **Alerts sent from the database.** If Telegram is down, alerts wait and go out next cycle (at-least-once delivery).
6. **Canary alerts.** A board that fails 3 times in a row, or suddenly shows 0 jobs, alerts *you* once, plus a "working again" note when it recovers.
7. **Unknown location → let it through.** Missing a job costs more than one extra alert.
8. **Safety valve.** At most 25 alerts per cycle; the rest arrive as one summary.
9. **Politeness.** About 1 request per board every 3 minutes, random jitter, retries that respect `Retry-After`, an honest User-Agent.
10. **Secrets.** Tokens live only in `.env` (git-ignored). Errors are logged without the URL that contains the token.

## Known limits (on purpose, for Phase 1)

- Filters look at title and location only. Reading the description (experience, batch year) is Phase 3, with an LLM.
- Workday shows "2 Locations" without saying which ones, so those jobs pass the location filter.
- Lever and Ashby send full descriptions, so big boards are heavier downloads. Use `every: 3` on boards you care less about.
- `posted X ago` uses the company's own timestamp. Re-listed jobs can look old even when they are new to us.

## Next phases

2. Move to a server (SSH, `systemd`), so it runs 24/7.
3. Read the description and score fit with an LLM; Claude tailors your resume and answers.
4. Assisted apply: autofill standard forms, you press submit.
5. Parse LinkedIn / Naukri / Indeed / Internshala alert emails into the same pipeline.
