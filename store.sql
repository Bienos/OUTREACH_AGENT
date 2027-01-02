-- The hand-over point between the two agents. Works in SQLite now and in Postgres (Supabase) later.
create table if not exists accounts (
  id text primary key, name text not null, country text default '', sector text default '', people integer, website text default '',
  origin text not null default 'lead database', state text not null default 'known',   -- known | new: fill in details
  aliases text default '[]', added_at text not null default current_timestamp);
create table if not exists sources (
  id text primary key, name text not null, reader text not null, address text not null, account_id text references accounts(id),
  country text default '', kind text default '', every_hours integer not null default 24, active integer not null default 1,
  next_at text not null default '1970-01-01', last_at text, last_state text default '', fails integer not null default 0,
  read_count integer not null default 0, find_count integer not null default 0);
create index if not exists sources_due on sources(active, next_at);
create table if not exists seen (source_id text not null, item text not null, first_at text not null default current_timestamp, primary key (source_id, item));
-- what the Searcher found and the Matcher has to take
create table if not exists finds (
  id integer primary key, source_id text not null references sources(id), item text not null, title text not null, body text default '', link text default '',
  published text default '', company text default '', company_country text default '', signal text not null, proof text default '',
  state text not null default 'waiting',        -- waiting | taken | matched | new company | needs reader | dropped
  note text default '', tries integer not null default 0, taken_at text, found_at text not null default current_timestamp,
  unique (source_id, item, signal));
create index if not exists finds_waiting on finds(state, id);
-- what the Matcher saved
create table if not exists signals (
  id integer primary key, account_id text not null references accounts(id), signal text not null, title text not null, body text default '', proof text default '',
  link text default '', published text default '', source_id text, find_id integer unique references finds(id),
  how text default '', sure text not null default 'likely', fits text default '', fits_why text default '', points real, state text not null default 'new', saved_at text not null default current_timestamp);
create index if not exists signals_account on signals(account_id, signal);
create table if not exists proofs (signal_id integer not null references signals(id), link text not null, source_id text, primary key (signal_id, link));
-- what the Checker saw when it opened the link of a signal from the sheet
create table if not exists checks (signal_id integer primary key references signals(id), state text not null, note text not null default '', words text not null default '', tries integer not null default 1, at text not null default current_timestamp);
-- the adverts that stand on a career page now (agents/careers.py), so that each one is opened only once
create table if not exists adverts (source_id text not null, item text not null, data text not null, primary key (source_id, item));
-- the last day on which the adverts behind a signal stood on the job list of the company (agents/searcher.py). The signal is as fresh as this day
create table if not exists still_open (signal_id integer primary key references signals(id), at text not null);
-- which of the second links in 'proofs' the Checker opened, because the first one proved nothing
create table if not exists proof_checks (signal_id integer not null references signals(id), link text not null, state text not null, at text not null default current_timestamp, primary key (signal_id, link));
-- fresh news that no rule took although the title sounds like our topics. A few from each run, for a person to look at on Checks
create table if not exists to_sort (link text primary key, source_id text not null, title text not null, body text not null default '', published text not null default '', state text not null default 'new', tries integer not null default 0, at text not null default current_timestamp);
-- adverts that no word rule understood, for the Advert reader (agents/advert_reader.py). Only their telling sentences. A row goes when the advert is gone. state: new | read | found | no answer
create table if not exists to_read (source_id text not null, item text not null, title text not null, body text not null default '', link text not null default '', published text not null default '', state text not null default 'new', tries integer not null default 0, at text not null default current_timestamp, primary key (source_id, item));
-- how strong the AI called a change in a job advert, 1 to 10 (agents/advert_reader.py). The points of the signal are multiplied with it. A signal without a row here counts in full
create table if not exists grades (find_id integer primary key references finds(id), grade integer not null);
create table if not exists silent (source_id text primary key, times integer not null default 1);
create table if not exists left_out (link text primary key, title text not null, source text not null default '', country text not null default '', published text not null default '', day text not null);
create table if not exists runs (id integer primary key, agent text not null, started text not null, ended text, numbers text default '{}');
-- people, blocks, contacts and signal_details come from the private files in data/ (python3 run.py people data/)
create table if not exists people (
  id text primary key, account_id text not null references accounts(id), first text not null default '', last text not null default '', title text not null default '', team text not null default '',
  level text not null default '', country text not null default '', linkedin text not null default '', email text not null default '', email_state text not null default '', since text not null default '',
  may_write text not null default 'yes', why_not text not null default '', search text not null default '', added_at text not null default current_timestamp);   -- may_write = no: never write to this person
