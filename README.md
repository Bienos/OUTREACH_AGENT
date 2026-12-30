# Signal engine

Finds companies that are about to buy software work, and turns each one into a line with the reason, the person and the question to ask. It stands alone and does not use the old revenue tool.

## The path of one signal
1. **Searcher** (`agents/searcher.py`): takes the sources that are due, reads them, keeps what is new and matters. Uses no AI.
2. **Hand-over** (`store.sql`, table `finds`): the Searcher puts its finds here. The Matcher takes them from here. If one of them stops, nothing is lost.
3. **Matcher** (`agents/matcher.py`): decides which company it is, adds new companies, joins the same fact from two places, saves the signal.
4. **Reader** (`agents/reader_ai.py`): Claude Haiku, only for news where no company was found by rule. It must copy the exact words, or the answer is thrown away. Off without a key.
   **Scout** (`agents/scout.py`, `config/scout.json`): searches the open web with Claude Haiku in every run, one region, topic and group of sectors at a time. Claude only says where to look. The engine opens each page itself, follows robots.txt, and keeps a find only when the page names the company, holds the exact words, is fresh and is not about an attack. No person has to confirm it. It also looks up the size, website and sector of new companies, each value with the words that prove it. `SCOUT_BUDGET` is the most US dollars a month for both, spread over the month, 0 is off.
   Another door into the same table: rows of the tab New finds, brought by `tools/send_finds.py` (`POST /finds`, `agents/inbox.py`, rules in `config/finds.json`). `inbox.confirm` opens the page of each one and looks for the company and the exact words, and only then it counts. The door stays shut without `FINDS_TOKEN_SHA256`.
5. **Checker** (`agents/checker.py`): opens the links of the signals that came from the sheet, in small batches, companies that wait for their link first, and notes in the table `checks` whether the page still opens and names the company. A page on the company's own website counts when it also holds the fact. A company that the engine found in a headline is cleared only when the page gives its full name and leads to its own website. A headline with two companies always waits for a person. The log line `Links` says what it saw for those that still wait. It uses no AI. New signals that hold only a headline get the text of their page too, and its date when they have none (`stories`, `thin` and `story` in `config/look_for.json`).
6. **Enrich, person, score** (`engine/`): fills in the company (`engine/facts.py` reads size, website and sector of new companies from the saved texts, with the words that prove it), picks the person, gives 0 to 100 points and says why.
7. **Guard** (`agents/guard.py`, rules in `config/guard.json`): once a day it reads Pipedrive and lemlist and writes into `contacts` and `blocks` who must be left alone: clients, open deals, campaigns, answers, messages of the last 90 days, and everyone who asked us to stop. It can only read. Pipedrive is switched off in `config/guard.json` (`pipedrive`): the clients and open deals of the first check stay, new ones are not seen. When one service does not answer, nothing changes and the old check runs out after 7 days.
8. **Closer** (`agents/closer.py`, the work is in `engine/company.py` and `engine/outreach.py`): one line per company in the table `outreach`: Ready, Tender, One step missing, Ask first, In lemlist, Wait or Not now. A company that was not checked in Pipedrive and lemlist in the last 7 days (`blocks_valid_days`) is never Ready.
9. **Decisions** (tables `decisions` and `ways`): what someone chose on the Outreach page: approve, later or skip, and email, LinkedIn or both. It counts only for the person who was shown. Nothing is sent.
10. **Writer** (`agents/writer.py`, rules in `config/messages.json`): for every person approved on the Outreach page it writes the texts for the chosen way: five emails, a LinkedIn message for after they accept, and a call line. The LinkedIn invitation goes out without a note. The signal gives the reason, the position gives the angle, and `plays` in `config/messages.json` says how Pat writes about each kind of reason, taken from his lemlist campaigns. Purchasing has its own play. The guidelines are the rules in `agents/writer.py` plus the word lists and the example in `config/messages.json`. Every message asks for one thing: `one_ask` in `config/messages.json` finds a second question or request. Texts from before that rule are written again once, unless Pat changed them. The rules check every text, then a second look compares each sentence with the source. What is not proven goes to Pat. It writes for `WRITER_LIMIT` people per run at most, 5 on the server. 0 turns it off.
    **Approver** (`agents/approver.py`, `config/approve.json`): approves people at Ready companies, 35 a week at most, and texts in which no check found anything. Skip, Later, a change or a take-back by a person always wins. What it approved stops at the last step: Messages, Approved, until someone presses Add to lemlist, for one person or all (`wait_for_click` in `config/lemlist.json`). No email goes out before Pat launches the person in lemlist.
