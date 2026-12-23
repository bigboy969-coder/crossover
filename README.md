# Crossover

Paste a betting booking code, choose the company it came from and the one you want it on,
and get back a rebuilt slip plus a new booking code for the target company.

**Users only ever get real codes.** Conversions go through ManageBetCodes / BetRelay (see
[Real code conversion](#real-code-conversion-betrelay-and-managebetcodes)), and Crossover only
offers companies that ManageBetCodes supports in the configured country, from its live
bookmaker list (`GET /api/converters`, cached for an hour). In Tanzania that is currently
**SportyBet, Betway and 1xBet** (ManageBetCodes' `_tz` keys), plus **betPawa, Helabet and
Betwinner** using ManageBetCodes' own keys (`betpawa`, `helabet`, `betwinner`). Those last three
are **not confirmed yet** with real Tanzanian codes; see [Testing status](#testing-status).
Melbet and Paripesa are deliberately left out. Every other company is hidden, and the backend
rejects unsupported pairs before calling any service. If the list can't be loaded, converting
is disabled ("Try again later").

There are no made-up codes or odds for users: Crossover practice codes (`SPB-…`, `BPW-…`) are
refused, slip editing (`/api/rebuild`) is off, and made-up fixtures aren't served.

**Demo mode (development only):** `CROSSOVER_DEMO_MODE=true` brings back the old behaviour with
Crossover's made-up companies, codes, matches and odds (`fake.py`, `fake_data.py`),
described under [Companies](#companies) below. It's off by default; never turn it on for users.

## What you need

- Python 3.11 (`python3.11 --version`)
- Node.js 20 or newer (`node --version`)

## 1. Backend (FastAPI, port 8000)

```bash
cd backend
python3.11 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --reload --port 8000
```

Check it works: open http://localhost:8000/api/companies, which should list 24 companies.
Interactive API docs: http://localhost:8000/docs

Run the tests (from `backend/`):

```bash
.venv/bin/pytest
```

## 2. Frontend (React + Vite, port 5173)

In a **second** terminal:

```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. Vite forwards every `/api/...` request to the backend on port 8000,
so the backend must be running too.

To try it from a phone on the same Wi-Fi, use the "Network" address Vite prints
(e.g. `http://192.168.1.20:5173`).

Production build: `npm run build` (output goes to `frontend/dist/`).

## Companies

All 24 are Tanzania-facing (`country: "TZ"`) and all are **demo** for now (codes are
Crossover-only). With an OddsPapi key, some of them use real odds; see below.

| id | Name | | id | Name |
|----|------|-|----|------|
| `betpawa` | betPawa | | `betsasa` | Betsasa |
| `sportybet` | SportyBet | | `betika` | Betika |
| `betway` | Betway | | `bikosport` | Biko Sport |
| `sportpesa` | SportPesa | | `meridianbet` | Meridianbet |
| `pmbet` | PMbet | | `pigabet` | Piga Bet |
| `helabet` | Helabet | | `thronebet` | Throne Bet |
| `fansport` | Fansport | | `parimatch` | Parimatch |
| `dbbet` | Db-bet | | `sokabet` | Soka Bet |
| `1xbet` | 1xBet | | `premierbet` | Premier Bet |
| `coldbet` | Coldbet | | `leonbet` | Leon Bet |
| `wasafibet` | Wasafibet | | `kingbet` | King Bet |
| `22bet` | 22bet * | | `melbet` | Melbet * |

\* 22bet and Melbet have no made-up demo data: they only work with real odds (an OddsPapi
key). Without a key they're listed, but converting to or from them says "not available yet".

The list lives in `backend/app/companies.py`. Each company has a **status**:

| Status | What it means |
|--------|---------------|
| `demo` | Crossover is **not connected** to this company. Its matches, odds and booking codes are invented (see `backend/app/adapters/fake_data.py`), so you can try the app safely. A code from the real company **won't** work, and a code Crossover gives you **won't** work on the real company. The app shows a "Demo" badge and a "Demo data — not connected to this company yet." banner. |
| `live` | A real adapter talks to the company's official API. No company is live yet. |
| `planned` | Listed, but there's no adapter yet. Converting to or from it gives a clear error. |

Crossover is not affiliated with any of these companies.

### How the demo companies differ

To make conversions realistic, each demo company mixes invented "styles":
- **Market names**: e.g. `1` / `18_2.5`, `MATCH_RESULT`, `FT1X2`, Swahili names like `MATOKEO`
  and `Nyumbani` / `Sare` / `Ugenini`, or codes like `M1` and `+2.5`. One style has no
  "both teams to score" market at all.
- **Team names**: "Man Utd" / "Manchester United" / "Man United" / "MAN UTD", and so on.
- **Gaps**: each company leaves out a match or two ("match not offered"), and some leave out
  one market on one match ("market not offered").
- **Kickoff times**: a few companies list a match 2–4 minutes early or late. It still matches,
  because the tolerance is 5 minutes.
- **Odds**: slightly different at every company.

The full setup is one table, `DEMO_SETUP`, in `fake_data.py`.

### Demo codes

Every demo company has two working codes (a 3-pick slip and a long slip). They're shown as
"Try a demo code" buttons under the code box, and listed by `GET /api/companies`.
Each also has one expired code, which shows the "expired" error.

Things to try:
- `BPW-M3ZCWE` from betPawa to Betsasa: Betsasa doesn't list Man Utd v Liverpool, so one pick
  comes back "Match not offered".
- `BPW-73ZWAL` from betPawa to Betway: Betway has no "both teams to score" market, so those
  picks come back "Market not offered".
- `BPW-M3ZCWE` from betPawa to SportyBet: SportyBet lists Man Utd v Liverpool 3 minutes later,
  and it still matches.
- `BPW-3W8945` from betPawa to anywhere: an expired code.

## How it fits together

```
backend/app/
  picks.py            Pick (the standard format), markets, errors, total_odds
  teams.py            team-name normalizing + default alias table
  matcher.py          "is this the same match?" (same teams, kickoff within N minutes)
  convert.py          the conversion flow: read_code -> find_pick each -> build_code
  companies.py        the company registry: id, display_name, country, status
  adapters/__init__.py   builds one adapter per company, based on its status
  adapters/base.py    the Adapter contract: read_code, find_pick, build_code
  adapters/fake.py    a configurable demo company
  adapters/fake_data.py  the made-up fixtures, odds and per-company quirks
  db.py               tables: team_aliases, unmatched_picks
  main.py             the API endpoints
frontend/src/
  App.tsx             page layout, form state
  components/         ConvertForm, CompanyPicker (searchable), Result, PickCard,
                      CopyButton, ThemeToggle, Footer
  api.ts              calls to the backend
```

### API

- `GET /api/companies`: every company, as
  `{"id", "display_name", "country", "status", "demo_codes"}`
- `POST /api/convert` with `{"code": "BPW-M3ZCWE", "source": "betpawa", "target": "betsasa"}`
  returns matched picks, unmatched picks (each with a reason: `match_not_offered` or
  `market_not_offered`), old and new total odds, and the new code.
  Errors: 404 unknown code, 410 expired code, 400 same company, unknown company id
  (`Unknown betting company "xyz".`) or a company that isn't available yet.
- `POST /api/rebuild` with `{"target": "...", "picks": [...]}`: a new code after the user
  removes picks. The backend re-checks every pick and uses its own odds, never the browser's.

### Adding a real company later

1. Create `backend/app/adapters/<company>.py` with a class that subclasses `Adapter` and
   implements `read_code`, `find_pick` and `build_code` using that company's official API
   (only with the company's permission).
   Use `matcher.find_match` for the matching so the kickoff tolerance and aliases still apply.
2. Add it to `LIVE_ADAPTERS` in `backend/app/adapters/__init__.py`.
3. Change that company's status to `"live"` in `backend/app/companies.py`.

Nothing else changes: not the convert flow, the API or the frontend. The Demo badge and banner
disappear for that company on their own.

### Growing the alias table

Every pick that can't be moved is saved in the `unmatched_picks` table. To find team names
that need an alias:

```bash
cd backend
sqlite3 crossover.db "select home, away, reason, count(*) from unmatched_picks group by 1,2,3 order by 4 desc;"
```

Then add a row to `team_aliases`, for example:

```bash
sqlite3 crossover.db "insert into team_aliases (alias, canonical) values ('man u', 'manchester united');"
```

Aliases are stored lowercased with no dots or accents (see `normalize()` in `teams.py`).

## Real odds (OddsPapi)

Crossover can use **real pre-match soccer odds** from [OddsPapi](https://oddspapi.io) instead
of made-up ones. Without a key (the default), nothing changes: every company stays demo.

**Turn it on:** put your key in `backend/.env` (never in code or git):

```
CROSSOVER_ODDSPAPI_KEY=your-key-here
```

and restart the backend. The companies that have an OddsPapi bookmaker then use real odds:

| Company | OddsPapi bookmaker slugs tried (first that works is kept) |
|---------|------------------------------------------------------------|
| betPawa | `betpawa.cm` |
| 1xBet | `1xbet` |
| Betway | `betway` |
| Betika | `betika` |
| 22bet | `22bet` |
| Melbet | `melbet` |

Every slug in the list returned real fixtures (checked 26 Nov 2026). At startup Crossover
also asks OddsPapi which bookmakers your plan includes (`/v4/account`, which doesn't use
quota) and only uses those. Every other company stays demo.

Removed because they had no fixtures: `sportybet` (on the free plan, but nothing in the
configured leagues), and `betpawa.tz`, `betpawa`, `meridianbet`, `premierbet`,
`parimatch`, `linebet` (not on the free plan). No other Crossover company has a slug on
the free plan.

(`mozzartbet` is mapped too and has real fixtures, but isn't a Crossover company yet;
add it to `companies.py` to use it.) The mapping lives in
`BOOKMAKER_SLUGS` in `backend/app/oddspapi.py`. `GET /api/companies` shows
`"has_real_odds": true` for these.

**What "real odds" means here:** when you convert a slip *to* one of these companies,
Crossover looks for the same match in OddsPapi's real fixtures and uses that bookmaker's
real price. **Booking codes are still Crossover-only:** Crossover can't read a real
SportyBet code, and the code it gives you doesn't work on SportyBet's site. These companies
also have no demo codes, so a real-odds company can only be the "from" side for a code
Crossover made for it.

Demo slips use made-up matches, so converting a demo slip to a real-odds company usually
returns "Match not offered", unless a demo match happens to be in the real feed.

**Leagues:** `CROSSOVER_ODDSPAPI_TOURNAMENT_IDS` (default `17`, max 5). To list soccer
leagues and their IDs (this costs 1 request):
`https://api.oddspapi.io/v4/tournaments?sportId=10&apiKey=YOUR_KEY`

**Quota (free plan: 250 requests a month):**
- Each company's odds are refreshed at most once per `CROSSOVER_ODDSPAPI_CACHE_TTL`
  (default 300 seconds) = 1 request.
- Team names (1 request per league, every ~6 hours) and the market list (about once a day)
  are shared by all companies.
- Crossover counts requests in the database and stops at
  `CROSSOVER_ODDSPAPI_MONTHLY_REQUEST_LIMIT` (default 250). After that it reuses the last
  odds it has, or says "Real odds are unavailable right now".
- See your plan, bookmakers and usage for free (doesn't count toward the quota):
  `https://api.oddspapi.io/v4/account?apiKey=YOUR_KEY`

**See the odds Crossover gets:** `GET /api/fixtures/{company_id}`, e.g.
http://localhost:8000/api/fixtures/sportybet. It returns
`{"bookmaker", "source": "oddspapi" | "demo", "fixtures": [...]}`. For demo companies it
lists the made-up fixtures. Every call to it for a real-odds company may use quota once the
cache is older than the TTL.

If OddsPapi is down or the key is wrong, conversions to these companies return a clear
503 error ("Real odds are unavailable right now. …") instead of pretending the picks
aren't offered.

## Real code conversion (BetRelay and ManageBetCodes)

With an API key, Crossover converts **real** booking codes through two services' official
APIs: [BetRelay](https://betrelay.com.ng/api-docs) and
[ManageBetCodes](https://managebetcodes.app/docs). Put the keys in `backend/.env`:

```
CROSSOVER_BETRELAY_API_KEY=br_live_...
CROSSOVER_MBC_API_KEY=mbc_live_...
CROSSOVER_CONVERSION_BACKEND=betrelay   # try first: betrelay | managebetcodes | fake
CROSSOVER_CONVERSION_COUNTRY=tz         # tz | ng | ke | gh
```

**How a conversion is chosen:**
1. A code Crossover made itself (demo or real-odds companies) is converted by Crossover, as
   before. No outside calls, so no quota is used.
2. Any other code is treated as a real code: the first service is tried, then the other.
3. If both fail, the user sees each service's reason. Crossover can't convert a real code
   it can't read.

**Which companies (Tanzania, `tz`):**

| Service | Companies |
|---|---|
| BetRelay | SportyBet, 1xBet |
| ManageBetCodes | SportyBet, 1xBet (`onexbet_tz`), Betway (`betway_tz`) |

Other countries have more, e.g. in `ng` also 22bet, betPawa and Melbet. A code only works on its
own country's site. The slug tables are `BETRELAY_SLUGS`/`BETRELAY_COUNTRIES` in
`betrelay_adapter.py` and `MBC_SLUGS` in `mbc_adapter.py`.

**Status:** a company shows as **live** when it has real odds (OddsPapi) *and* a configured
service converts its codes. Then the app shows no Demo/Real Odds badge. Without keys, nothing
changes.

**Limits:** BetRelay's free plan allows 5 conversions a day (5 a minute); ManageBetCodes
charges 2 credits per conversion (5 free credits in total). Per-minute rate limits are
retried briefly; daily or credit limits are reported straight away.

Neither service has been tried with a real key yet: both were built from their public docs
(26 Nov 2026) and tested against fake responses in `tests/test_real_codes.py`.

## Protecting the paid services

Every conversion through BetRelay or ManageBetCodes costs quota or credits, and
`POST /api/convert` needs no login, so the backend limits it:

| Protection | Default | Setting |
|---|---|---|
| Per visitor | 3 conversions/minute, 20/hour | `CROSSOVER_CONVERSION_LIMIT_PER_MINUTE`, `..._PER_HOUR` |
| BetRelay caps | 5 successful conversions/day, 50/month | `CROSSOVER_BETRELAY_DAILY_CAP`, `..._MONTHLY_CAP` |
| ManageBetCodes caps | 2/day, 2/month (= the 5 free credits); **20/day, 200/month on Render** (`render.yaml`) | `CROSSOVER_MBC_DAILY_CAP`, `..._MONTHLY_CAP` |
| Success-only cache | 10 minutes | `CROSSOVER_CONVERSION_CACHE_TTL` |

- **Per visitor:** only requests that would reach a paid service count. Refused pairs, practice
  codes and cache hits are free. Over the limit: HTTP 429 with `Retry-After`. Kept in memory (one
  server process). Visitors are told apart by IP address: IPv6 addresses are grouped by their /64
  network (one connection usually has a whole /64), and behind proxies only the address added by
  your own proxy is trusted.
- **Caps:** a slot is reserved in the database *before* calling a service (one atomic update, so
  parallel requests can't overshoot). It's given back only when the service definitely didn't
  charge: the connection was never made, or it explicitly refused (a 4xx answer). Timeouts,
  server errors and unreadable answers keep the slot counted, in case the service charged.
  Giving a slot back undoes exactly the day and month it was taken from.
  Days and months are in UTC. A capped service is skipped (the next one is tried); if all are
  capped, users see "Conversions are paused… Try again later." (HTTP 503).
- **Cache:** exactly the same code (letter case included) for the same pair within 10 minutes
  is answered from memory, without calling anyone. Failures are never cached. ManageBetCodes also gets a duplicate-request key built
  from the pair, the code and a 10-minute window, so a repeated request isn't billed twice.
- Raise the caps in `backend/.env` when you buy more credits or a higher plan.

OddsPapi has its own monthly cap (`CROSSOVER_ODDSPAPI_MONTHLY_REQUEST_LIMIT`). A failed refresh is
remembered and only retried after 1 minute, doubling up to 30 minutes, so an outage doesn't burn
the month's requests; league batches that worked are kept, and out-of-date odds are used meanwhile.

## Deploying to Render (free plan)

`render.yaml` sets up everything as a Render **Blueprint**: a free Postgres database
(`crossover-db`), the API (`crossover-api`, FastAPI) and the website (`crossover-web`, static
React build), all in Frankfurt except the static site, which Render serves from its CDN.

1. Push this repo to GitHub (already done), then in Render: **New > Blueprint**, pick the repo.
2. Render asks for the secret values (they're `sync: false`, never stored in git):
   `CROSSOVER_MBC_API_KEY`, `CROSSOVER_BETRELAY_API_KEY`, and optionally `CROSSOVER_ODDSPAPI_KEY`.
3. Wait for all three to deploy, then open the `crossover-web` URL.

What `render.yaml` configures:
- **Postgres for the caps and cache.** `DATABASE_URL` comes from the database; the usage caps,
  usage counters and the conversion cache are stored there, so restarts and redeploys don't reset
  them. `CROSSOVER_REQUIRE_PERSISTENT_DATABASE=true` makes the API refuse to start without it.
- **Normal mode:** `CROSSOVER_DEMO_MODE=false`, `CROSSOVER_CONVERSION_BACKEND=managebetcodes`
  (BetRelay is the fallback), Tanzania, the caps and per-visitor limits.
- **API URL and allowed origins:** the website gets the API's address as `VITE_API_BASE_URL` (at
  build time), and the API only accepts browser calls from the website's address
  (`CROSSOVER_CORS_ORIGINS`). Both are filled in from Render's service URLs; both also accept a
  bare host like `crossover-api.onrender.com`. If you add a custom domain, update them in the
  Render Dashboard (and redeploy the website after changing `VITE_API_BASE_URL`).
- **Database closed to the internet:** `ipAllowList: []` blocks every outside connection; the API
  connects over Render's private network (same region).
- **Visitor addresses:** uvicorn runs with `--no-proxy-headers` and
  `CROSSOVER_TRUSTED_PROXY_COUNT=1`, so only the right-most `X-Forwarded-For` address (added by
  Render's proxy) is trusted and visitors can't fake theirs. Render doesn't document how many
  proxies add addresses, so **check it once after the first deploy:**
  1. In the API's Environment settings, set `CROSSOVER_LOG_FORWARDED_FOR=true` (Render restarts it).
  2. Open the website, then look in the API's Logs for `Forwarded-for check: … -> visitor=…`.
  3. If `visitor=` shows your own public IP, the setting is right. If it shows a Render or
     Cloudflare address instead, tell me the logged chain and we'll adjust the count.
  4. Set `CROSSOVER_LOG_FORWARDED_FOR` back to `false` (it logs IP addresses).

**Free plan limits to know about** (Render docs, December 2026):
- **The free Postgres expires 30 days after it's created.** You then have 14 days to upgrade;
  after that Render deletes it, with all usage counts and cached conversions, and free Postgres has
  no backups. Upgrade the database (or create a new one and update `DATABASE_URL`) before then.
  Only one free Postgres per Render workspace.
- The free API **sleeps after 15 minutes without traffic** and takes about a minute to wake. The
  website waits up to 90 seconds for the first answer and says it may be waking up.
- The per-visitor limit is kept in memory, so a restart or sleep resets it (it only ever loosens
  briefly). The caps are in Postgres and are not affected.

**Elsewhere:** any host works if `DATABASE_URL` (or `CROSSOVER_DATABASE_URL`) points at Postgres
(`postgres://…` or `postgresql://…`) or at a SQLite file on a persistent disk
(`sqlite:////data/crossover.db`). Set `CROSSOVER_TRUSTED_PROXY_COUNT` to the number of proxies in
front of the app.

**Testing on real Postgres:** `backend/tests/test_postgres.py` runs the caps and cache tests on a
real Postgres when `CROSSOVER_TEST_POSTGRES_URL` is set (it creates and drops its own tables, so use
a throwaway database).

## Testing status

Last updated: 22 December 2026.

| Company | ManageBetCodes key | Real Tanzanian code converted? |
|---|---|---|
| SportyBet | `sportybet_tz` | Not yet |
| 1xBet | `onexbet_tz` | Not yet |
| Betway | `betway_tz` | Not yet |
| betPawa | `betpawa` | Not yet (key points at the Nigerian site, `betpawa-ng`) |
| Helabet | `helabet` | Not yet (key points at `helabet.ng`) |
| Betwinner | `betwinner` | Not yet (key points at `betwinner.ng`) |

**No real conversion has been run for any of them yet.** The first three use ManageBetCodes'
Tanzania-specific keys, so they're the most likely to work. betPawa, Helabet and Betwinner use
general keys that point at Nigerian sites, so a Tanzanian code may be refused or give a code that
doesn't work on the Tanzanian site.

All six show as plain "Supported" in the app for now: the "Not yet tested" label is switched
off (`MBC_UNTESTED` in `backend/app/adapters/mbc_adapter.py` is empty) while a real-world test
is done.

**Test checklist** (each conversion uses 2 ManageBetCodes credits, unless BetRelay handles it):
1. On the Tanzanian site of the "from" bookmaker, add 2–3 matches that haven't started to the
   betslip and tap "Book Bet" to get a booking code.
2. In Crossover, paste the code, choose that bookmaker as "From" and another as "To", and tap
   Convert.
3. Open the new code on the "To" bookmaker's **Tanzanian** site and check:
   - the code loads at all,
   - the same matches and picks are there,
   - and whether Crossover said any picks were left out.
4. Note for each try: from → to, the original code, the new code, and what happened (worked /
   error message / wrong or missing picks).

**After the test:**
- Everything works for a company: change "Not yet" to the date in the table above.
- A company fails: either show "Not yet tested" again by adding it to `MBC_UNTESTED`, e.g.
  `{"tz": {"betpawa"}}`, or hide it by removing it from `MBC_SLUGS["tz"]`. Then restart the
  backend.

## SportyBet real codes (switched off)

`backend/app/adapters/sportybet_adapter.py` can read and create **real** SportyBet booking
codes, through the endpoints SportyBet's own website uses:

| What | Endpoint |
|------|----------|
| Read a code | `GET /api/{region}/orders/share/{code}` |
| Create a code | `POST /api/{region}/orders/share` with `{"selections": [{"eventId", "marketId", "outcomeId", "specifier"?}]}` |
| Find matches (to create codes) | `GET /api/{region}/factsCenter/pcEvents` (**unverified**) |

**It is OFF by default** (`CROSSOVER_SPORTYBET_ENABLED=false`), and SportyBet stays on demo
data. These endpoints aren't a documented public API, and using them may break SportyBet's
terms of use. **Only switch it on with SportyBet's permission.**

It has only been tested against a fake SportyBet in `tests/test_sportybet.py`, never against
the real site. Before switching it on:
1. Check the real response shapes of all three endpoints against the adapter. The events
   endpoint and its parameters are a guess.
2. Only match result (`1`: outcomes 1/2/3) and over/under 2.5 (`18`, `total=2.5`: 12/13) are
   mapped. Codes with other markets are refused instead of guessed, because a wrong ID would
   put the wrong bet on a user's slip. BTTS shows as "market not offered" for SportyBet.
3. Then set `CROSSOVER_SPORTYBET_ENABLED=true` (and `CROSSOVER_SPORTYBET_REGIONS=tz` or
   `tz,ng`), restart, and test with a real code. Change SportyBet's status to `"live"` in
   `companies.py` only once that works. The frontend then drops the "Real Odds" badge and
   "codes can't be read yet" note for it.

Errors it handles: network failures and timeouts (503), rate limiting (429: waits once if
asked, then 503), expired codes (410), picks that started or were suspended (410, listing
them), unsupported markets (422), and picks suspended while creating a code (409).

## Settings

All optional. Copy `backend/.env.example` to `backend/.env` to change the database location,
the kickoff tolerance (default 5 minutes), allowed web origins, or the OddsPapi settings above. Never commit `.env` files.

## Rules this app follows

No predictions, ratings or claims about winning. No real money, payments or accounts.
18+ only. Crossover is not a betting company and does not accept bets.
