# Signal engine

Finds companies that are about to buy software work, and turns each one into a line with the reason, the person and the question to ask. It stands alone and does not use the old revenue tool.

## The path of one signal
1. **Searcher** (`agents/searcher.py`): takes the sources that are due, reads them, keeps what is new and matters. Uses no AI.
2. **Hand-over** (`store.sql`, table `finds`): the Searcher puts its finds here. The Matcher takes them from here. If one of them stops, nothing is lost.
3. **Matcher** (`agents/matcher.py`): decides which company it is, adds new companies, joins the same fact from two places, saves the signal.
4. **Reader** (`agents/reader_ai.py`): Claude Haiku, only for news where no company was found by rule. It must copy the exact words, or the answer is thrown away. Off without a key.
5. **Enrich, person, score** (`engine/`): fills in the company, picks the person, gives 0 to 100 points and says why.
6. **Outreach line** (`engine/outreach.py`): Ready, Tender, One step missing, Ask first, In lemlist, Wait or Not now.

## Run it
First time: `pip install -r requirements.txt`, then `python3 run.py seed` for the general sources, or put `signals.db` with the companies into `data/`.

`python3 run.py once` searches, matches, reads the unclear ones and matches again.
`python3 run.py status` shows what was read and found.
`python3 run.py dashboard` writes `data/dashboard.html`: how far everything has come, what to trust, what to check first, and all signals. Open it in a browser. It holds company data, so it stays out of Git.
Settings: `SIGNAL_DB` (path of the database), `DATABASE_URL` (Postgres, used in place of the file), `ANTHROPIC_API_KEY` and `READER_LIMIT` (for the Reader, 0 is off), `LIMIT`, `READERS`, `WORKERS`.

## Where the keys go
Never in Git, in a file that is shared, or in a chat. On the server the Anthropic key is typed into Render: open the cron job `signal-engine`, then Environment, and add `ANTHROPIC_API_KEY`. The database address is filled in by Render. On a laptop both go into `.env`, which Git ignores.

## The server
It runs on Render, in The Codest workspace, since 29 December 2026. `render.yaml` holds the settings.
- `signal-engine-db`: its own Postgres database, closed to the internet. Only services in the same workspace reach it.
- `signal-engine`: runs `python run.py once` at 10 past every hour and reads only the sources that are due. New code goes live when someone presses Deploy.
- `signal-engine-site`: the dashboard behind a password (`serve.py`). It only reads. The password is `DASHBOARD_PASSWORD` in its Environment. A new one logs everyone out.
- The Reader takes up to `READER_LIMIT` finds per run. 0 turns it off.

To start again with an empty database: `DATABASE_URL=... python3 run.py move` copies the SQLite file from a computer that reaches it. For a computer that does not, `tools/receive.py` takes the copy over HTTPS.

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
Readers for Workday and SuccessFactors job pages and for job sites that need a key, and sending approved people to lemlist.