create index if not exists people_account on people(account_id);
-- which profiles, addresses and ids belong to one human (engine/persons.py). person_id: the id of their first row in 'people'. kind: id | linkedin | email. sure: yes | check (two keys lead to different people, a person has to look)
create table if not exists person_keys (kind text not null, value text not null, person_id text not null, source text not null default '', sure text not null default 'yes', at text not null default current_timestamp, primary key (kind, value));
create index if not exists person_keys_person on person_keys(person_id);
-- where somebody works and worked, as far as our own rows say. row_id: their row in 'people'. until: '' as long as it is so
create table if not exists jobs (row_id text not null, person_id text not null, account_id text not null references accounts(id), title text not null default '', since text not null default '', until text not null default '', seen_at text not null, primary key (row_id, account_id, title, seen_at));
create index if not exists jobs_person on jobs(person_id);
-- emails and profiles that must never be contacted, also when the person is not in 'people'. Who was forgotten (engine/persons.py) has the note 'Forgotten on request'
create table if not exists blocks (kind text not null, value text not null, note text not null default '', source text not null default '', added_at text not null default current_timestamp, primary key (kind, value));   -- kind: email | linkedin | contact (their number in lemlist, only for who was forgotten)
create table if not exists contacts (
  id integer primary key, account_id text not null references accounts(id), person text not null default '', kind text not null, date text not null default '', what text not null default '', source text not null default '',
  unique (account_id, person, kind, date, what));                                   -- kind: written | campaign | open deal | client | in talks | colleague
-- every message of the last days as lemlist has it: who wrote, to whom, about what and in which campaign. The Guard writes it again with each check. 'contacts' decides who is left alone, this is only for the screen. id: the activity in lemlist
create table if not exists wrote (
  id text not null, account_id text not null references accounts(id), person text not null default '', name text not null default '', title text not null default '', sender text not null default '', way text not null default 'Email',
  subject text not null default '', campaign text not null default '', date text not null, primary key (id, account_id));   -- person: the email, in small letters. sender: our colleague
-- where each of these messages stands in its campaign, written together with 'wrote'. step: the step in lemlist. paused: 1 when lemlist has paused this person
create table if not exists touches (id text primary key, contact_id text not null default '', campaign_id text not null default '', lead_id text not null default '', step text not null default '', paused integer not null default 0);
create index if not exists touches_contact on touches(contact_id);
-- what each message said, without the signature, read back from lemlist by agents/letters.py. Empty: lemlist does not have the text any more
create table if not exists letters (id text primary key, text text not null default '', at text not null default current_timestamp);
-- the steps of a campaign that reach the person, in their order, as JSON. Empty: the campaign has branches, so nobody can say how many there are
create table if not exists plans (campaign_id text primary key, steps text not null default '[]', at text not null default current_timestamp);
-- more about the signals that came from the sheet
create table if not exists signal_details (
  signal_id integer primary key references signals(id), account_id text not null, category text not null default '', text text not null default '', means text not null default '', proof text not null default '', can_use text not null default '',
  fits text not null default '', country text not null default '', person text not null default '', title text not null default '', sure text not null default '', why text not null default '', linkedin text not null default '',
  email text not null default '', ask text not null default '', offer text not null default '', watch text not null default '');
-- who has a say. A row by Pat always wins over the rules. state: in | out | left (left the company)
create table if not exists committee (
  account_id text not null references accounts(id), person text not null, role text not null, chosen_by text not null default 'rules', state text not null default 'in', note text not null default '', at text not null default current_timestamp,
  primary key (account_id, role, person));
create table if not exists signal_reviews (signal_id integer primary key references signals(id), answer text not null, note text not null default '', at text not null default current_timestamp);   -- right | wrong company | not a real reason
-- one saved line per company for the list, worked out by engine/company.py. It can always be made again
create table if not exists lines (
  account_id text primary key references accounts(id), name text not null, country text not null default '', sector text not null default '', people integer, search text not null default '', signals integer not null default 0,
  state text not null, state_why text not null default '', score integer, fits text not null default 'unknown', kinds text not null default '', best text not null default '', best_text text not null default '', best_date text not null default '',
  seats text not null default '00000', last_contact text not null default '', new_at text not null default '', at text not null default current_timestamp);
