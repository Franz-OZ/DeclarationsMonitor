-- Declarations Monitor: Postgres 18 schema.
--   raw: original JSON, every version, plus the sync log. Used only by the sync job.
--   app: cleaned data the website reads.
begin;

create extension if not exists pg_trgm;
create schema raw;
create schema app;
revoke all on schema raw from public;

-- ---------- raw ----------

create table raw.sync_run (
  id           bigint generated always as identity primary key,
  started_at   timestamptz not null default now(),
  finished_at  timestamptz,
  status       text not null default 'running' check (status in ('running', 'ok', 'failed')),
  fetched      integer not null default 0,
  new_count    integer not null default 0,
  changed      integer not null default 0,
  error        text,
  site_total   integer  -- declarations on the site that this run accounted for; the next update compares with it
);

-- One row per distinct version of a declaration. The source keeps no history.
create table raw.declaration_version (
  declaration_id integer not null,
  content_hash   text not null,
  body           jsonb not null,
  first_seen_at  timestamptz not null default now(),
  last_seen_at   timestamptz not null default now(),
  primary key (declaration_id, content_hash)
);

-- ---------- app: who ----------

create table app.person (
  id         bigint generated always as identity primary key,
  first_name text not null,
  last_name  text not null
);
create index on app.person using gin ((first_name || ' ' || last_name) gin_trgm_ops);

-- The source has no person id, so name + birth date is the key.
-- Several identities can point at one person, which is how wrong splits are merged.
create table app.person_identity (
  first_name text not null,
  last_name  text not null,
  birth_date date not null,
  person_id  bigint not null references app.person (id),
  primary key (first_name, last_name, birth_date)
);
create index on app.person_identity (person_id);

create table app.organisation (
  id   bigint generated always as identity primary key,
  name text not null unique
);

create table app.declaration (
  id              integer primary key,            -- the source's own Id
  person_id       bigint not null references app.person (id),
  organisation_id bigint not null references app.organisation (id),
  position        text not null,
  submitted_on    date not null,
  edited_on       date,
  birth_place     text
);
create index on app.declaration (person_id, submitted_on desc);
create index on app.declaration (organisation_id);
create index on app.declaration (submitted_on desc);

create table app.family_member (
  declaration_id integer not null references app.declaration (id) on delete cascade,
  member_no      smallint not null,               -- order within the declaration, from 1
  first_name     text not null,
  last_name      text not null,
  relationship   text not null,
  birth_date     date,
  birth_place    text,
  comment        text,
  primary key (declaration_id, member_no)
);
create index on app.family_member using gin ((first_name || ' ' || last_name) gin_trgm_ops);

-- ---------- app: what they declared ----------
-- owner:    'declarant', 'relative', or 'unknown' when no name matched.
-- owner_no: which family member owns it, when owner is 'relative'.
-- currency: null when the source gave none (seen only with an amount of 0).

create table app.property (
  id             bigint generated always as identity primary key,
  declaration_id integer not null references app.declaration (id) on delete cascade,
  owner          text not null check (owner in ('declarant', 'relative', 'unknown')),
  owner_no       smallint,
  kind           text not null,
  address        text,
  area           numeric,
  share_pct      numeric,
  acquired_how   text,
  acquired_on    date,                            -- null when only the year is known
  acquired_year  smallint,
  price          numeric,
  currency       text,
  in_georgia     boolean,
  buildings      text,
  comment        text,
  foreign key (declaration_id, owner_no) references app.family_member (declaration_id, member_no)
);

create table app.property_co_owner (
  property_id bigint not null references app.property (id) on delete cascade,
  first_name  text,
  last_name   text,
  share_pct   numeric
);
create index on app.property_co_owner (property_id);
create index on app.property using gin (address gin_trgm_ops);

create table app.movable (
  id             bigint generated always as identity primary key,
  declaration_id integer not null references app.declaration (id) on delete cascade,
  owner          text not null check (owner in ('declarant', 'relative', 'unknown')),
  owner_no       smallint,
  kind           text not null,
  details        text,
  share_pct      numeric,
  acquired_how   text,
  acquired_on    date,
  acquired_year  smallint,
  price          numeric,
  currency       text,
  comment        text,
  foreign key (declaration_id, owner_no) references app.family_member (declaration_id, member_no)
);

create table app.bank_account (
  id             bigint generated always as identity primary key,
  declaration_id integer not null references app.declaration (id) on delete cascade,
  owner          text not null check (owner in ('declarant', 'relative', 'unknown')),
  owner_no       smallint,
  bank           text not null,
  kind           text,
  is_debt        boolean not null,                -- source Type 2
  amount         numeric not null,
  currency       text,
  comment        text,
  foreign key (declaration_id, owner_no) references app.family_member (declaration_id, member_no)
);

create table app.cash (
  id             bigint generated always as identity primary key,
  declaration_id integer not null references app.declaration (id) on delete cascade,
  owner          text not null check (owner in ('declarant', 'relative', 'unknown')),
  owner_no       smallint,
  amount         numeric not null,
  currency       text,
  source         text,
  comment        text,
  foreign key (declaration_id, owner_no) references app.family_member (declaration_id, member_no)
);

