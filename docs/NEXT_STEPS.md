# Next steps, in this order

Works today: Searcher, Matcher, database (SQLite), company check, person choice, score, outreach lines. First full run on 29 December 2026: 5,322 sources, about 143,000 items, 303 useful signals.

## 1. The last link: built
The Closer picks the person and writes the lines, the Outreach page takes the decisions, and a test shows one invented company going from a news item to Ready. Still to do:
- The daily check of Pipedrive and lemlist is built (`agents/guard.py`) and reads both since 31 December 2026 (`pipedrive` in `config/guard.json`, `PIPEDRIVE_API_TOKEN` in Render). **Done when** the first run after the deploy says `Pipedrive and lemlist` under services and the number of open deals is right.
- Find people for companies without a contact. Ask Pat first, it costs money. This is what holds new companies back now.
- Size, sector and website of new companies: built for what the texts say (`engine/facts.py`). Many texts say nothing about the size, so those companies still wait. Wikidata does not allow tools like this one. Next: let the AI Reader answer it from the same texts, about $0.0003 for each. Ask Pat first.

## 2. Own database: done
Postgres on Render, not Supabase: the free Supabase plan was already full, and here it stands next to the engine. All rows were copied and counted on 29 December 2026.

## 3. Server with a timer: running, still to be watched
- Runs every hour and reads only what is due. One run at a time. A run that dies is picked up by the next one.
- Built: Pat is told when a source that gave signals before stops working, when a part does not finish, and when the engine stands still (`engine/alarm.py`). Still to do: put it live and check that Render mails on failures.
- **Done when** it ran for 3 days by itself and the table `runs` shows it.
- Look at the first days of the Checker: how many links from the sheet are gone or do not name the company.

## 4. The Reader
- On since 29 December 2026. Pat added the key and chose to start without a trial.
- Still to do: check a part of its answers by hand. **Done when** at least 9 of 10 are right.

## 5. More company pages
- Readers for Workday and SuccessFactors job pages, then npm and similar sites as a second reason, never as a reason alone (`engine/devsites.py`).
- Official job feeds that need a free key: Adzuna, Reed, NAV.
- More brokers. Verama is read. Brainville shows its requests only after a login, and freelancermap and Konsultportalen say no in robots.txt.

## 6. Screens
- Outreach list with the reason, the person, the question, and Approve, Later or Skip.
- Status of both agents: last run, sources read, finds waiting, sources that stopped. Done: `serve.py`, behind one password. Later: one login per person.
- Done: Right, Wrong company and Not a real reason on every signal in the company pages. The dashboard counts them.
- Done: separate pages, all signals from the sheet and the engine in one list, the plan of the next batches, patterns over time and a how-to.
- Done: the list of companies and one page per company, on the website behind the same password. Still to do: the campaign step.
- Done: three steps instead of five (Find, Send, Talk), and Companies and Leads always in the menu. Pat asked for it on 30 December 2026: he wants to choose nobody and write nothing, only press one button at the end.
- Done: one button, Send. It adds the people to lemlist and launches them there (`send_launches`). Pat asked for it on 30 December 2026. Tested with a pretend lemlist, never yet with the real one. **Done when** a test with Pat's own address in a running test campaign arrives after one press on Send, and a second person who was not sent gets nothing.
- Done: Patterns shows what companies want (needs, jobs, technologies) in place of a list of companies. Pat asked for it on 31 December 2026. **To do:** look at the signals behind each need once and add missing words to `config/demand.json`. On 31 December 2026 about 7 of 10 companies that fit had a known need. From 27 February 2027 the page shows what grows: check then that the changes make sense.
- Design together with Pat, in The Codest's brand. Easy to use first.