create index if not exists lines_score on lines(signals, score);
-- the same company under another entry, which has the people. Worked out by engine/same.py together with 'lines'
create table if not exists same_company (account_id text primary key references accounts(id), other_id text not null references accounts(id), how text not null default '');
-- one line per company, for the Outreach page. Written together with 'lines', by the same code
create table if not exists outreach (account_id text primary key, state text not null, score real not null, person text not null default '', line text not null, made_at text not null default current_timestamp);
-- what a person decided on the website. It counts only for the person who was shown
create table if not exists decisions (account_id text primary key, person text not null, decision text not null default '', note text not null default '', at text not null default current_timestamp);
-- how this person is written to: both | email | linkedin. No row: everything that is possible
create table if not exists ways (account_id text primary key, person text not null, way text not null, at text not null default current_timestamp);
-- when somebody last looked in Pipedrive and lemlist for this company. Without a fresh look it is never Ready
create table if not exists company_checks (account_id text primary key references accounts(id), checked_at text not null);
-- one set of texts for one person and one signal, written after Pat approved the person. fields: the texts now, first: as they were written. Nothing leaves without approved_at
create table if not exists messages (
  id integer primary key, account_id text not null references accounts(id), person text not null, signal_id text not null default '', kind text not null default '', country text not null default '', route text not null default '',
  given text not null default '{}', fields text not null default '{}', first text not null default '{}', uses text not null default '[]', problems text not null default '[]',
  state text not null default 'draft', note text not null default '', tries integer not null default 0, made_at text not null default current_timestamp, approved_at text not null default '', sent_at text not null default '', lead_id text not null default '', team text not null default '', linkedin text not null default '',
  unique (account_id, person, signal_id));                                          -- state: draft | needs pat | again | approved | sending | in lemlist | by hand | old. linkedin: '' | helper (given to Linked Helper) | invited | written | written2 (the second message) | left
-- whom somebody sent with the button on Send. Only these people are launched in lemlist, and only with the texts that were approved then: a set that is approved again needs a new press. state: asked | done | no. say: why not yet, or why not
create table if not exists launches (message_id integer primary key, approved_at text not null, state text not null default 'asked', say text not null default '', asked_at text not null default current_timestamp, done_at text not null default '');
-- campaigns that somebody put into lemlist from the page Send (agents/pusher.py), the newest of a box counts. plan: the steps as they were then. steps: {step in lemlist: the number of the email}. state: asked | busy | done | failed. live: yes when people go into it. say: what is missing, or what went wrong
create table if not exists pushed (id integer primary key, box text not null, plan text not null, campaign_id text not null default '', name text not null default '', steps text not null default '{}', state text not null default 'asked', live text not null default '', say text not null default '', asked_at text not null default current_timestamp, done_at text not null default '');
-- which campaign a person went into. linkedin: 1 when lemlist does the LinkedIn steps too, then nobody does them by hand
create table if not exists placed (message_id integer primary key, campaign_id text not null, linkedin integer not null default 0);
-- the day of each LinkedIn step that Pat pressed on Messages, so that the second message can come a week after the first
create table if not exists linkedin_steps (message_id integer not null, step text not null, at text not null, primary key (message_id, step));
-- answers that came in through lemlist. preview: the first words, that is all lemlist gives. text: what Pat pasted
create table if not exists replies (
  id text primary key, account_id text not null default '', first text not null default '', last text not null default '', email text not null default '', linkedin text not null default '', company text not null default '', campaign text not null default '', channel text not null default '',
  at text not null, preview text not null default '', text text not null default '', kind text not null default 'read', kind_by text not null default 'rules', state text not null default 'open', note text not null default '');   -- state: open | done
