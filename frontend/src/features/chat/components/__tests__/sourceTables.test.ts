import { extractSourceTables } from '../../sourceTables'

describe('extractSourceTables', () => {
  it('names the tables a query reads, not the names it defines with WITH', () => {
    const sql = `WITH rev AS (
  SELECT site, SUM(cpa) AS aug_rev FROM "public"."gold.daily_kpis" GROUP BY site
), ranked AS (SELECT * FROM rev)
SELECT * FROM ranked JOIN rev USING (site)`

    expect(extractSourceTables([{ sql }])).toEqual(['public.gold.daily_kpis'])
  })

  it('keeps every table across queries once', () => {
    expect(
      extractSourceTables([
        { sql: 'SELECT 1 FROM "public"."gold.daily_kpis"' },
        { sql: 'select 2 from "public"."gold.daily_kpis" join sites on true' },
      ]),
    ).toEqual(['public.gold.daily_kpis', 'sites'])
  })

  it('does not report the LATERAL VALUES modifier as a source table', () => {
    const sql = `WITH m AS (
  SELECT squad, date_trunc('month', date)::date AS month, SUM(cpa + rs + sls + adj) AS revenue
  FROM "public"."gold.daily_kpis"
  GROUP BY squad, month
), v AS (
  SELECT a.squad, x.* FROM m a JOIN m j ON a.squad = j.squad
  CROSS JOIN LATERAL (VALUES ('Revenue', a.revenue, j.revenue), ('CPA', a.cpa, j.cpa)) x(metric, august, july)
)
SELECT metric, MAX(august) FROM v GROUP BY metric`

    expect(extractSourceTables([{ sql }])).toEqual(['public.gold.daily_kpis'])
  })

  it('keeps physical relations inside lateral subqueries and quoted LATERAL relations', () => {
    const sql = `SELECT * FROM events e
JOIN LATERAL (SELECT * FROM "public"."related_events" r WHERE r.id = e.id) related ON true
JOIN "public"."LATERAL" named ON named.id = e.id`

    expect(extractSourceTables([{ sql }])).toEqual([
      'events',
      'public.related_events',
      'public.LATERAL',
    ])
  })

  it('does not report qualified or unqualified lateral table functions as tables', () => {
    const sql = `SELECT * FROM "public"."gold.daily_kpis" d
CROSS JOIN LATERAL jsonb_array_elements(d.payload) item
CROSS JOIN LATERAL analytics.expand_payload(d.payload) expanded`

    expect(extractSourceTables([{ sql }])).toEqual(['public.gold.daily_kpis'])
  })
})