11. **lemlist** (`agents/lemlist.py`, `config/lemlist.json`): reads every 3 hours what happened to each person in the campaigns that run or were stopped (page Campaigns, drafts are left out), fetches the answers, and adds people whose texts were approved to the campaign of their signal. It can add one person and nothing else, into a campaign that is a draft, paused or running (`takes`). In a running campaign new people wait under Launch until Pat launches them. This holds only while auto-launch is off in lemlist.
    **Replier** (`agents/replier.py`, `engine/letter.py`, `config/replies.json`): the reply box on Conversations. “Write my reply” asks Claude for a draft from the conversation, Pat's wish and a tone. “Look at it and send” shows the finished email, with the pictures of the signature (`agents/picture.py`: the server gets them, because our pages load nothing from other sites), and Send now sends it through lemlist: in the same thread, from the mailbox they wrote to, in the plain form of the campaign emails. Before it goes out it looks into lemlist once more, and stops when somebody wrote in the meantime. Each answer gets one reply from here (table `outbox`). Whoever asked us to stop gets none. Their emails are shown in their own fonts, sizes and colours (table `pages`, cleaned by `letter.theirs`), without pictures. The engine itself reads only the plain text. A tick takes an answer off the list (`tick` in `agents/desk.py`) and changes nothing for the company or in lemlist. The signature comes from the newest running lemlist campaign that has one (`signed` in `agents/lemlist.py`), until Pat saves another one at the end of the page. It runs in the website, so `signal-engine-site` needs `LEMLIST_API_KEY` and `ANTHROPIC_API_KEY` too. Without them the buttons are not there and the text can be copied.
12. **Desk** (`agents/desk.py`): what the buttons on Messages and Conversations do, only in our own database.
13. **Pipedrive log** (`agents/crm.py`, `config/pipedrive.json`): one lead with one note for a meeting where someone pressed the button. Off.

## When something breaks
Rules in `config/alarm.json`, work in `engine/alarm.py`. The dashboard shows every open problem on top of each page: a part of the engine that did not finish, a source that gave signals before and failed twice in a row, and no sign of the engine for 3 hours. A new problem also ends the run on Render as failed, after everything is saved. Render then sends a mail, if its notifications are on for failures (Render, Integrations, Notifications). The same problem fails only one run. If the engine never starts, only the website can show it.
A source that can be read but gives nothing any more, for example after a redesign, is not seen yet.

## Email, LinkedIn or both
Pat chooses the way for each person on Outreach, and can change it on Messages until the person is in lemlist or was written to. A change takes the approval of the texts back. When a text is missing, the Writer writes the set again, which costs money. Email is offered only where `email_first` in `config/target.json` allows it and the address is checked. The steps and days that the pages show are in `config/campaigns.json`. The emails go out on the days set in lemlist, so change them there first.

## Linked Helper
The engine does not talk to Linked Helper and does not open LinkedIn. On Messages, LinkedIn, Pat gives people to it and downloads a file (`engine/linkedin.py`). The file goes into the queue of a Linked Helper campaign (`profile_url`) and under its custom variables (`cs_message`, this needs its plug-in "Custom template variables"). Only approved texts are in it. Who answered or asked us to stop is left out, but Pat has to stop them in Linked Helper too. Its invitations and answers do not come back by themselves. LinkedIn's rules forbid such tools and it can limit the account.
A direct connection would need the Linked Helper account in its cloud storage. All accounts are on local storage today.

## Switch on writing and sending
Each step works alone. The texts and adding to lemlist are on, the Pipedrive log is off.
- **Texts:** set `WRITER_LIMIT` in Render to the most people per run, for example 5. It uses `ANTHROPIC_API_KEY` and costs money for each person. Pat chose Haiku for the texts and the replies on 30 December 2026. `WRITER_MODEL` (in `signal-engine`) and `REPLY_MODEL` (in `signal-engine-site`) set another one, for example when too many texts need a change.
- **Adding to lemlist:** four campaigns, with auto-launch off, that use `{{sigSubject}}`, `{{sigBody1}}`, `{{sigBody2}}`, `{{sigBody3}}`, `{{sigBody4}}`, `{{sigBody5}}` and `{{unsubscribeUrl}}`. Put their numbers into `LEMLIST_CAMPAIGNS` in Render: `modernise=cam_1,capacity=cam_2,leader=cam_3,ai=cam_4`. There are eight boxes: these four and `outside`, `join`, `growth` and `rules`. As long as one of the last four has no number, its people go into the campaign named under `until` in `config/lemlist.json`. `on` in `config/lemlist.json` switches it all off or on. The log of each run says which campaign is ready. A campaign that ended or has errors gets nobody, and neither does a running one that lemlist reports with auto-launch on.
- **Pipedrive:** `PIPEDRIVE_API_TOKEN` in Render and `on` in `config/pipedrive.json`.

When nobody answers for 30 days, a second person from another team gets a turn (`next_person` in `config/talks.json`, 2 people per company at most). After that the company rests for 90 days. The second person needs the same approval and the same click as the first.

