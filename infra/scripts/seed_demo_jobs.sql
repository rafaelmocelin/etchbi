-- Seed the dev jobs queue with the scenario from the Jobs Page Redesign comp:
-- three incidents (one big, one auth, one widget-spec), live/queued/done work,
-- a lone unrelated failure, and a wall of scheduler sweeps.
--
-- error_code / error_fingerprint are deliberately left NULL so the preview
-- exercises the read-time classify() fallback for rows that predate the column.

BEGIN;

DELETE FROM jobs;

-- ── Incident 1 · warehouse unreachable (9 jobs, 6 gave up + 3 backing off) ──
INSERT INTO jobs (id, kind, payload, state, attempts, max_attempts, run_after, claimed_at, claimed_by, last_error, created_at, updated_at)
SELECT
  gen_random_uuid(),
  v.kind,
  v.payload::jsonb,
  v.state,
  v.attempts,
  3,
  CURRENT_TIMESTAMP + (v.next_in || ' seconds')::interval,
  NULL,
  NULL,
  E'asyncpg.exceptions.ConnectionDoesNotExistError: connection was closed in the middle of operation\n  host=warehouse.internal port=5432 db=analytics role=etchbi_ro\n  last successful query 14:01:58 · 212 attempts refused since',
  CURRENT_TIMESTAMP - (v.age_min || ' minutes')::interval,
  CURRENT_TIMESTAMP - (v.age_min || ' minutes')::interval + interval '32 seconds'
FROM (VALUES
  ('refresh_pin',              '{"workspace_id":"11111111-1111-1111-1111-111111111111","pin_id":"c14d110b-d9c9-4066-8147-18e8454e066c"}', 'failed',  3, 0,   4),
  ('refresh_pin',              '{"workspace_id":"11111111-1111-1111-1111-111111111111","pin_id":"bf0f199d-1e2c-405e-8e92-47e7b23df78a"}', 'failed',  3, 0,   4),
  ('refresh_pin',              '{"workspace_id":"11111111-1111-1111-1111-111111111111","pin_id":"e064f067-637f-4c0b-9ec1-eb02bc1e7154"}', 'failed',  3, 0,   5),
  ('refresh_pin',              '{"workspace_id":"11111111-1111-1111-1111-111111111111","pin_id":"6ab31843-bfaa-44dc-9564-afaba3211efd"}', 'pending', 2, 120, 6),
  ('refresh_pin',              '{"workspace_id":"11111111-1111-1111-1111-111111111111","pin_id":"c7287805-a52a-450e-9716-50c18f4f8387"}', 'pending', 1, 40,  7),
  ('detect_drift',             '{"workspace_id":"11111111-1111-1111-1111-111111111111","dataset_id":"5540e1a7-9c2e-40e9-b1fb-c67cc413a774"}', 'failed',  3, 0,   16),
  ('detect_drift',             '{"workspace_id":"11111111-1111-1111-1111-111111111111","dataset_id":"52e93639-b067-48fc-887c-ddc327203649"}', 'failed',  3, 0,   16),
  ('detect_drift',             '{"workspace_id":"11111111-1111-1111-1111-111111111111","dataset_id":"7dad374d-5cd3-4b79-8c2d-9e138fb31945"}', 'pending', 2, 240, 16),
  ('refresh_latest_data_date', '{"workspace_id":"11111111-1111-1111-1111-111111111111","dataset_id":"fc102ca1-f7ee-4d81-a45d-bd88c4ccefa1"}', 'failed',  3, 0,   22)
) AS v(kind, payload, state, attempts, next_in, age_min);

-- ── Incident 2 · analytics-eu is rejecting its password (3 jobs, all spent) ──
INSERT INTO jobs (id, kind, payload, state, attempts, max_attempts, run_after, last_error, created_at, updated_at)
SELECT
  gen_random_uuid(),
  v.kind,
  v.payload::jsonb,
  'failed',
  3,
  3,
  CURRENT_TIMESTAMP,
  E'asyncpg.exceptions.InvalidPasswordError: password authentication failed for user "etchbi_ro"\n  host=eu.analytics.internal port=5432 db=analytics_eu\n  credential last rotated by the platform team on 29 Jul',
  CURRENT_TIMESTAMP - interval '10 hours',
  CURRENT_TIMESTAMP - interval '10 hours' + interval '1 second'
FROM (VALUES
  ('refresh_pin',              '{"workspace_id":"11111111-1111-1111-1111-111111111111","pin_id":"3c74e1b5-0fb0-45cd-a299-6b49ed83a9bc"}'),
  ('detect_drift',             '{"workspace_id":"11111111-1111-1111-1111-111111111111","dataset_id":"1709de55-ead2-5078-b058-81c5708a5cc0"}'),
  ('refresh_latest_data_date', '{"workspace_id":"11111111-1111-1111-1111-111111111111","dataset_id":"1709de55-ead2-5078-b058-81c5708a5cc0"}')
) AS v(kind, payload);

