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
Never in Git, in a file that is shared, or in a chat. On the server they are typed into Render: open the service `signal-engine`, then Environment. The two secrets are `DATABASE_URL` and `ANTHROPIC_API_KEY`. On a laptop they go into `.env`, which Git ignores.

## Put it on the server
1. Make an empty Supabase project of its own, in Frankfurt. Copy the Session pooler address from Connect.
2. `DATABASE_URL=... python3 run.py move` copies `data/signals.db` and counts both sides. It stops when the new database is not empty.
3. In Render: New, Blueprint, this repository. `render.yaml` holds the settings, and Render asks for the two secrets.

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