## 7. From the text to the meeting: built, texts and lemlist are on
Messages, adding to lemlist, answers, one state and date per company, meetings, the Pipedrive log and results. Tested with invented companies, never yet with the real services. To do, in this order:
- `WRITER_LIMIT` is `all` since 31 December 2026, before that it was 5. Pat reads the first texts. **Done when** 7 of 10 go out with only light changes.
- Four empty drafts in lemlist, one per kind of signal, are connected since 29 December 2026. They use only the mailboxes with a warm-up score of 90 or more. Pat starts them.
- Four more drafts in lemlist, for `outside`, `join`, `growth` and `rules`, copies of the four that are there. Pat has to say yes first. Until then their people go into the old four.
- Look at the first people in lemlist before starting a campaign. **Done when** 5 approved test people are in a campaign, with the right texts.
- A running campaign takes new people since 30 December 2026 (`takes` in `config/lemlist.json`). **Done when** a test with Pat's own address shows that a person added to a running campaign waits under Launch and gets nothing before Pat launches them.
- Turn on in lemlist: one active campaign per person, a break between campaigns, and pausing the company after an answer. The code may not do this.
- The rules for writing were made new on 30 December 2026: one voice, then the reason, the person, the channel and the country. Tried outside the engine only, never yet in a live run. **Done when** Pat read the first 10 sets and 7 go out with light changes.
- From Pat: 3 to 6 client results that may be told (`proof`), about 10 messages he wrote himself and likes (for `good` in `config/voice.json`), something small he can send (`gifts`), and a look at `us`. Empty lists mean that nothing of that kind is written.
- Approved client names and results go into `proof` in `config/messages.json`. Empty means that none is named.
- The signature stays the one of the lemlist campaigns, Pat chose that on 29 December 2026. Since 1 January 2027 Put into lemlist copies it from the campaign that the new one follows.
- The two paused 2-WAVE campaigns block nobody since 29 December 2026 (`idle` in `config/guard.json`). When one is started, it blocks its companies again after the next daily check.
- The draft `BUYING SIGNALS | W1 | READY | 5 emails | Automatic` blocks nobody since 30 December 2026 (`idle_drafts` in `config/guard.json`). Don't start it: people from it can now get into the campaigns of the engine.
- Compare signals and positions only after 100 companies.
- Done: email, LinkedIn or both for each person, the page Sequences, and a file for Linked Helper.
- Five emails, two LinkedIn messages, an invitation without a note, no call and a like at the end. First a follow and a like, then the first email on day 3, then the invitation on day 4, email 2 on day 7 and the LinkedIn message from day 9 when they accepted: Pat chose this on 30 December 2026. The four drafts in lemlist have the right emails and waits (2, 4, 6, 6 and 7 days). Sets that were ready stay as they are, only new sets have LinkedIn message 2. Of 21 answers to earlier campaigns 20 came after the first three emails, so look after 100 companies if emails 4 and 5 bring any.
- Answering from Conversations is built. It needs both keys in `signal-engine-site`. **Done when** a reply to Pat's own test answer arrives in the same thread, from the right mailbox, and looks like a campaign email.
- Try the Linked Helper file with 2 or 3 people first. **Done when** the invitation goes out without a note and the message arrives in the right place.
- Pat's Linked Helper account is in cloud storage since 30 December 2026. The door for its answers is built (`agents/linkedhelper.py`). To do: put it live, add `LINKEDHELPER_TOKEN_SHA256` in Render, and connect each campaign with a webhook for `messageReplied`. **Done when** one answer from LinkedIn and one from Sales Navigator stand in Conversations.
- Chats on LinkedIn and Sales Navigator that Pat started by hand do not come yet.
- Find people on the company pages is built and tested with invented companies. **Done when** Pat tried it on 10 companies and at least 9 have the right company and people who work there. The same search by itself for companies that wait for “Find the person” is on again since 1 January 2027. Whom it brought before stays, and is approved by the engine since 30 December 2026. To decide with Pat: where people for companies without anybody come from. Then decide with him: email addresses, which cost 5 lemlist credits each.

- Find people with AI also looks for the website of a company that the free search does not know by name (31 December 2026: 76 of 78 such companies had no website). Tested with invented companies, never yet with the real AI. **Done when** Pat pressed it on 5 of them and at least 4 show the right people or the right company to choose.

