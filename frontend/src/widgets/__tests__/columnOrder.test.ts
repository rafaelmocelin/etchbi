import {
  applyColumnOrder,
  applyColumnOrderToSpec,
  isTabularSpec,
  moveKey,
} from '@/widgets/columnOrder'

describe('columnOrder', () => {
  it('moves a key to the dropped-on key’s index', () => {
    expect(moveKey(['a', 'b', 'c'], 'a', 'c')).toEqual(['b', 'c', 'a'])
    expect(moveKey(['a', 'b', 'c'], 'c', 'a')).toEqual(['c', 'a', 'b'])
    expect(moveKey(['a', 'b', 'c'], 'a', 'a')).toEqual(['a', 'b', 'c'])
  })

  it('applies an exact permutation and rejects extras or gaps', () => {
    const columns = [
      { key: 'operator', label: 'Operator' },
      { key: 'ftds', label: 'FTDs', format: 'number' },
    ]
    expect(applyColumnOrder(columns, ['ftds', 'operator'])).toEqual([
      { key: 'ftds', label: 'FTDs', format: 'number' },
      { key: 'operator', label: 'Operator' },
    ])
    expect(applyColumnOrder(columns, ['operator'])).toBeNull()
    expect(applyColumnOrder(columns, ['ftds', 'operator', 'extra'])).toBeNull()
    expect(applyColumnOrder(columns, ['ftds', 'clicks'])).toBeNull()
  })

  it('rewrites only columns on a spec copy', () => {
    const spec = {
      widget: 'tabular',
      title: 'Operators',
      columns: [
        { key: 'operator', label: 'Operator' },
        { key: 'ftds', label: 'FTDs' },
      ],
      rows: [{ operator: 'A', ftds: 1 }],
    }
    const next = applyColumnOrderToSpec(spec, ['ftds', 'operator'])
    expect(next).toEqual({
      ...spec,
      columns: [
        { key: 'ftds', label: 'FTDs' },
        { key: 'operator', label: 'Operator' },
      ],
    })
    expect(spec.columns[0].key).toBe('operator')
    expect(isTabularSpec(spec)).toBe(true)
    expect(isTabularSpec({ widget: 'time_trend' })).toBe(false)
  })
})
