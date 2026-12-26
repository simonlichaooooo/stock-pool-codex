-- 市场洞察自选和备注。请在项目的 Supabase SQL Editor 中完整执行，可重复执行。
begin;

create table if not exists public.market_insight_watchlists (
  user_id uuid primary key references auth.users(id) on delete cascade,
  codes text[] not null default '{}',
  notes jsonb not null default '{}'::jsonb check (jsonb_typeof(notes) = 'object'),
  revision bigint not null default 1 check (revision > 0),
  updated_at timestamptz not null default now()
);

alter table public.market_insight_watchlists enable row level security;
revoke all on public.market_insight_watchlists from public, anon, authenticated;
grant select, insert, update on public.market_insight_watchlists to authenticated;

drop policy if exists "Users manage own market watchlist" on public.market_insight_watchlists;
create policy "Users manage own market watchlist" on public.market_insight_watchlists
  for all to authenticated
  using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid()));

-- 同一账号的修改按版本提交，避免旧页面覆盖其他设备刚保存的备注。
create or replace function public.touch_market_insight_watchlist()
returns trigger language plpgsql set search_path = '' as $$
begin
  new.revision := old.revision + 1;
  new.updated_at := now();
  return new;
end;
$$;

drop trigger if exists touch_market_insight_watchlist on public.market_insight_watchlists;
create trigger touch_market_insight_watchlist
  before update on public.market_insight_watchlists
  for each row execute function public.touch_market_insight_watchlist();

notify pgrst, 'reload schema';
commit;