-- ── Incident 3 · tile build rejects the measure (2 jobs) ──
INSERT INTO jobs (id, kind, payload, state, attempts, max_attempts, run_after, last_error, created_at, updated_at)
SELECT
  gen_random_uuid(),
  'build_dashboard_tile',
  ('{"workspace_id":"11111111-1111-1111-1111-111111111111","dashboard_id":"52a9797e-3028-4e9c-b718-3f5f29f3911f","dataset_id":"7dad374d-5cd3-4b79-8c2d-9e138fb31945","planned_tile_index":' || v.idx || '}')::jsonb,
  'failed',
  3,
  3,
  CURRENT_TIMESTAMP,
  'WidgetSpecInvalid: tile ' || v.idx || ' — measure "net_revenue" is not defined in the semantic model for dataset "orders". The model has: revenue, gross_revenue, refund_amount',
  CURRENT_TIMESTAMP - interval '37 minutes',
  CURRENT_TIMESTAMP - interval '37 minutes' + interval '7 seconds'
FROM (VALUES (3), (4)) AS v(idx);

-- ── A lone failure with nothing else like it — must NOT become an incident ──
INSERT INTO jobs (id, kind, payload, state, attempts, max_attempts, run_after, last_error, created_at, updated_at)
VALUES (
  gen_random_uuid(),
  'profile_dataset',
  '{"workspace_id":"11111111-1111-1111-1111-111111111111","dataset_id":"52e93639-b067-48fc-887c-ddc327203649"}'::jsonb,
  'failed', 3, 3, CURRENT_TIMESTAMP,
  'StatementTimeout: canceling statement due to statement timeout (30s) while profiling public.order_refunds',
  CURRENT_TIMESTAMP - interval '54 minutes',
  CURRENT_TIMESTAMP - interval '54 minutes' + interval '30 seconds'
);

-- ── Running now (one of them pathologically slow) ──
INSERT INTO jobs (id, kind, payload, state, attempts, max_attempts, run_after, claimed_at, claimed_by, created_at, updated_at)
SELECT
  gen_random_uuid(), v.kind, v.payload::jsonb, 'claimed', 1, 3,
  CURRENT_TIMESTAMP - (v.age_s || ' seconds')::interval,
  CURRENT_TIMESTAMP - (v.age_s || ' seconds')::interval,
  'worker-4b28',
  CURRENT_TIMESTAMP - (v.age_s + 4 || ' seconds')::interval,
  CURRENT_TIMESTAMP - (v.age_s || ' seconds')::interval
FROM (VALUES
  ('build_dashboard_tile',     '{"workspace_id":"11111111-1111-1111-1111-111111111111","dashboard_id":"52a9797e-3028-4e9c-b718-3f5f29f3911f","dataset_id":"7dad374d-5cd3-4b79-8c2d-9e138fb31945","planned_tile_index":5}', 18),
  ('profile_dataset',          '{"workspace_id":"11111111-1111-1111-1111-111111111111","dataset_id":"52e93639-b067-48fc-887c-ddc327203649"}', 214),
  ('refresh_pin',              '{"workspace_id":"11111111-1111-1111-1111-111111111111","pin_id":"8c18d204-7864-43b5-9b87-a65d3804bad6"}', 6),
  ('detect_drift',             '{"workspace_id":"11111111-1111-1111-1111-111111111111","dataset_id":"5540e1a7-9c2e-40e9-b1fb-c67cc413a774"}', 3)
) AS v(kind, payload, age_s);

-- ── Queued, never run ──
INSERT INTO jobs (id, kind, payload, state, attempts, max_attempts, run_after, created_at, updated_at)
SELECT
  gen_random_uuid(), v.kind, v.payload::jsonb, 'pending', 0, 3,
  CURRENT_TIMESTAMP - interval '1 second',
  CURRENT_TIMESTAMP - (v.age_min || ' minutes')::interval,
  CURRENT_TIMESTAMP - (v.age_min || ' minutes')::interval
FROM (VALUES
  ('refresh_pin', '{"workspace_id":"11111111-1111-1111-1111-111111111111","pin_id":"03e1f01a-8e14-4eda-9072-e541af8c5730"}', 1),
  ('refresh_pin', '{"workspace_id":"11111111-1111-1111-1111-111111111111","pin_id":"c7287805-a52a-450e-9716-50c18f4f8387"}', 1),
  ('detect_drift', '{"workspace_id":"11111111-1111-1111-1111-111111111111","dataset_id":"fc102ca1-f7ee-4d81-a45d-bd88c4ccefa1"}', 2)
) AS v(kind, payload, age_min);

