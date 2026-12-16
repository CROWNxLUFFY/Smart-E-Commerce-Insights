-- Run separately in each environment before deploying Phase 1.
-- No changes to historical objects or storage schema.
create table if not exists public.mi_datasets (
    object_name text primary key check (object_name ~ '^managed/[0-9a-f-]{36}\.csv$'),
    expires_at timestamptz not null default (now() + interval '24 hours')
);
create index if not exists mi_datasets_expiry_idx on public.mi_datasets (expires_at);
alter table public.mi_datasets enable row level security;
revoke all on public.mi_datasets from public, anon, authenticated;
grant select, insert, update, delete on public.mi_datasets to service_role;

create table if not exists public.mi_rate_limits (
    client_hash text not null check (client_hash ~ '^[0-9a-f]{64}$'),
    action text not null check (action in ('upload','analytics','cleanup')),
    window_start timestamptz not null,
    count integer not null check (count > 0),
    primary key (client_hash, action, window_start)
);
create index if not exists mi_rate_limits_window_idx on public.mi_rate_limits (window_start);
alter table public.mi_rate_limits enable row level security;
revoke all on public.mi_rate_limits from public, anon, authenticated;
grant select, insert, update, delete on public.mi_rate_limits to service_role;

create or replace function public.mi_consume_rate_limit(p_key text, p_action text)
returns jsonb language plpgsql security invoker set search_path = ''
as $$
declare
    seconds integer;
    max_count integer;
    moment timestamptz := clock_timestamp();
    bucket timestamptz;
    used integer;
begin
    case p_action
        when 'upload' then seconds := 3600; max_count := 8;
        when 'analytics' then seconds := 60; max_count := 30;
        when 'cleanup' then seconds := 600; max_count := 1;
        else raise exception 'invalid action';
    end case;
    bucket := to_timestamp(floor(extract(epoch from moment) / seconds) * seconds);
    insert into public.mi_rate_limits as limits (client_hash, action, window_start, count)
    values (p_key, p_action, bucket, 1)
    on conflict (client_hash, action, window_start) do update
        set count = limits.count + 1 where limits.count < max_count
    returning count into used;
    return jsonb_build_object('allowed', used is not null,
        'retry_after', greatest(1, ceil(extract(epoch from (bucket + seconds * interval '1 second' - moment)))::integer));
end;
$$;
revoke all on function public.mi_consume_rate_limit(text,text) from public, anon, authenticated;
grant execute on function public.mi_consume_rate_limit(text,text) to service_role;