-- the whole conversation with everyone who answered, both sides, as it stands in lemlist. id: the same as in 'replies' when it is an answer. side: them | us
create table if not exists mails (id text primary key, contact_id text not null, side text not null, way text not null default 'Email', at text not null, subject text not null default '', text text not null default '');
create index if not exists mails_contact on mails(contact_id, at);
-- what they wrote with the fonts, sizes and colours of their email, cleaned by engine/letter.py. Only for the screen, the engine reads the plain text in 'mails'
create table if not exists pages (mail_id text primary key, page text not null default '');
-- which of our mailboxes an answer came to. A reply leaves from there
create table if not exists boxes (reply_id text primary key, email text not null default '');
-- replies that Pat sent from the website. Written down before they go out, so that nobody gets one twice
create table if not exists outbox (reply_id text primary key, state text not null, text text not null default '', mailbox text not null default '', note text not null default '', at text not null default current_timestamp);   -- state: sending | sent | failed | unsure
-- each time the AI helped with a reply, for the page AI use
create table if not exists drafts (id integer primary key, reply_id text not null, numbers text not null default '{}', at text not null default current_timestamp);
-- campaigns from Pat's own words (agents/planner.py). words: what he said, plan: what the AI made of it and Pat changed, asks: what is still open, numbers: what the AI used. state: draft | on | off
create table if not exists ideas (id integer primary key, words text not null, plan text not null default '{}', asks text not null default '{}', state text not null default 'draft', numbers text not null default '{}', at text not null default current_timestamp);
-- whom Pat put into such a campaign. It counts only for this person
create table if not exists idea_people (account_id text primary key references accounts(id), idea_id integer not null references ideas(id), person text not null, at text not null default current_timestamp);
-- one state and one next date per company we are in touch with
create table if not exists talks (account_id text primary key references accounts(id), state text not null, next_at text not null default '', why text not null default '', by_who text not null default 'rules', at text not null default current_timestamp);
create table if not exists meetings (
  id integer primary key, account_id text not null references accounts(id), person text not null default '', name text not null default '', day text not null, clock text not null default '', state text not null default 'booked', notes text not null default '', crm text not null default '',
  at text not null default current_timestamp);                                      -- state: booked | held | missed | cancelled. crm: '' | asked | writing | logged | failed
-- every lemlist campaign that runs or was stopped, with everyone in it and what happened to them. Read from lemlist every few hours, it can always be read again
create table if not exists campaigns (id text primary key, name text not null, status text not null default '', created_at text not null default '', at text not null default current_timestamp);
create table if not exists campaign_people (
  campaign_id text not null references campaigns(id), lead_id text not null, account_id text not null default '', first text not null default '', last text not null default '', email text not null default '', linkedin text not null default '', company text not null default '', title text not null default '',
  result text not null default 'waiting', events text not null default '[]', last_at text not null default '', primary key (campaign_id, lead_id));
-- what lemlist sent in the last days, per campaign and per mailbox. Counted again every day
create table if not exists sending (kind text not null, value text not null, name text not null default '', status text not null default '', sent integer not null default 0, bounced integer not null default 0, stopped integer not null default 0, replied integer not null default 0, at text not null default current_timestamp, primary key (kind, value));