-- ── Completed cleanly — the silent majority ──
INSERT INTO jobs (id, kind, payload, state, attempts, max_attempts, run_after, claimed_at, claimed_by, created_at, updated_at)
SELECT
  gen_random_uuid(), v.kind, v.payload::jsonb, 'done', 1, 3,
  CURRENT_TIMESTAMP - (v.age_min || ' minutes')::interval,
  CURRENT_TIMESTAMP - (v.age_min || ' minutes')::interval,
  'worker-4b28',
  CURRENT_TIMESTAMP - (v.age_min || ' minutes')::interval - interval '2 seconds',
  CURRENT_TIMESTAMP - (v.age_min || ' minutes')::interval + (v.took_s || ' seconds')::interval
FROM (VALUES
  ('refresh_pin',              '{"workspace_id":"11111111-1111-1111-1111-111111111111","pin_id":"c14d110b-d9c9-4066-8147-18e8454e066c"}', 8,  4),
  ('detect_drift',             '{"workspace_id":"11111111-1111-1111-1111-111111111111","dataset_id":"5540e1a7-9c2e-40e9-b1fb-c67cc413a774"}', 12, 11),
  ('build_dashboard_tile',     '{"workspace_id":"11111111-1111-1111-1111-111111111111","dashboard_id":"eb402272-e4d8-49a3-a784-5889e68ad7a4","dataset_id":"7dad374d-5cd3-4b79-8c2d-9e138fb31945","planned_tile_index":2}', 26, 9),
  ('profile_dataset',          '{"workspace_id":"11111111-1111-1111-1111-111111111111","dataset_id":"fc102ca1-f7ee-4d81-a45d-bd88c4ccefa1"}', 44, 97),
  ('refresh_latest_data_date', '{"workspace_id":"11111111-1111-1111-1111-111111111111","dataset_id":"5540e1a7-9c2e-40e9-b1fb-c67cc413a774"}', 52, 2),
  ('refresh_pin',              '{"workspace_id":"11111111-1111-1111-1111-111111111111","pin_id":"bf0f199d-1e2c-405e-8e92-47e7b23df78a"}', 66, 3)
) AS v(kind, payload, age_min, took_s);

-- ── A pin refresh someone already deleted, to exercise the deleted-subject path ──
INSERT INTO jobs (id, kind, payload, state, attempts, max_attempts, run_after, last_error, created_at, updated_at)
VALUES (
  gen_random_uuid(), 'refresh_pin',
  '{"workspace_id":"11111111-1111-1111-1111-111111111111","pin_id":"00000000-0000-4000-8000-00000000dead"}'::jsonb,
  'failed', 3, 3, CURRENT_TIMESTAMP,
  E'asyncpg.exceptions.ConnectionDoesNotExistError: connection was closed in the middle of operation\n  host=warehouse.internal port=5432 db=analytics role=etchbi_ro\n  last successful query 14:01:58 · 212 attempts refused since',
  CURRENT_TIMESTAMP - interval '9 minutes',
  CURRENT_TIMESTAMP - interval '9 minutes' + interval '31 seconds'
);

-- ── Scheduler sweeps: workspace-less bookkeeping that must fold to one line ──
INSERT INTO jobs (id, kind, payload, state, attempts, max_attempts, run_after, claimed_at, claimed_by, created_at, updated_at)
SELECT
  gen_random_uuid(),
  (ARRAY['schedule_pin_refreshes','schedule_drift_detection','schedule_latest_data_refreshes'])[1 + (n % 3)],
  jsonb_build_object('day', to_char(CURRENT_DATE, 'YYYY-MM-DD')),
  'done', 1, 3,
  CURRENT_TIMESTAMP - (n * 5 || ' minutes')::interval,
  CURRENT_TIMESTAMP - (n * 5 || ' minutes')::interval,
  'worker-4b28',
  CURRENT_TIMESTAMP - (n * 5 || ' minutes')::interval,
  CURRENT_TIMESTAMP - (n * 5 || ' minutes')::interval + interval '1 second'
FROM generate_series(1, 34) AS n;

INSERT INTO jobs (id, kind, payload, state, attempts, max_attempts, run_after, claimed_at, claimed_by, created_at, updated_at)
VALUES (
  gen_random_uuid(), 'purge_soft_deletes',
  jsonb_build_object('day', to_char(CURRENT_DATE, 'YYYY-MM-DD')),
  'done', 1, 3,
  CURRENT_TIMESTAMP - interval '3 hours',
  CURRENT_TIMESTAMP - interval '3 hours',
  'worker-4b28',
  CURRENT_TIMESTAMP - interval '3 hours',
  CURRENT_TIMESTAMP - interval '3 hours' + interval '2 seconds'
);

COMMIT;

SELECT state, count(*) FROM jobs GROUP BY state ORDER BY 1;
