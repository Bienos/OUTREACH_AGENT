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
- Follow robots.txt. When a site says no or slow down, stop there. Don't look for a way around it. One exception, only for logos: a store of files without any robots.txt, when the company's own page names the picture there (`stores_without_rules` in `config/logos.json`). Pat allowed it on 30 December 2026.
- The engine may approve people at Ready companies, and texts in which no check found anything, by itself. Pat chose this on 30 December 2026. The limits are in `config/approve.json`. A Skip, a Later, a change or a take-back by a person always wins.
- Nobody goes into lemlist or to Linked Helper without Pat's click. Approved emails wait until he presses Send (`wait_for_click` in `config/lemlist.json`). Don't switch this off without asking him.
- The code may add a person to a campaign that is a draft, paused or running. Pat allowed running on 30 December 2026. Pat starts every campaign: the code never starts, pauses or changes one, and auto-launch stays off there.
- Send also launches people in lemlist (`send_launches` in `config/lemlist.json`). Pat allowed it on 30 December 2026. Only the people he sent with that button (table `launches`), one by one, only while the campaign runs, and only when the texts in lemlist are the ones he sent. Nobody else is ever launched by the code.
- One thing may go out through lemlist from the website: a reply to somebody who wrote to us (`agents/replier.py`). Pat asked for it on 30 December 2026. It needs his Send now under the finished email, each time. The AI only drafts. Nothing sends a reply by itself.
- All countries in `config/target.json` count. None is parked.
- One signal is enough to write to a company.

## How to work
- Words, points and limits go into `config/`, not into code.
- Run `python3 -m unittest discover -s tests -t .` before each commit. Add a test for each bug.
- Small commits on a branch, then a pull request. Plain English in code, commits and texts on the screen.
- Stop and ask Pat before anything that costs money, needs a key, or writes to lemlist, Pipedrive, Gmail or his Google Sheets.
