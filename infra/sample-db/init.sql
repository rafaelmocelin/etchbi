CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS orders (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    customer_id UUID NOT NULL,
    ordered_at TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN ('pending', 'shipped', 'cancelled', 'refunded')
    ),
    total_usd NUMERIC(12, 2) NOT NULL,
    region TEXT NOT NULL
);

INSERT INTO orders (id, customer_id, ordered_at, status, total_usd, region)
VALUES
    (
        '00000000-0000-0000-0000-000000000101',
        '00000000-0000-0000-0000-000000000201',
        '2026-04-01T12:00:00Z',
        'shipped',
        149.50,
        'north-america'
    ),
    (
        '00000000-0000-0000-0000-000000000102',
        '00000000-0000-0000-0000-000000000202',
        '2026-04-03T15:30:00Z',
        'pending',
        82.00,
        'europe'
    ),
    (
        '00000000-0000-0000-0000-000000000103',
        '00000000-0000-0000-0000-000000000203',
        '2026-04-08T09:10:00Z',
        'cancelled',
        45.25,
        'north-america'
    ),
    (
        '00000000-0000-0000-0000-000000000104',
        '00000000-0000-0000-0000-000000000204',
        '2026-04-12T18:05:00Z',
        'refunded',
        64.75,
        'latam'
    ),
    (
        '00000000-0000-0000-0000-000000000105',
        '00000000-0000-0000-0000-000000000205',
        '2026-04-17T08:45:00Z',
        'shipped',
        210.00,
        'apac'
    )
ON CONFLICT (id) DO NOTHING;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_roles
        WHERE rolname = 'etchbi_sample'
    ) THEN
        CREATE ROLE etchbi_sample LOGIN PASSWORD 'sample';
    ELSE
        ALTER ROLE etchbi_sample LOGIN PASSWORD 'sample';
    END IF;
END $$;

GRANT CONNECT ON DATABASE sample TO etchbi_sample;
GRANT USAGE ON SCHEMA public TO etchbi_sample;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO etchbi_sample;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
GRANT SELECT ON TABLES TO etchbi_sample;