- Campaigns from Pat's own words are built (Your own campaign). Tested with invented companies and a pretend AI, never yet with the real one. **Done when** Pat spoke 3 ideas, the plans needed only light changes, and 7 of the first 10 sets of texts go out with light changes.
- Not built: a campaign for companies without a signal, and a lemlist campaign of its own for each idea. Ask Pat first.

- The checks held back 104 of 115 sets of emails on 31 December 2026, most of them for nothing: the second look did not know the name of the reader, refused what the Writer was told to write, and one word too many was enough. Changed the same day, tested with a pretend AI only. **Done when** the first run after the deploy says under `checked again` how many are fine now, Pat read 10 of those, and fewer than 3 of 10 new sets are held back.
- Under the campaigns stands what holds people back: missing emails, texts held back, LinkedIn by hand. **Done when** one file from Pat's email tool went through it and those people stood under Send.
- Put into lemlist is built (31 December 2026) and tested with a pretend lemlist, never yet with the real one. To do, in this order: Pat gets the plan with LinkedIn in lemlist and connects his account, press the button for one campaign, look at the draft there, choose the LinkedIn account under Senders, start it, and send one or two people first. **Done when** one person got a LinkedIn step and an email from it on the right days.
- Not built: adding people who get LinkedIn only to the campaign in lemlist. Their side of the campaign is there already. Do it when the first campaign with LinkedIn works.
- The page Send has a file beside the button since 1 January 2027 (`/lemlist.csv`). **Done when** Pat imported one file and the engine found those people in lemlist by itself.
- He wants better campaigns. To decide with him: own lemlist campaigns for “Companies join or split” and “Looks for outside help”, which share one today and have 68 and 40 people.
- To decide with Pat: emails go only to people in the UK and Sweden (`email_first` in `config/target.json`). More than half of the Ready people are in other countries and get LinkedIn only, also when we have their checked address.

## 8. Email addresses and the global sheet: built and on
- Done: emails are written before there is an address, for the UK and Sweden (31 December 2026). Sets that had LinkedIn texts only are written again once.
- The file for Pat's email tool is built. **Done when** one file went out, came back, and the addresses are right in lemlist.
- treg looks for the missing addresses by itself (`agents/treg.py`, 1 January 2027). The first 10 people brought 6 checked addresses for 6 cents, and Pat raised it to 100 people a day within the same 5 dollars a month. To do: look at Results after the first 50 emails to these addresses. **Done when** fewer than 2 of 100 bounced. Also look at what data protection asks for: the names go to treg and the services behind it.
- Clay is connected through the sheet (`agents/clay.py`). A test on 31 December 2026 showed that Clay starts by itself when a program ticks Send to Clay, also in a row without a tick box. All 10 came back after about 10 minutes, but each with “no email found”. On 22 December it found 146 of 183, so something in Clay is wrong. Pat looks at it. Sending is paused until then (`send` in `config/clay.json`), and those 10 have to be ticked again by hand. **Done when** 10 people went and most came back with a verified address, and the credits for each are known. To decide with Pat: how many people each day, and whether people outside the UK and Sweden go too.
- Adding to the global Google Sheet is on since 31 December 2026. To do: look at the first 10 new companies in the sheet.
- The totals on START & COVERAGE count every row, so a new person shows there by itself. Some formulas behind them ended at a fixed row (LEADS, BUYING SIGNALS and MARKET COVERAGE). Pat agreed on 31 December 2026 to open them at the end, and that is done. The same was done for ACCOUNTS on 1 January 2027. A tab that is full gets more rows from the engine.

## Traffic jams, found and changed on 30 December 2026
- A weak signal that nobody opened waits for its link now, so the Checker opens it. Before, it waited for a better reason and nobody ever opened it.
- A company whose reason is too old stands under Not now and comes back with a new reason. Every second run of the Scout looks for one by name, within the same budget.
- A link that proved nothing: the page of a second source is opened too. After 14 days without proof (`link_days` in `config/scoring.json`) the signal is no reason any more. Right on the company page brings it back.
- The weekly places of the Approver follow who was really written to. Texts for LinkedIn wait 21 days. Since 31 December 2026 nothing in the tool has a limit, see No limits in README.md. The bounce line only warns, so look at Results often.
- Each sentence of a quote may stand by itself on the page (Scout).
- **Still to do, with Pat:** look at some of the people the Finder brought. They are approved by the engine since 30 December 2026 (`approve_by_itself`), and nothing goes out without Send. Email addresses for Ready people in the UK and Sweden, 5 lemlist credits each. Start the campaigns after a test with his own address.

