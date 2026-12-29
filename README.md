# Signal engine

Finds companies that are about to buy software work, and turns each one into a line with the reason, the person and the question to ask. It stands alone and does not use the old revenue tool.

## The path of one signal
1. **Searcher** (`agents/searcher.py`): takes the sources that are due, reads them, keeps what is new and matters. Uses no AI.
2. **Hand-over** (`store.sql`, table `finds`): the Searcher puts its finds here. The Matcher takes them from here. If one of them stops, nothing is lost.
3. **Matcher** (`agents/matcher.py`): decides which company it is, adds new companies, joins the same fact from two places, saves the signal.
4. **Reader** (`agents/reader_ai.py`): Claude Haiku, only for news where no company was found by rule. It must copy the exact words, or the answer is thrown away. Off without a key.
5. **Checker** (`agents/checker.py`): opens the links of the signals that came from the sheet, in small batches, and notes in the table `checks` whether the page still opens and names the company. It changes no signal and uses no AI.
6. **Enrich, person, score** (`engine/`): fills in the company, picks the person, gives 0 to 100 points and says why.
7. **Guard** (`agents/guard.py`, rules in `config/guard.json`): once a day it reads Pipedrive and lemlist and writes into `blocks` who must be left alone: clients, open deals, campaigns, answers, messages of the last 90 days, and everyone who asked us to stop. It can only read. When one service does not answer, nothing changes and the old check runs out after 7 days.
8. **Closer** (`agents/closer.py` with `engine/outreach.py`): one line per company in the table `outreach`: Ready, Tender, One step missing, Ask first, In lemlist, Wait or Not now. A company that was not checked in Pipedrive and lemlist in the last 7 days (`blocks_valid_days`) is never Ready.
9. **Decisions** (table `decisions`): what someone chose on the Outreach page. It counts only for the person who was shown. Nothing is sent.

## Run it
First time: `pip install -r requirements.txt`, then `python3 run.py seed` for the general sources, or put `signals.db` with the companies into `data/`.

`python3 run.py once` searches, matches, reads the unclear ones and matches again.
`python3 run.py status` shows what was read and found.
`python3 run.py check` opens the next links from the sheet.
`DASHBOARD_PASSWORD=... python3 serve.py` shows the website on http://localhost:10000.
Settings: `SIGNAL_DB` (path of the database), `DATABASE_URL` (Postgres, used in place of the file), `ANTHROPIC_API_KEY` and `READER_LIMIT` (for the Reader, 0 is off), `LIMIT`, `READERS`, `WORKERS`.

## Where the keys go
Never in Git, in a file that is shared, or in a chat. On the server the Anthropic key is typed into Render: open the cron job `signal-engine`, then Environment, and add `ANTHROPIC_API_KEY`. The database address is filled in by Render. The Guard needs `PIPEDRIVE_API_TOKEN` and `LEMLIST_API_KEY` in the same place. Neither service offers a key that can only read, so treat them like passwords. Copy the Pipedrive token that is there: making a new one stops everything that uses the old one. On a laptop they go into `.env`, which Git ignores.

## The server
It runs on Render, in The Codest workspace, since 29 December 2026. `render.yaml` holds the settings.
- `signal-engine-db`: its own Postgres database, closed to the internet. Only services in the same workspace reach it.
- `signal-engine`: runs `python run.py once` at 10 past every hour and reads only the sources that are due. New code goes live when someone presses Deploy.
- `signal-engine-site`: the website behind a password (`serve.py`). It only reads. The password is `DASHBOARD_PASSWORD` in its Environment. A new one logs everyone out.
- The Reader takes up to `READER_LIMIT` finds per run. 0 turns it off.

To start again with an empty database: `DATABASE_URL=... python3 run.py move` copies the SQLite file from a computer that reaches it. For a computer that does not, `tools/receive.py` takes the copy over HTTPS.

## When a source is read
The engine starts every hour and takes one batch, 400 sources at most, those that waited longest first (`batch` in `config/look_for.json`).
- Most sources have their turn once a day, web searches once a week, tenders twice a day (`every_hours` of the source).
- A company's own page that never gave a signal is read every 3 days (`quiet_hours`). When it gives one, it goes back to its own rhythm.
- Sites that allow few questions get a small share per batch (`per_run`). A source that fails waits longer each time.
- The Checker opens 150 links per run, 15 per site at most (`checker`).

## The website
One page per question, in `dashboard/`: Overview, Outreach, Searches, Signals, Patterns, Checks and How to. `base.html` is the frame, `engine/dashboard.py` counts, filters and cuts the lists, `serve.py` shows them behind the password. The numbers are counted again every 5 minutes.

## People and blocks
`people` comes from the lead database (tab LEADS) and from the people named in the signal table. `engine/import_sheets.py` keeps only those we could write to, and leaves out addresses marked invalid or "do not send". `blocks` is written by the Guard. The first copy of both was brought in with `tools/receive.py`: put the SHA-256 of a one-time token into `IMPORT_TOKEN_SHA256` of the service `signal-engine-import`, resume it, send the rows, suspend it again. The engine waits while it runs.

## What it can read
News feeds, news pages, Greenhouse, Ashby, Lever, SmartRecruiters, Teamtailor, Personio, Recruitee, Workable, the Swedish job feed, EU tenders (TED) and Find a Tender. A new kind of source is one function in `agents/readers.py`.
It follows robots.txt, waits between questions, and stops when a site says no. Sites that allow few questions get a small share per run (`per_run`).

## Change the rules, no code needed
- `config/look_for.json`: what to look for, in 7 languages, and what to ignore
- `config/scoring.json`: points and how fast a signal gets old
- `config/people.json`: who to write to
- `config/target.json`: countries, sectors and size

## Tests
`python3 -m unittest discover -s tests -t .`
With `TEST_DATABASE_URL` set they run on Postgres too. That database is emptied, so use one that is only for tests.

## Not built yet
Readers for Workday and SuccessFactors job pages and for job sites that need a key, finding people who are not in the lead database and sending approved people to lemlist.
