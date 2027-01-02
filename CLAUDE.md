# Signal engine: rules for Claude Code

Read `README.md` first, then `docs/NEXT_STEPS.md`. Work on one step at a time, in that order.

## What this is
A tool for The Codest, a software company. It finds companies that are about to buy software work and turns each one into a line with the reason, the person and the question to ask. The goal is a booked meeting. It is a separate tool. Don't connect it to the old sales intelligence app and don't change that app.

## Rules that must not break
- Never commit company data, people, messages, database files or keys. They live in `data/` and in the database. Test data uses invented names.
- Two agents stay apart. The Searcher only finds. The Matcher only decides which company it is. They talk through the table `finds` and nothing else.
- Rules first, AI second. The Searcher uses no AI. The Reader gets only what the rules could not solve, and its proof must be copied from the text.
- Unknown stays unknown. Never guess a date, a person, an email address or a number of people.
- Every signal keeps its link, its exact words and how it was matched.
- Follow robots.txt. When a site says no or slow down, stop there. Don't look for a way around it. Two exceptions. The news search of Google is read as a feed although its robots.txt says no (`read_anyway` in `config/look_for.json`), but its articles are not opened there. Pat allowed it on 1 January 2027. And only for logos: a store of files without any robots.txt, when the company's own page names the picture there (`stores_without_rules` in `config/logos.json`). Pat allowed it on 30 December 2026. A refused photo of a person is a no to that photo only and never stops the others (`agents/faces.py`). Pat chose this on 1 January 2027.
- The engine may approve people at Ready companies, and texts in which no check found something serious, by itself. Pat chose this on 30 December 2026, and on 31 December 2026 that style, a thin reason or a small scene hold nothing back. Serious is what may be false: a claim about us or a fact about them that nothing proves, a name or number that is not in the facts (`hold` in `config/approve.json`). The limits are in `config/approve.json`. A Skip, a Later, a change or a take-back by a person always wins.
- Nothing goes into lemlist by itself, only when Pat presses Send. Beside it is a file, for another tool or to import people himself. Pat chose both on 1 January 2027. `by_hand` in `config/lemlist.json` takes the buttons away.
- Nobody goes into lemlist or to Linked Helper without Pat's click. Approved emails wait until he presses Send (`wait_for_click` in `config/lemlist.json`). Don't switch this off without asking him.
- The code may add a person to a campaign that is a draft, paused or running. Pat allowed running on 30 December 2026. Pat starts every campaign: the code never starts, pauses, changes or deletes one, and auto-launch stays off there.
- The button Put into lemlist makes a new draft there with exactly the steps of the page, emails and LinkedIn (`agents/pusher.py`). Pat asked for it on 31 December 2026. Only his click does it. It only ever makes new drafts. When steps change, the next click makes another draft.
- Send also launches people in lemlist (`send_launches` in `config/lemlist.json`). Pat allowed it on 30 December 2026. Only the people he sent with that button (table `launches`), one by one, only while the campaign runs, and only when the texts in lemlist are the ones he sent. Nobody else is ever launched by the code.
- People who are Ready go to Clay for their email address by themselves (`agents/clay.py`). Pat asked for it on 31 December 2026. It costs credits, so the limits in `config/clay.json` stay, nobody goes twice, and more people a day need his yes.
- People who are Ready and have no address are looked for with treg by themselves (`agents/treg.py`). Pat asked for it on 1 January 2027. It costs money, so the limits in `config/treg.json` stay, nobody goes twice, and more people a day or more money need his yes. One account at treg, never several for the free credit.
- One thing may go out through lemlist from the website: a reply to somebody who wrote to us (`agents/replier.py`). Pat asked for it on 30 December 2026. It needs his Send now under the finished email, each time. The AI only drafts. Nothing sends a reply by itself.
- All countries in `config/target.json` count. None is parked. Those in `regions` with the right sector and size are the main group and get the highest score. A company anywhere else in Europe, or smaller, or in another sector, is a lead too when it has a signal, with fewer points. Pat chose this on 31 December 2026.
- A company from the United States counts as well when it has an office in one of our main countries (`outside` in `config/target.json`). Foreign companies that stand in our database with the country of their office stay there. Pat chose this on 2 January 2027.
- The job title, the company and the month in which a job started may come from a profile into a text (`agents/chiefs.py`). Pat allowed this on 2 January 2027. What people write about themselves never goes into a message or to the AI.
- A source that does not let programs in is no reason to drop a signal (`unseen_days` in `config/scoring.json`). Pat chose this on 1 January 2027. Messages says that nobody opened it. A page that we opened and that does not name the company still holds the company back.
- Tenders of public institutions are left out, companies that a state or town owns stay (`public_bodies` in `config/target.json`). Pat chose this on 1 January 2027.
- One signal is enough to write to a company.

## How to work
- Words, points and limits go into `config/`, not into code.
- Run `python3 -m unittest discover -s tests -t .` before each commit. Add a test for each bug.
- Small commits on a branch, then a pull request. Plain English in code, commits and texts on the screen.
- Stop and ask Pat before anything that costs money, needs a key, or writes to lemlist, Pipedrive, Gmail or his Google Sheets.