## Searching wider, 30 December 2026
- Tried on about 590 real feeds and searches. 23 of 26 news searches for new IT leaders in Norway and Finland had no answer, because they asked for a sector, an exact phrase and 14 days at once. 450 of them are retired. 45 wide ones came: one for each country and topic, every day, 30 days back.
- A news search may have 30 words at most. Google cuts longer ones, and the limit on the date goes with it. A test watches this.
- The word rules know more words in all seven languages and leave out funds, share news, talk about AI and guides about e-invoicing.
- Notices in the feed of EU-Supply count as tenders. Before, they went through the rules for news.
- Every source has its own hour of the day, so reading does not come in one wave.
- Checks shows fresh headlines that sound right but that no rule took. **To do each week:** look at them and add the missing words.
- **Done when** a week of runs shows more signals that Pat calls Right, and not only more signals.
- Counted by hand on 31 December 2026: 44 of 187 signals from the news were right, 96 were about companies outside our markets. The country came from the search. Changed the same day, together with the look-up (82 of 86 went to buyers of tenders), stories of software companies about their own product, and a year that was read as a size. **Done when** half of 50 new signals from the news are right. Companies that were saved before keep their wrong country. Ask Pat before cleaning them up.
- The Watcher, the whole Swedish job feed and the tab SOURCES are built (31 December 2026). Tried on 70 real websites: 4 job lists, 7 news feeds and 118 profiles. The Swedish feed gave 36 signals from 31 employers. The nine takeover searches on Google News are retired, because 0 of 29 of their signals were right. **Done when** the Watcher ran for 4 days, 10 of its job lists were looked at and all belong to the right company, and the tab SOURCES shows them.
- Europe outside the main countries counts as a lead with fewer points, and only what may be false holds texts back (31 December 2026). `config/clean_up.json` marks 88 old wrong signals once. **Done when** Pat read 10 sets that were held back before and is fine with them, and looked at 10 leads from the new countries.
- Ask NAV for a token, then Norway works like Sweden. Germany has no official way in, and the terms of Adzuna forbid finding sales leads.
- News on pages without a date counts from the last visit before it was first seen (`first_seen` in `engine/score.py`). Before, it had 40% of its points and could never be Ready. The day is never shown as the date of the news and never gets into a text.

