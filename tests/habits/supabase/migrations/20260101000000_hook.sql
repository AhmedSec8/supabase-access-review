-- Supabase asks this for what stands in a token. Most apps add nothing. One of the apps here puts something else in its place.
create schema hooks;
grant usage on schema hooks to supabase_auth_admin;
create function hooks.token(event jsonb) returns jsonb language sql stable as $$ select event $$;
revoke execute on function hooks.token from public, anon, authenticated;
grant execute on function hooks.token to supabase_auth_admin;
-- One of the apps offers this instead of public.
create schema api;
