import { affectedTileCount, tileFilterScope } from '@/features/dashboards/lib/filterScope'

describe('filterScope', () => {
  it('returns an applied tone with joined filter values for compatible tiles', () => {
    expect(
      tileFilterScope(['region', 'channel', 'revenue'], [
        { column: 'region', values: ['NA'] },
        { column: 'channel', values: ['Direct+Affiliate'] },
      ]),
    ).toEqual({
      tone: 'applied',
      label: 'NA · Direct+Affiliate',
    })
  })

  it('joins multi-select values with commas inside one filter label', () => {
    expect(
      tileFilterScope(['operator', 'clicks'], [
        { column: 'operator', values: ['duckyluck', 'bovada'] },
      ]),
    ).toEqual({
      tone: 'applied',
      label: 'duckyluck, bovada',
    })
  })

  it('returns a not-affected tone listing the missing filter columns', () => {
    expect(
      tileFilterScope(['revenue'], [
        { column: 'region', values: ['NA'] },
        { column: 'channel', values: ['Direct+Affiliate'] },
      ]),
    ).toEqual({
      tone: 'unaffected',
      label: 'Not affected by Region · Channel',
    })
  })

  it('marks tiles lacking a multi-value filter column as not affected, never hidden', () => {
    expect(
      tileFilterScope(['revenue'], [
        { column: 'operator', values: ['duckyluck', 'bovada'] },
      ]),
    ).toEqual({
      tone: 'unaffected',
      label: 'Not affected by Operator',
    })
  })

  it('counts only tiles that expose every active filter column', () => {
    expect(
      affectedTileCount(
        [
          { pin_result_columns: ['region', 'channel', 'revenue'] },
          { pin_result_columns: ['region', 'revenue'] },
          { pin_result_columns: ['revenue'] },
        ],
        [
          { column: 'region', values: ['NA'] },
          { column: 'channel', values: ['Direct+Affiliate', 'Organic'] },
        ],
      ),
    ).toEqual({
      affected: 1,
      total: 3,
    })
  })
})