- Searching better, 1 January 2027, because Pat asked for it after a review of all sources: four more official lists and 23 more countries for tenders, only companies and no public institutions in the tenders, closing dates count, feeds follow robots.txt (Google News is read all the same, Pat allowed it, and its 79 searches that were never asked get their turn), one failure is no failure, empty job lists make room (254 companies, 208 of them with an account at Workable that looks like somebody else's), all pages of SmartRecruiters, and all open adverts of the Swedish feed instead of those of 30 days. Tried with the real services the same day, except Find a Tender, which refused the test computer. **Done when** the new sources stand as read on Searches, `empty job lists replaced` shows in the log of the Watcher, and 20 of 25 new tenders are work that we could do, from companies. If not, change `tender_never` or `public_bodies`.
- To decide with Pat: a job board for the United Kingdom (devitjobs.uk, read its terms first), and letting the AI Reader look at the headlines that no rule took.
- SuccessFactors stays closed: its robots.txt says no. 84 of those 88 companies are followed on their own career page.
- Public institutions are no longer in the main group (`main_group` under `public_bodies` in `config/target.json`), 2 January 2027. 361 of 4,245 companies were one, 17 of them Ready. They stay leads, with fewer points. Before this the words called 36 companies an institution, among them 16 cantonal banks, and left their tenders out. **Done when** after the next run the page Companies shows about 3,900 in the main group, and none of 20 institutions read by hand is a company.

## Reliable sources and strong signals, 2 January 2027
Pat asked for it after a check of the live engine: 6,594 sources, 4,315 of them gave something, 928 opened and never held anything. In a test with 12 events from outside lists the engine had found 6, the others stood only in the sheet.
- Done, each with a test (`tests/test_reliable.py`): pages that are no list are taken out (24 career pages such as “Baustellen”, 35 news pages such as “Impressum”), job lists on Oracle Cloud are read (19 of 20 answered, 7 gave a signal at once), new sources no longer keep the good ones away, “slow down” switches nobody off, a source that goes silent and a full disk are named, COBOL alone and working beside suppliers are no reason any more, SAP in a headline is not the company that moves, and two signals of a wrong company are marked. **Done when** the first run after the deploy says `no list of jobs or news, taken out: 59` or close to it, and Oracle lists stand as read on Searches.
- Built on 2 January 2027: moves to S/4HANA and new ERP systems in German word order (one board had 2 such signals before and 26 after), software that is built new, data platforms, and heads of engineering, data and AI, with seven more news searches. **Done when** 9 of 10 of 30 such signals are right.
- The look-up does 10 companies in each run, because Pat agreed to 5 dollars for it in January 2027 (`extra` in `config/scout.json`). It stops by itself at 5 dollars, and from February it is back to 2.50 a month. **Done when** fewer than 20 companies with a reason wait for their website.
- Norway: the feed of NAV works (131 employers with IT adverts since 30 November), but its open key is only for trying. From Pat: a mail to nav.team.arbeidsplassen@nav.no with the company, a contact, and that we accept the terms.
- Looked at and left: guessing the website from the name (some were other companies), Jobindex, CWJobs, heise and golem (robots.txt says no).
- Built on 2 January 2027: news pages that are built by a script (`agents/articles.py`). Of 234 empty pages 58 give articles now, 29 of them with a sure date. Less than hoped, the others publish no list or no date.
- Built on 2 January 2027: the Sorter (`agents/sorter.py`). Of 260 headlines that no rule took, 5 to 8 were useful when read by hand, and about 1,000 come in a day. Tested with a pretend AI only. **Done when** 30 of its signals were looked at and at least 24 are right. Else make the reasons in `config/sorter.json` stricter.
- From Pat: open https://devitjobs.uk/terms in a browser and say if it allows the use of its feed. Programs are not let in there. The feed itself is open and robots.txt allows it. Then it is one line in `config/sources.json`.
- To do next: adverts without data for search engines. About 15 of 200 career pages show them only as links without a date.
- To do each week: take about 30 real events from outside lists and count how many the engine found by itself. **Done when** it is 8 of 10.
- Where more leads come from, measured on 2 January 2027 because Pat asked to think it through. Job lists of companies are the best source: 267 signals, none marked as wrong. Of 6,387 companies that fit and have a website nobody had looked at their pages, and 3,566 of them never had a turn without a signal. All of them are in the line of the Watcher now. In a test 5 of 44 had a signal at once. **Done when** the line is empty and at least 300 companies got their first signal from their own job list.
- Arbeitnow is read since 2 January 2027, eight pages a day at its own pace (36 employers with a signal in the first test, it asks to slow down after about 16 pages). **Done when** 8 of 10 of its employers that were looked at are right.
- Tried the same day and left: traces of old technology on the websites of companies (almost nothing in 81 websites), reviews in the App Store (robots.txt says no), Bing News (mostly off the point), it-jobbank (about 25 short adverts a week), TenderNed (public buyers), “from scratch” in adverts (mostly wrong). More words bring little: 11,842 adverts gave 9 more signals about old systems.
- To decide with Pat: keep some of the free lemlist searches for the button Find people (`leave_free`), a smaller database (marks of read items as short codes, pictures as bytes, the old copies away), and a job board for the United Kingdom (devitjobs.uk: 19 employers with a signal before filtering on 2 January 2027, read its terms first).
- Pat holds back the sending on purpose until the engine brings many people with strong signals. That is no open point.
- Job boards with many employers are read like the Swedish feed: all adverts of one employer together (`board` and `who` in `agents/searcher.py`). Before, No Fluff Jobs and SOLID.jobs gave no company in 25,000 adverts that were read. On 2 January 2027 four boards gave 169 employers with a signal, 135 of them in Germany. Agencies, software houses and public offices are left out (`employers` in `config/look_for.json`). **Done when** the first run after the deploy brings at least 100 of them and 9 of 10 that were looked at are no agency.

## The search after the review of 2 January 2027
Counted in the live database: of 693 events of December that stood in the sheet, the engine had 86 by itself. 438 of them came from LinkedIn and job boards that it does not read. Of the other 255 it had 42, that is 16%. Most of the sources were only 4 days old then. Two in three events came from profiles and adverts, so the texts of adverts on the companies' own pages matter more than the news.
- Built, each with a test (`tests/test_better_search.py`): articles about many companies (16 fresh changes of IT chiefs from one page on 2 January), adverts whose words no rule knew (of 26 known adverts 7 before and 18 after, and at 41 other companies 4 with a signal before and 7 after), Oracle job lists under the own name of a company, adverts without a headline of their own, suppliers and family names that were taken for the buyer, product chiefs that were taken for purchasing chiefs, companies that fit are read every 72 hours, and the weekly test (`python3 run.py recall`).
- The first run, 2 January 2027: all 16 changes came in, 13 at the right company. Repaired with tests: a name in a German text goes to the company in Germany and not to the one abroad, `ü` and `ue` are the same letter, the systems of customers are not those of the company, and `Recall` counts only what the engine looks for. The first number of `Recall` (8%) also counted things that nobody looks for, so it can't be compared. With new rules the test runs again at once.
- **Done when** the clean-up says `companies joined: 2` and `marked: 5`, the share in the log line `Recall` is higher four weeks after that run, and 24 of 30 new signals from adverts are right (about 10 of the first 17 were).
- Each week: look at `missed` of the last `recall` in the table `runs`, and add the page or the words. The sheet gets few new events now, so bring about 30 events from outside as `data/events.csv`.
- More articles about many companies: for the United Kingdom, the Nordics and Poland none was found that is fresh and open. The one of cio.com for the United Kingdom ended in 2022, and finanz-szene.de is behind a payment. A new one is one line in `config/sources.json`.
- To decide with Pat, it costs money: let Claude Haiku read the texts of new adverts that no rule took. That would find the other third of such adverts.
- Looked at and left: LangGraph and CrewAI (nothing that is lost is lost because of how the steps are tied together), and news searches by the names of companies (4 searches gave no signal, and Google refused 2 more).

## Sources, words and data, reviewed on 2 January 2027
Counted in the live database that morning, and tried on the real sources without writing anything. The number that decides: companies that fit, with a true signal that is no tender and that the engine had not found for them before. From 30 December to 1 January it was about 39 a day, of which about six in ten are true when read by hand. Those were holidays, and many of them came from lists that were read for the first time, so it is no normal week.
- Right when read by hand, 30 of each kind: job lists of companies 22, job boards 20, trade press 9, news searches of Google 3, web search by AI 15 of 29, news of the companies themselves 2 of 22.
- In a test with 50 events from lists that the engine does not read, 6 were attacks, which are left out on purpose. Of the other 44 the engine had 6 by itself. 22 had no source, for 3 the source was broken or not read yet, 4 stood on a page that was read wrong, and 9 stood in a source that it reads but no word rule took them.
- Word rules: of 200 news items that no rule took, 3 to 5 were useful. Of 26 that only the list `never` or `not_so` stopped, none was.

Built, each with tests. They go in one after the other, in this order:
1. Size, sector and country from lemlist (`agents/firms.py`). Before: 172 companies that the Searcher found, with a signal that is no tender, have a gap. **Done when** fewer than 20 have one, and the log line `Firms` says that at least half of those asked for were found. Not tried with the real lemlist: its 2,000 searches of that day were used up.
2. More career pages (`agents/careers.py`, `new_words` in `config/watch.json`). Before: 67 of 405 career pages that were read held an advert, and 41 of 79 companies in France, the Netherlands, Belgium, Spain and Italy led to a job page. In the test 62 of 79. **Done when** at least 30% of the career pages hold an advert and 20 companies from these countries have a first signal from their own list.
3. EURES, SmartRecruiters and Workable (`boards` in `config/look_for.json`). On the first visit to four of them 61 companies that we know and that fit would have got their first signal. **Done when** they brought 60 such companies in a week and 24 of 30 of their signals are true. If not, add the names of IT service firms to `not` under `employers`, they are the most common mistake. Workable gives signals only for companies that we know (`known_only`), because none of 9 finds about others was true. Belgium and Czechia were tried and left out.
4. The day of an article on news pages (`page` in `agents/readers.py`). Before: 2 of 120 news pages of companies had an article with a day, after: 57. **Done when** these pages brought 10 signals in two weeks and 6 of 10 are true. Expect no more: only about one in fifty of their articles is a reason.
5. Words in French, Dutch, Spanish and Italian, and takeovers of companies that we know (`news_known`). **Done when** the next test with outside events finds at least 15 of 44.
6. Grades for the sources (`python3 run.py grades`). On 2 January: 300 stay, 789 open and show nothing, 393 speak about customers of somebody else, 380 belong to companies that do not fit, 235 say no, and the rest is too new. Run it again on 12 January.

To decide with Pat:
- Companies that we miss: about 1,600 to 2,000 of the main group, nearly all in retail, industry and logistics. Those from two open registers are built as `agents/registers.py`, in their own pull request. France has such a list too, but it is outside our main countries.
- Public institutions in the main group, and large companies that the lead database calls consultants although they sell something else: each has its own pull request.
- The searches of lemlist need no new limit. From the evening of 1 January to the next morning the Finder used 1,290 of about 2,000 for companies that really waited, the photos took the rest, and filling committees took none. 300 are kept back already.
- 393 sources that are websites of other software houses and suppliers give nothing as news. They could be read once as a list of who buys such work.
- CV-Online in the Baltics, TechnoJobs and the stock exchange of Nasdaq Nordic: somebody has to read their terms in a browser.
Looked at and left: news searches by the names of our companies (144 companies, 1 true signal), shorter names of companies in headlines (5 hits, none right), other ways into SuccessFactors (its robots.txt says no, and 59 of 440 career pages lead there), iCIMS, Avature and Webcruiter (robots.txt or no answer).
Known limits of the data, from 50 companies read by hand: 7 have the country of one office and not of the company, 3 the wrong sector, 3 a size that is off by more than half. lemlist counts profiles, so its number is a lower limit.

## 9. The database: built, not live yet
History, one number for each person, Forget this person, topics, one search, less work in each run. Tried with invented data, also ten times as much as today. To do, in this order:
- Deploy the engine first, then the website. The first run fills the search and the numbers of the people, which takes some minutes once. **Done when** `Persons`, `Sent`, `Topics` and `Search` stand in the log without “failed”.
- **Done when** after a week the page History of a company shows every change of its state.
- Read 50 topics on company pages. **Done when** at least 45 are right. Else change `config/topics.json`.
- Look at the keys marked `check` in `person_keys`. On 1 January 2027 about 12 were expected.
- From Pat: the tab COMPANIES NOW on or off, the old copies away or not, more disk before the database is full, and how long we keep people whom we never wrote to. Ask a lawyer for the last one.
- The website still reads all signals into its memory to count them. That fits about four times as many as today into 512 MB. Before that, let the page Signals ask the database for one page at a time, or take a bigger server.

## Found in the review of 1 January 2027
Repaired the same day, each with a test: LinkedIn steps and launches did not ask about clients, deals, Skip or Never again; product stories of software companies from before the rule counted as needs; headlines and adverts that say the opposite; the old yes for lemlist (`clicked_until`); the second person got a turn although the first got nothing.
**Done when** the first run after the deploy says `marked: 19` under the clean-up.
Still to do, in this order:
- Double companies: done on 1 January 2027. Legal forms and a country or a branch at the end of a name are understood (`LAST` and `at_home` in `engine/text.py`), and `join` in `config/clean_up.json` makes one of each of 28 double entries (`engine/join.py`). **Done when** the first run says `companies joined: 28`. The rows that those entries have in the Google Sheet stay: nobody should delete them before the number of a deleted row is no longer given out again.
- Done on 1 January 2027, each with a test: new double companies are joined by themselves in every run (`auto` in `engine/join.py`); one word in a headline that is part of a longer name, or an abbreviation, waits until the Checker saw the company on the page (`vague` in `agents/matcher.py`); a number in the Google Sheet is never given twice, and two facts from one page are two rows; approved texts of a company that is not Ready now are neither counted nor sent (`on_hold` in `engine/message.py`); a step that fails three times in a row, or does not start any more, is an alarm (`quiet` in `engine/alarm.py`). **Done when** a week passed without a double company in the list of new ones.
- The way of a new company to Ready, repaired on 1 January 2027: a job list counts as fresh as long as the adverts stand there (`still_open`), the Checker finds the website of a new company on the page that names it and asks again when the website comes later, the look-up starts with the best reason of today and one bad answer no longer stops it, more towns, job titles and headlines are known, summer jobs do not count, the AI Reader picks the country from a list, and a notice about cookies no longer takes the place of a text. **Done when** 10 of the next 50 new companies that do not only buy by tender are Ready, and 35 of 50 new signals are right.
- The free search for people by itself is on again since 1 January 2027, for companies that are held up only by a missing person (`per_run` under `auto` in `config/find_people.json`). **Done when** the log line `Nobody` no longer says `not looked for yet`, and Pat looked at 10 of the people it brought.
- What held companies up on the evening of 1 January 2027, repaired with tests (`tests/test_blockers.py`): the Writer stops after 30 minutes and the Google Sheet has its turn before it, two pages of one company are no question any more, lemlist is asked without the legal form, a tiny wrong page is not taken, and a page may use the short name. **Done when** two runs in a row end within the hour and fewer than 150 companies wait for a person.
- For Pat to decide: emails outside the United Kingdom and Sweden (198 Ready companies have a checked address there), more than 10 address searches a day with treg, and when the paused campaigns start.
- Career pages, blogs and websites of companies that we found, built on 1 January 2027 because Pat asked for it: the website that lemlist knows is saved after a look at its start page (log line `Sites`), and the Watcher follows 866 career pages and 381 blogs that it knew and did not read. **Done when** they were read for 4 days, and Pat looked at 10 signals that came from them.
- Poor lists of people get longer by themselves since 1 January 2027, because Pat asked for it and the search is free: 3,692 companies with a signal have an empty role and were never looked up. **Done when** the log line `Finder` says `committees to fill: 0`, in about two weeks, because lemlist allows about 2,000 searches a day.

## Large companies from public registers, 2 January 2027
Built with tests, the merge is Pat's yes. `agents/registers.py` reads two free and open registers once a month: the gender pay gap file of the United Kingdom and the company register of Norway. Tried on a copy of the database: 309 companies from the first and 47 from the second would come in, 110 of them with a website. 621 others were left out because we have them, or a part of their group, and 2,264 because their code says nothing about their work (head offices, care, building, staffing).
- The size is the lowest number of the band in the register, so it is never too high. The name of the person who signs the British report is not read.
- Those without a website are looked up in lemlist by name (`LISTED` in `agents/firms.py`), after the companies that have a signal. That takes about 35 searches once.
- They are not written into the Google Sheet: `origins` in `config/sheet.json` does not name them. Pat decides.
- **Done when** the log line `Registers` says `uk added` and `norway added`, 200 of them have a website after a week, and 20 have a first signal after two weeks. Read 20 by hand: at most 2 may be a company that we had already.