An answer stops the company here at once: nobody there is Ready any more. In lemlist the code may not pause anyone, so the page lists who Pat has to pause there.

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
- `signal-engine-site`: the website behind a password (`serve.py`), with the company pages. It reads, and saves only what someone chooses there. The password is `DASHBOARD_PASSWORD` in its Environment. A new one logs everyone out.
- The Reader takes up to `READER_LIMIT` finds per run. 0 turns it off.

To start again with an empty database: `DATABASE_URL=... python3 run.py move` copies the SQLite file from a computer that reaches it. For a computer that does not, `tools/receive.py` takes the copy over HTTPS.

## When a source is read
The engine starts every hour and takes one batch, 400 sources at most, those that waited longest first (`batch` in `config/look_for.json`).
- Most sources have their turn once a day, web searches once a week, tenders twice a day (`every_hours` of the source).
- A company's own page that never gave a signal is read every 3 days (`quiet_hours`). When it gives one, it goes back to its own rhythm.
- Sites that allow few questions get a small share per batch (`per_run`). A source that fails waits longer each time.
- The Checker opens 500 links per run, 15 per site at most (`checker`).

## The website
One path of five steps, and every page belongs to one of them: 1 Find (Signals, Patterns), 2 Choose (Outreach, Companies), 3 Write (Messages), 4 Send (Campaign boxes, In lemlist), 5 Talk (Conversations, Results). Behind them is the engine room (How to, Searches, Checks, AI use). AI use shows tokens and cost for each day, worked out with the prices in `config/ai.json`. Messages shows each email with the greeting, “Best,” and the footer that lemlist adds. The footer is read from the running campaigns too, with its fonts, links and logo. It is kept in the database (`settings`) and never in Git, because this repository is public. The categories on Signals and the campaign boxes are the same eight, from `config/lemlist.json`. Signals shows how far each company is, from Ready to Answered (`stages` in `config/flow.json`), and each company name leads to its page. The start page says what waits for you, the nearest to a meeting first, counts everybody in all lemlist campaigns and not only the texts from here (`reached` in `engine/dashboard.py`), shows where every company with a signal stands and what is still missing, and shows what each agent did in the last 24 hours. The invented example is on How to. Every signal shows two times: the day it was published, and the day and time it was added here (`saved_at`). Every step says what the engine does, what you do, and what comes next. The steps, their words and their pages are in `config/flow.json`. The pages are in `dashboard/`: `base.html` is the frame, `engine/dashboard.py` counts, filters and cuts the lists, `serve.py` shows them behind the password. An open page asks `/now` every half minute (`dashboard/assets/live.js`). When an agent has finished, the numbers are counted again and the page shows them by itself. While somebody types or has a line open, it only says that new numbers are in.

The look follows thecodest.co: `dashboard/assets/brand.css` holds the frame of every page (white bar, the moving lines of its start page in two corners), and `bar` in `engine/dashboard.py` writes the bar for the dashboard and the company pages. Each colour has one job: navy is structure, blue is data (`--p1` to `--p5`, the darker the nearer to a meeting), pink is only for what can be pressed. The drawing on the start page shows the real numbers from items read to meetings, and each reason has its own sign (`ICONS` in `dashboard/base.html`). Below 1330 pixels the steps get their own line. On a phone they stand at the bottom of the screen, and filters wait behind one button.

## People, contacts and blocks
One set of tables for the Outreach page and the company pages: `people`, `contacts` (written, campaign, open deal, client, in talks, colleague), `blocks` (emails and profiles that must never be contacted), `signal_details`, and `company_checks` (the day somebody last looked in Pipedrive and lemlist).
The Guard writes `contacts` with the source `Daily check` and replaces only its own rows and those of the very first check. What came from a file stays until the file is changed.
They come from the four private CSV files: `python3 run.py people data/ 2026-12-29`, with the day the contact history was taken. The easy way for the people: drop the tab LEADS as CSV on the page Lead database, the engine loads it at the start of its next run (`agents/leads.py`, table `uploads`). A program can bring the file too: `POST /leads` with `x-leads-token`, whose SHA-256 is in `LEADS_TOKEN_SHA256` of `signal-engine-site`. Without that setting this way in is shut. A newer file never brings back an address that bounced, and who must not be written to stays that way. By hand, without `people.csv`: download the lead database as CSV or Excel and run `python3 run.py leads file.xlsx`, it makes the file from the tab LEADS. The import takes the files that are there and says which ones are missing. For a computer that cannot reach the database, `tools/receive.py` takes the same files: put the SHA-256 of a one-time token into `IMPORT_TOKEN_SHA256` of the service `signal-engine-import`, resume it, send the files, suspend it again. The engine waits while it runs.
A company that the engine found under another name or without a number has nobody in the lead database. `engine/same.py` looks for its other entry by website, by the email addresses of its people, or by the same name in the same country, and uses the people from there (table `same_company`). Contact with one entry counts for all of them, and only one of them can be Ready.
A database from the first Closer is moved to these tables by itself at the next start (`engine/old_tables.py`). Its old tables stay as `people_old` and `blocks_old`.

