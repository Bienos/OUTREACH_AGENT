# Next steps, in this order

Works today: Searcher, Matcher, database (SQLite), company check, person choice, score, outreach lines, 46 tests. First full run on 29 December 2026: 5,322 sources, about 143,000 items, 303 useful signals.

## 1. The last link
`engine/outreach.py` can build an outreach line, but nothing in this repository calls it with fresh signals yet.
- Add tables `people`, `blocks` (clients, open deals, people who must not be contacted, companies already written to) and `outreach`.
- Add an import for the lead database, a sheet with companies and people. `engine/import_sheets.py` has the parts.
- Add `agents/closer.py`: takes new signals, picks the person, scores, writes one row per company into `outreach`.
- **Done when** `run.py once` ends with outreach rows, and a test shows one invented company going from a news item to Ready.

## 2. Database in Supabase
Ready in the code: `agents/store.py` speaks Postgres, `run.py move` copies the data, row level security is on. Still to do: the project itself.
- Move `store.sql` to Postgres. Keep SQLite for tests.
- Several workers may run at once: take finds with `for update skip locked`.
- Row level security on for every table. The server key stays on the server.
- Ask Pat before creating the project, and tell him the price.
- **Done when** the data from `data/signals.db` is in Supabase and `run.py once` works against it.

## 3. Server with a timer
Ready in the code: `render.yaml`, one run at a time. Still to do: the service itself, and telling Pat when a source stops.
- Search and match twice a day. Google News and Workable in small shares every hour (`per_run` in `config/look_for.json`).
- One run at a time. A run that dies is picked up by the next one.
- Tell Pat when a source that gave signals before stops working.
- Ask Pat before creating the service, and tell him the price.
- **Done when** it ran for 3 days by itself and the table `runs` shows it.

## 4. The Reader
- Needs an Anthropic key from Pat, set on the server only.
- Try it on 50 waiting finds first. Show Pat the answers and the cost before it runs on all.
- **Done when** at least 9 of 10 answers in that try are right.

## 5. More company pages
- Readers for Workday and SuccessFactors job pages, then npm and similar sites as a second reason, never as a reason alone (`engine/devsites.py`).
- Official job feeds that need a free key: Adzuna, Reed, NAV.

## 6. Screens
- Outreach list with the reason, the person, the question, and Approve, Later or Skip.
- Status of both agents: last run, sources read, finds waiting, sources that stopped. First version done: `run.py dashboard`. Still to do: a login, so that it can be on the server.
- A way to mark a signal right or wrong. Until then nobody has checked how often the Matcher is right.
- One page per company: signals over time, buying committee as a tree, campaign step.
- Design together with Pat, in The Codest's brand. Easy to use first.

## 7. lemlist
- Only people Pat approved. Check first: already in a campaign, written to in the last 90 days, open deal, block list.
- New leads go into a campaign that is not running. Pat starts it.
- A reply from one person stops the messages to everyone at that company.
- **Done when** 5 approved test people are in a paused campaign with the right texts.
