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
create table if not exists runs (id integer primary key, agent text not null, started text not null, ended text, numbers text default '{}');
-- who we could write to, from the lead database
create table if not exists people (
  id text primary key, account_id text not null, first text not null default '', last text not null default '', title text not null default '', team text not null default '', level text not null default '', country text not null default '',
  linkedin text not null default '', email text not null default '', email_state text not null default '', from_signal text not null default '', for_link text not null default '', why text not null default '', suppressed integer not null default 0);
create index if not exists people_account on people(account_id);
-- what was checked in Pipedrive and lemlist. An empty state means: checked, nothing stands in the way
create table if not exists blocks (account_id text primary key, company text not null, state text not null default '', why text not null default '', until text not null default '', checked_at text not null);
-- one line per company, written by the Closer in every run
create table if not exists outreach (account_id text primary key, state text not null, score real not null, person text not null default '', line text not null, made_at text not null default current_timestamp);
-- what a person decided on the website. It counts only for the person who was shown
create table if not exists decisions (account_id text primary key, person text not null, decision text not null default '', note text not null default '', at text not null default current_timestamp);
