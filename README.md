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
Settings: `SIGNAL_DB` (path of the database), `ANTHROPIC_API_KEY` (for the Reader), `LIMIT`, `READERS`.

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

## Not built yet
A server with a timer, readers for Workday and SuccessFactors job pages and for job sites that need a key, and sending approved people to lemlist.