create table app.job (
  id             bigint generated always as identity primary key,
  declaration_id integer not null references app.declaration (id) on delete cascade,
  owner          text not null check (owner in ('declarant', 'relative', 'unknown')),
  owner_no       smallint,
  employer       text not null,
  position       text,
  income         numeric not null,
  currency       text,
  started_on     date,
  ended_on       date,
  comment        text,
  foreign key (declaration_id, owner_no) references app.family_member (declaration_id, member_no)
);

create table app.contract (
  id              bigint generated always as identity primary key,
  declaration_id  integer not null references app.declaration (id) on delete cascade,
  owner           text not null check (owner in ('declarant', 'relative', 'unknown')),
  owner_no        smallint,
  kind            text not null,
  subject         text,
  agency          text,
  value           numeric,
  currency        text,
  direction       text not null check (direction in ('in', 'out')), -- source Type 1 / 2
  result          numeric,
  result_currency text,
  signed_on       date,
  effective_on    date,
  ends_on         date,
  ends_note       text,
  comment         text,
  foreign key (declaration_id, owner_no) references app.family_member (declaration_id, member_no)
);

create table app.gift (
  id             bigint generated always as identity primary key,
  declaration_id integer not null references app.declaration (id) on delete cascade,
  owner          text not null check (owner in ('declarant', 'relative', 'unknown')),
  owner_no       smallint,
  kind           text not null,
  value          numeric not null,
  currency       text,
  given_by       text,                            -- relationship of the giver
  comment        text,
  foreign key (declaration_id, owner_no) references app.family_member (declaration_id, member_no)
);

create table app.other_flow (
  id             bigint generated always as identity primary key,
  declaration_id integer not null references app.declaration (id) on delete cascade,
  owner          text not null check (owner in ('declarant', 'relative', 'unknown')),
  owner_no       smallint,
  kind           text not null,
  direction      text not null check (direction in ('in', 'out')),  -- source Type 1 / 2
  amount         numeric not null,
  currency       text,
  comment        text,
  foreign key (declaration_id, owner_no) references app.family_member (declaration_id, member_no)
);

create table app.business (
  id              bigint generated always as identity primary key,
  declaration_id  integer not null references app.declaration (id) on delete cascade,
  owner           text not null check (owner in ('declarant', 'relative', 'unknown')),
  owner_no        smallint,
  name            text not null,
  legal_form      text,
  role            text,
  address         text,
  registered_with text,
  registered_on   date,
  started_on      date,
  ended_on        date,
  ends_note       text,
  share_pct       numeric,
  income          numeric,
  income_currency text,
  comment         text,
  foreign key (declaration_id, owner_no) references app.family_member (declaration_id, member_no)
);
create index on app.business using gin (name gin_trgm_ops);

create table app.business_partner (
  business_id bigint not null references app.business (id) on delete cascade,
  name        text                                -- sometimes blank in the source
);
create index on app.business_partner (business_id);

create table app.linked_business (
  id                bigint generated always as identity primary key,
  declaration_id    integer not null references app.declaration (id) on delete cascade,
  name              text not null,
  legal_form        text,
  linked_name       text,
  linked_legal_form text,
  activity          text,
  share_pct         numeric
);

create table app.security (
  id             bigint generated always as identity primary key,
  declaration_id integer not null references app.declaration (id) on delete cascade,
  owner          text not null check (owner in ('declarant', 'relative', 'unknown')),
  owner_no       smallint,
  kind           text not null,
  issuer         text,
  quantity       numeric,
  nominal        numeric,
  currency       text,
  paid           numeric,
  paid_currency  text,
  acquired_how   text,
  acquired_year  text,
  comment        text,
  foreign key (declaration_id, owner_no) references app.family_member (declaration_id, member_no)
);

create index on app.property (declaration_id);
create index on app.movable (declaration_id);
create index on app.bank_account (declaration_id);
create index on app.cash (declaration_id);
create index on app.job (declaration_id);
create index on app.contract (declaration_id);
create index on app.gift (declaration_id);
create index on app.other_flow (declaration_id);
create index on app.business (declaration_id);
create index on app.linked_business (declaration_id);
create index on app.security (declaration_id);

-- ---------- app: political donations, from the State Audit Office (sync/donations.py) ----------

-- One row per personal or company number. The number is for matching only and must never reach the website.
create table app.donor (
  id         integer generated always as identity primary key,
  number     text not null unique,
  name       text not null,   -- as spelled in the newest donation
  legal_form text not null
);

create table app.party (
  id   integer generated always as identity primary key,
  name text not null unique
);

create table app.donation (
  id         bigint generated always as identity primary key,
  donor_id   integer not null references app.donor (id),
  donor_name text not null,   -- as spelled in this donation
  party_id   integer not null references app.party (id),
  donated_on date not null,
  amount     numeric not null,  -- lari
  kind       text not null,
  loaded_at  timestamptz not null default now()  -- a year is replaced whole, so the newest is the last update
);

create index on app.donation (donated_on);
create index on app.donation (donor_id);

commit;
