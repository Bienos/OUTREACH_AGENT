# Next steps, in this order

Works today: Searcher, Matcher, database (SQLite), company check, person choice, score, outreach lines, 46 tests. First full run on 29 December 2026: 5,322 sources, about 143,000 items, 303 useful signals.

## 1. The last link: built
The Closer picks the person and writes the lines, the Outreach page takes the decisions, and a test shows one invented company going from a news item to Ready. Still to do:
- The daily check of Pipedrive and lemlist is built (`agents/guard.py`) and runs with lemlist alone. Pat chose that this is enough to stay Ready, so new clients and deals in Pipedrive are not seen: look there before approving. To add Pipedrive: put `PIPEDRIVE_API_TOKEN` into Render and set `pipedrive` to true in `config/guard.json`.
- Find people for companies without a contact. Ask Pat first, it costs money.
- Fill in size, sector and website of new companies.

## 2. Own database: done
Postgres on Render, not Supabase: the free Supabase plan was already full, and here it stands next to the engine. All rows were copied and counted on 29 December 2026.

## 3. Server with a timer: running, still to be watched
- Runs every hour and reads only what is due. One run at a time. A run that dies is picked up by the next one.
- Still to do: tell Pat when a source that gave signals before stops working.
- **Done when** it ran for 3 days by itself and the table `runs` shows it.
- Look at the first days of the Checker: how many links from the sheet are gone or do not name the company.

## 4. The Reader
- On since 29 December 2026. Pat added the key and chose to start without a trial.
- Still to do: check a part of its answers by hand. **Done when** at least 9 of 10 are right.

## 5. More company pages
- Readers for Workday and SuccessFactors job pages, then npm and similar sites as a second reason, never as a reason alone (`engine/devsites.py`).
- Official job feeds that need a free key: Adzuna, Reed, NAV.

## 6. Screens
- Outreach list with the reason, the person, the question, and Approve, Later or Skip.
- Status of both agents: last run, sources read, finds waiting, sources that stopped. Done: `serve.py`, behind one password. Later: one login per person.
- Done: Right, Wrong company and Not a real reason on every signal in the company pages. The dashboard counts them.
- Done: separate pages, all signals from the sheet and the engine in one list, the plan of the next batches, patterns over time and a how-to.
- Done: the list of companies and one page per company, on the website behind the same password. Still to do: the campaign step.
- Design together with Pat, in The Codest's brand. Easy to use first.

## 7. lemlist
- Only people Pat approved. Check first: already in a campaign, written to in the last 90 days, open deal, block list.
- New leads go into a campaign that is not running. Pat starts it.
- A reply from one person stops the messages to everyone at that company.
- **Done when** 5 approved test people are in a paused campaign with the right texts.