## The company pages
On the website they are under Companies, behind the same password (`serve.py` checks it and asks `web/app.py`). `python3 run.py web` shows them on http://127.0.0.1:8000, only on this computer and without a login. They send nothing. They save three things in our own database: who Pat puts in the buying committee, if a signal is right, and the people that Find people brings.
Every company has three tabs: Overview, Buying committee and Signal history. Pictures with invented companies are in `docs/screens/`.
- `python3 run.py people data/` imports `people.csv`, `contact_history.csv`, `do_not_contact.csv` and `signal_details.csv`. The column names it accepts are in `config/import.json`. All or nothing: a column or word it does not know stops it. Running it again makes no doubles and keeps what Pat chose.
- `engine/company.py` works out every number on the pages. The list reads one saved line per company (table `lines`), written together with the Outreach line, so both screens always say the same. It is made again after each import, match and check, and once a day. `python3 run.py close` does it by hand.
- `python3 run.py example` makes `data/example.db` with 12 invented companies: `SIGNAL_DB=data/example.db python3 run.py web`.
- `config/committee.json`: who holds which role. `config/company.json`: the words and questions on the page.
- Find people (`agents/finder.py`, `config/find_people.json`, tables `found_people` and `lookups`): the button on People and buying committee. Pat asked for it on 30 December 2026. It works only when somebody presses it.
  1. It settles which company it is in lemlist's people database: by website, then by exact name and country. When two could be meant, the page asks. “Not this company” takes the people away again.
  2. It asks for the job titles of the five roles and keeps, for each role, the best 6 whose first job now is at exactly that company: name, job title, country, LinkedIn profile, since when, and what they say about themselves. This is free, uses no AI, saves nothing in lemlist and opens no LinkedIn page. It finds no email addresses.
  3. For roles that are still empty there is a second button, Search the web with AI. Claude says where to look, the engine opens the page itself, and a person counts only when the page holds the company, the name and the job title. About 5 cents a click, 5 US dollars a month at most (`month_usd`, 0 is off).
  The people go into `people` with an id that starts with `found:`, so scoring, approving and writing work as for everyone else. Who asked us to stop does not come back. When the lead database brings the same person later, its row stays and the decisions go along. It needs `LEMLIST_API_KEY` in `signal-engine-site`, and `ANTHROPIC_API_KEY` for the second button.
- Logos (`agents/logos.py`, `config/logos.json`, table `logos`): in each run the engine opens the websites of up to 60 companies with a signal and keeps the small sign that the page gives to browsers and phones. Only from the company's own website, never from LinkedIn, and only when it does not lead to a site with another name. Who has none, or says no in robots.txt, shows its first letters. `python3 run.py logos` does it by hand.
- Photos (`agents/faces.py`, `config/faces.json`, table `faces`): Pat asked for them on 30 December 2026. For the people who sit in a buying committee now, lemlist's people database gives the link to the photo of their LinkedIn profile, and the engine keeps a small copy. The search is free. No LinkedIn page is opened. Nobody who may not be written to has a photo, and a photo is deleted as soon as the person is in no committee. `"on": false` deletes all of them. When the picture server says no, it stops for a week.
- `dashboard/assets/` holds the fonts, the logo and `brand.css` for the dashboard and the company pages.

## What it can read
News feeds, news pages, Greenhouse, Ashby, Lever, SmartRecruiters, Teamtailor, Personio, Recruitee, Workable, the Swedish job feed, EU tenders (TED), Find a Tender and Verama, the public job list of the broker Ework. Requests that hide the client are left out. A source that is new in `config/sources.json` is added by the next run. A new kind of source is one function in `agents/readers.py`.
It follows robots.txt, waits between questions, and stops when a site says no. Sites that allow few questions get a small share per run (`per_run`).

## Change the rules, no code needed
- `config/look_for.json`: what to look for, in 7 languages, and what to ignore
- `config/scoring.json`: points and how fast a signal gets old
- `config/people.json`: who to write to
- `config/target.json`: countries, sectors and size
- `config/flow.json`: the steps of the website and their words
- `config/source_kinds.json`: what each kind of source is for, shown on Searches
- `config/ai.json`: the prices of the AI models

## Tests
`python3 -m unittest discover -s tests -t .`
With `TEST_DATABASE_URL` set they run on Postgres too. That database is emptied, so use one that is only for tests.

## Not built yet
Readers for Workday and SuccessFactors job pages and for job sites that need a key, finding people for all companies without a click, finding email addresses, free times from a calendar, and answering on LinkedIn from here.
