-- One row for each day the council's page was visited (see functions/council-page).
-- The day is the key, so a day can have only one row, and so only one visit.
create table public.council_visits (
  day date primary key,      -- the date in Melbourne
  visited_at timestamptz,    -- when the page was asked; empty while a visit is under way
  status integer,            -- the council's answer: 200 is fine, 403 is "not allowed"; empty if none came
  problem text,              -- what went wrong, in words; empty if nothing did
  html text                  -- the page as it came, kept for the newest day only
);

-- Only the function's own key may read or change it. With row level security on
-- and no policy, the public key sees nothing here.
alter table public.council_visits enable row level security;
revoke all on public.council_visits from anon, authenticated;
grant select, insert, update on public.council_visits to service_role;