-- what new companies say about themselves in the texts we read, with the words that prove it. Written by engine/facts.py
create table if not exists facts (account_id text not null references accounts(id), field text not null, value text not null, words text not null default '', link text not null default '', at text not null default current_timestamp, primary key (account_id, field));
-- which pages the Checker opened to fetch the text of a new signal. Apart from 'checks', which says if the page proves the company
create table if not exists texts (signal_id integer primary key references signals(id), state text not null, note text not null default '', tries integer not null default 1, at text not null default current_timestamp);
-- small things Pat writes once on the website, such as the footer of the emails
-- the pages of a company that the Watcher found on its website (agents/watcher.py). source_id is empty when the engine only keeps the link
create table if not exists places (account_id text not null references accounts(id), kind text not null, address text not null, source_id text not null default '', at text not null default current_timestamp, primary key (account_id, address));
-- when the Watcher looked at a company: read | said no | no answer
create table if not exists watched (account_id text primary key references accounts(id), state text not null, at text not null default current_timestamp);
create table if not exists settings (name text primary key, value text not null default '', at text not null default current_timestamp);
-- the logo of a company, from its own website (agents/logos.py). data: the picture in base64. state: found | none | said no | no answer
create table if not exists logos (account_id text primary key references accounts(id), site text not null, state text not null, note text not null default '', kind text not null default '', data text not null default '', tries integer not null default 1, at text not null default current_timestamp);
-- photos of everyone on Leads who may be written to (agents/faces.py). Personal data: a row is deleted as soon as we may not write to the person any more. slug: the last part of their LinkedIn address. state: found | none | said no (to this photo) | no answer
create table if not exists faces (slug text primary key, state text not null, kind text not null default '', data text not null default '', at text not null default current_timestamp);
-- people that the button Find people brought (agents/finder.py). They stand in 'people' too, with an id that starts with found:. source: where from, link: the profile or the page, words: the sentence that proves it when it was a page
create table if not exists found_people (person_id text primary key, source text not null, link text not null default '', headline text not null default '', about text not null default '', words text not null default '', at text not null default current_timestamp);
-- each time somebody pressed that button. what: people (lemlist, free) | web (AI). company_id: which company it is in lemlist. note: what the page shows, numbers: searches and cost. state: busy | done | choose | no company | failed
create table if not exists lookups (id integer primary key, account_id text not null references accounts(id), what text not null, state text not null, company_id text not null default '', note text not null default '{}', numbers text not null default '{}', at text not null default current_timestamp);
create index if not exists lookups_account on lookups(account_id, id);
-- the lead database as Pat dropped it on the website, packed, until the engine has loaded it (agents/leads.py)
create table if not exists uploads (id integer primary key, kind text not null, data text not null, state text not null default 'waiting', say text not null default '', at text not null default current_timestamp, done_at text not null default '');   -- state: waiting | done | failed | replaced
-- addresses that came back from Pat's own tool (agents/emails.py). A newer lead database that does not have them yet must not delete them. state: Verified | Unverified
create table if not exists found_emails (person_id text primary key, email text not null, state text not null, at text not null default current_timestamp);
-- who went to Clay for an email address (agents/clay.py). state: ticking, sent, or what Clay said. Nobody goes twice, because each one costs credits
create table if not exists clay (person_id text primary key, theirs text not null, state text not null, at text not null default current_timestamp, answered_at text not null default '');
-- whose email address treg was asked for (agents/treg.py). state: asking | later | verified | or why there is none. cost: millionths of a US dollar, and the most it can be while nobody knows. Nobody is asked for twice
create table if not exists treg (person_id text primary key, state text not null, cost integer not null default 0, at text not null default current_timestamp);
-- which row of the global Google Sheet belongs to which of our rows (agents/sheet.py). tab: accounts | leads | signals. ours: our id, theirs: the id in the sheet. state: writing | added | known (it was there before)
create table if not exists sheet_rows (tab text not null, ours text not null, theirs text not null, state text not null, at text not null default current_timestamp, primary key (tab, ours));
-- what a person says about their work on LinkedIn, as lemlist's people database has it (agents/profiles.py). Personal data: deleted when we may not write to the person, or when nobody needs it any more. slug: the last part of their LinkedIn address. jobs: [{title, company, from, to, text}]
create table if not exists profiles (slug text primary key, headline text not null default '', about text not null default '', place text not null default '', skills text not null default '[]', jobs text not null default '[]', at text not null default current_timestamp);
-- everything the website counted last, packed, so that it does not count again when it wakes up. It can always be counted again
create table if not exists counted (name text primary key, program text not null, data text not null, at text not null default current_timestamp);
-- what changed, when and by whom (engine/history.py). Written by triggers, only added to. Numbers of our rows, no names and no addresses. what: the table. who: the agent, website, or sheet
create table if not exists history (id integer primary key, at text not null default current_timestamp, account_id text not null default '', person text not null default '', what text not null, row_id text not null, field text not null, was text not null default '', now text not null default '', who text not null default '');
create index if not exists history_account on history(account_id, id);
create index if not exists history_row on history(what, row_id);
create index if not exists history_day on history(what, field, at);
create index if not exists history_person on history(person) where person <> '';
create index if not exists places_source on places(source_id) where source_id <> '';
create index if not exists signals_source on signals(source_id) where source_id is not null;
-- one row for everything that can be found with the search (engine/search.py). It is worked out from the other tables and can always be made again. kind: company | person | answer | signal | text | sent. ref: the id there. words: small letters without marks. mark: changes when the row has to be written again
create table if not exists searchable (kind text not null, ref text not null, account_id text not null default '', person text not null default '', title text not null default '', say text not null default '', day text not null default '', words text not null default '', mark text not null default '', primary key (kind, ref));
-- the rows of the tab COMPANIES NOW in the global Google Sheet (agents/sheet_now.py). person: whom the row shows. choice: what Pat wrote there, as we read it last. said: what the engine did with it
create table if not exists sheet_now (account_id text primary key references accounts(id), person text not null default '', choice text not null default '', said text not null default '', at text not null default current_timestamp);
-- signals of one company that are about the same matter (engine/topics.py). Worked out by rules, it can always be made again. id: the signal with the lowest number in it
create table if not exists topics (id integer primary key, account_id text not null references accounts(id), name text not null, first_day text not null default '', last_day text not null default '');
create index if not exists topics_account on topics(account_id);
create table if not exists signal_topics (signal_id integer primary key references signals(id), topic_id integer not null);
create index if not exists signal_topics_topic on signal_topics(topic_id);
-- companies whose line has to be worked out again, noted by triggers (engine/touched.py). '*': all of them. n: how often, so that a change in the meantime is not lost
create table if not exists touched (account_id text primary key, n integer not null default 1);
