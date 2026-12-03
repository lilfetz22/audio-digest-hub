-- Research Triage: per-paper triage decisions, notes, and recurring themes.
-- Idempotent: safe to re-run if an earlier attempt partially applied.

create table if not exists public.paper_triage (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  paper_url text not null,
  paper_date date not null,
  title text not null,
  tier text not null check (tier in ('deep_dive','summary')),
  focus_tags text[] not null default '{}',
  status text not null check (status in ('learn','later','skip')),
  note_problem text,
  note_mechanism text,
  note_so_what text,
  teach_exec text,
  teach_technical text,
  learned_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (user_id, paper_url)
);

create table if not exists public.research_themes (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  name text not null,
  summary text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (user_id, name)
);

create table if not exists public.paper_triage_themes (
  triage_id uuid not null references public.paper_triage(id) on delete cascade,
  theme_id uuid not null references public.research_themes(id) on delete cascade,
  primary key (triage_id, theme_id)
);

alter table public.paper_triage enable row level security;
alter table public.research_themes enable row level security;
alter table public.paper_triage_themes enable row level security;

-- paper_triage: owner-only
drop policy if exists "Users can view their own triage" on public.paper_triage;
create policy "Users can view their own triage" on public.paper_triage
  for select using (auth.uid() = user_id);

drop policy if exists "Users can create their own triage" on public.paper_triage;
create policy "Users can create their own triage" on public.paper_triage
  for insert with check (auth.uid() = user_id);

drop policy if exists "Users can update their own triage" on public.paper_triage;
create policy "Users can update their own triage" on public.paper_triage
  for update using (auth.uid() = user_id) with check (auth.uid() = user_id);

drop policy if exists "Users can delete their own triage" on public.paper_triage;
create policy "Users can delete their own triage" on public.paper_triage
  for delete using (auth.uid() = user_id);

-- research_themes: owner-only
drop policy if exists "Users can view their own themes" on public.research_themes;
create policy "Users can view their own themes" on public.research_themes
  for select using (auth.uid() = user_id);

drop policy if exists "Users can create their own themes" on public.research_themes;
create policy "Users can create their own themes" on public.research_themes
  for insert with check (auth.uid() = user_id);

drop policy if exists "Users can update their own themes" on public.research_themes;
create policy "Users can update their own themes" on public.research_themes
  for update using (auth.uid() = user_id) with check (auth.uid() = user_id);

drop policy if exists "Users can delete their own themes" on public.research_themes;
create policy "Users can delete their own themes" on public.research_themes
  for delete using (auth.uid() = user_id);

-- paper_triage_themes: a link is yours only if BOTH sides are yours
drop policy if exists "Users can view their own triage-theme links" on public.paper_triage_themes;
create policy "Users can view their own triage-theme links" on public.paper_triage_themes
  for select using (
    exists (select 1 from public.paper_triage t where t.id = triage_id and t.user_id = auth.uid())
  );

drop policy if exists "Users can create their own triage-theme links" on public.paper_triage_themes;
create policy "Users can create their own triage-theme links" on public.paper_triage_themes
  for insert with check (
    exists (select 1 from public.paper_triage t where t.id = triage_id and t.user_id = auth.uid())
    and exists (select 1 from public.research_themes r where r.id = theme_id and r.user_id = auth.uid())
  );

drop policy if exists "Users can delete their own triage-theme links" on public.paper_triage_themes;
create policy "Users can delete their own triage-theme links" on public.paper_triage_themes
  for delete using (
    exists (select 1 from public.paper_triage t where t.id = triage_id and t.user_id = auth.uid())
  );
