import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { filterParameter } from '@/features/dashboards/api'
import type {
  ControlFilterDeclaration,
  DashboardFilter,
} from '@/features/dashboards/api'
import { FilterPopover } from '@/features/dashboards/components/FilterPopover'

async function chooseOption(label: RegExp, optionName: string) {
  await userEvent.click(screen.getByRole('combobox', { name: label }))
  await userEvent.click(await screen.findByRole('option', { name: optionName }))
}

const OPTIONS = [
  {
    column: 'operator',
    values: [
      { value: 'duckyluck', label: 'DuckyLuck' },
      { value: 'bovada', label: 'Bovada' },
      { value: 'wildz', label: 'Wildz' },
    ],
  },
  {
    column: 'region',
    values: [{ value: 'NA', label: 'North America' }],
  },
]

const TILES = [
  { pin_result_columns: ['operator', 'clicks'] },
  { pin_result_columns: ['revenue'] },
]

function renderPopover(
  overrides: Partial<React.ComponentProps<typeof FilterPopover>> = {},
) {
  const onApply = vi.fn()
  const onClear = vi.fn()
  const onCancel = vi.fn()
  render(
    <FilterPopover
      filters={[]}
      options={OPTIONS}
      tiles={TILES}
      onApply={onApply}
      onClear={onClear}
      onCancel={onCancel}
      {...overrides}
    />,
  )
  return { onApply, onClear, onCancel }
}

describe('FilterPopover', () => {
  it('keeps a missing cell distinct from empty text, spacing and a literal label', async () => {
    const values = [null, '', 'A ', 'A', 'Missing']
    const { onApply } = renderPopover({
      loadValues: async column => ({ column, values, truncated: false }),
    })
    const labels = ['Missing', 'Empty text', '"A "', 'A', '"Missing"']
    for (const name of labels) {
      await userEvent.click(await screen.findByRole('checkbox', { name }))
    }
    await userEvent.click(screen.getByRole('button', { name: 'Apply' }))
    expect(onApply).toHaveBeenCalledWith({ column: 'operator', kind: 'multi_select', values })
    expect(values.map(value => filterParameter('operator', value))).toEqual([
      ':missing:operator', 'operator:', 'operator:A ', 'operator:A', 'operator:Missing',
    ])
  })

  it.each([null, ''])('keeps a required selection of %j on re-opening', async value => {
    const { onApply } = renderPopover({
      filters: [{ column: 'operator', kind: 'required_single', values: [value] }],
      loadValues: async column => ({ column, values: [null, ''], truncated: false }),
    })
    const name = value === null ? 'Missing' : 'Empty text'
    expect(await screen.findByRole('radio', { name })).toBeChecked()
    await userEvent.click(screen.getByRole('button', { name: 'Apply' }))
    expect(onApply).toHaveBeenCalledWith({ column: 'operator', kind: 'required_single', values: [value] })
  })

  it('applies a multi-select filter with every checked value', async () => {
    const { onApply } = renderPopover()

    await userEvent.click(screen.getByRole('checkbox', { name: 'DuckyLuck' }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Bovada' }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(onApply).toHaveBeenCalledWith({
      column: 'operator',
      values: ['duckyluck', 'bovada'],
      kind: 'multi_select',
    })
  })

  it('treats "(All)" as clearing the column so no predicate is sent', async () => {
    const { onApply, onClear } = renderPopover({
      filters: [
        { column: 'operator', values: ['duckyluck'], kind: 'multi_select' },
      ] satisfies DashboardFilter[],
      initialColumn: 'operator',
    })

    // Existing selection is preloaded.
    expect(screen.getByRole('checkbox', { name: 'DuckyLuck' })).toBeChecked()

    await userEvent.click(screen.getByRole('checkbox', { name: '(All)' }))
    expect(
      screen.getByText('All values — no filter is applied to tiles.'),
    ).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(onClear).toHaveBeenCalledWith('operator')
    expect(onApply).not.toHaveBeenCalled()
  })

  it('treats "(All)" as clearing typed free values too', async () => {
    const { onApply, onClear } = renderPopover({
      filters: [
        { column: 'operator', values: ['duckyluck'], kind: 'multi_select' },
      ] satisfies DashboardFilter[],
      initialColumn: 'operator',
    })

    await userEvent.type(screen.getByLabelText(/free filter value/i), 'betway')
    await userEvent.click(screen.getByRole('checkbox', { name: '(All)' }))
    expect(
      screen.getByText('All values — no filter is applied to tiles.'),
    ).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(onClear).toHaveBeenCalledWith('operator')
    expect(onApply).not.toHaveBeenCalled()
  })

  it('explains population filtering without guessing how many tiles are affected', async () => {
    const reportTiles = [
      { pin_result_columns: ['revenue_usd', 'previous_revenue_usd'] },
      { pin_result_columns: ['reporting_date', 'revenue_usd'] },
      { pin_result_columns: ['squad', 'revenue_usd'] },
      { pin_result_columns: ['squad', 'signups', 'first_time_deposits'] },
      { pin_result_columns: ['revenue_usd', 'previous_revenue_usd'] },
    ]
    renderPopover({
      options: [
        {
          column: 'squad',
          values: [
            { value: 'North Hub', label: 'North Hub' },
            { value: 'South Hub', label: 'South Hub' },
          ],
        },
      ],
      tiles: reportTiles,
      initialColumn: 'squad',
    })

    await userEvent.click(screen.getByRole('checkbox', { name: 'North Hub' }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'South Hub' }))

    expect(
      screen.getByText(
        'A population Filter narrows rows before totals and rates are calculated. Views that already set this column stay unchanged.',
      ),
    ).toBeInTheDocument()
    expect(screen.queryByText(/applies to \d of \d tiles/i)).not.toBeInTheDocument()
  })

  it('switches required-single values via radios with no "(All)" escape hatch', async () => {
    const { onApply } = renderPopover()

    await userEvent.click(screen.getByRole('radio', { name: 'Required single' }))

    expect(screen.queryByRole('checkbox', { name: '(All)' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^apply$/i })).toBeDisabled()

    await userEvent.click(screen.getByRole('radio', { name: 'DuckyLuck' }))
    await userEvent.click(screen.getByRole('radio', { name: 'Bovada' }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(onApply).toHaveBeenCalledWith({
      column: 'operator',
      values: ['bovada'],
      kind: 'required_single',
    })
  })

  it('preloads an existing required-single filter for switching', async () => {
    const { onApply } = renderPopover({
      filters: [
        { column: 'operator', values: ['duckyluck'], kind: 'required_single' },
      ] satisfies DashboardFilter[],
      initialColumn: 'operator',
    })

    expect(screen.getByRole('radio', { name: 'Required single' })).toBeChecked()
    expect(screen.getByRole('radio', { name: 'DuckyLuck' })).toBeChecked()

    await userEvent.click(screen.getByRole('radio', { name: 'Wildz' }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(onApply).toHaveBeenCalledWith({
      column: 'operator',
      values: ['wildz'],
      kind: 'required_single',
    })
  })

  it('locks an existing required-single filter to its column and kind', async () => {
    renderPopover({
      filters: [
        { column: 'operator', values: ['duckyluck'], kind: 'required_single' },
      ] satisfies DashboardFilter[],
      initialColumn: 'operator',
    })

    expect(screen.getByLabelText(/filter column/i)).toBeDisabled()
    expect(screen.getByRole('radio', { name: 'Multi-select' })).toBeDisabled()
    expect(screen.getByRole('radio', { name: 'Required single' })).toBeDisabled()
  })

  it('adds a typed free value to the multi-select selection', async () => {
    const { onApply } = renderPopover()

    await userEvent.click(screen.getByRole('checkbox', { name: 'DuckyLuck' }))
    await userEvent.type(screen.getByLabelText(/free filter value/i), 'betway')
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(onApply).toHaveBeenCalledWith({
      column: 'operator',
      values: ['duckyluck', 'betway'],
      kind: 'multi_select',
    })
  })
})

// ─── Phase 15 slice 4: live values + declared cascading ─────────────────────

const CASCADE_OPTIONS = [
  { column: 'site_tag', values: [{ value: 'OUSC', label: 'OUSC Casino' }] },
  { column: 'site_name', values: [] },
]

const CASCADE_DECLARATIONS: ControlFilterDeclaration[] = [
  { column: 'site_tag', kind: 'multi_select', depends_on: null },
  { column: 'site_name', kind: 'multi_select', depends_on: 'site_tag' },
]

describe('FilterPopover live values and cascading', () => {
  it('loads live values for the selected column and labels them via enums', async () => {
    const loadValues = vi
      .fn()
      .mockResolvedValue({ column: 'site_tag', values: ['OUSC', 'FRESH'], truncated: false })
    renderPopover({
      options: CASCADE_OPTIONS,
      initialColumn: 'site_tag',
      loadValues,
    })

    // Enum decodings still label known codes; unknown live values render raw.
    expect(
      await screen.findByRole('checkbox', { name: 'OUSC Casino' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: 'FRESH' })).toBeInTheDocument()
    expect(loadValues).toHaveBeenCalledWith('site_tag', [])
  })

  it('shows a loading state until live values arrive', () => {
    renderPopover({
      options: CASCADE_OPTIONS,
      initialColumn: 'site_tag',
      loadValues: vi.fn().mockReturnValue(new Promise(() => {})),
    })

    expect(screen.getByText('Loading values…')).toBeInTheDocument()
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
  })

  it('narrows a child column by the declared parent selection', async () => {
    const loadValues = vi
      .fn()
      .mockResolvedValue({ column: 'site_name', values: ['Alpha'], truncated: false })
    renderPopover({
      options: CASCADE_OPTIONS,
      initialColumn: 'site_name',
      declarations: CASCADE_DECLARATIONS,
      filters: [{ column: 'site_tag', values: ['OUSC'], kind: 'multi_select' }],
      loadValues,
    })

    expect(await screen.findByRole('checkbox', { name: 'Alpha' })).toBeInTheDocument()
    expect(loadValues).toHaveBeenCalledWith('site_name', [
      { column: 'site_tag', values: ['OUSC'], kind: 'multi_select' },
    ])
    expect(screen.getByText('Narrowed by Site Tag')).toBeInTheDocument()
  })

  it('notes truncation when the live list hit the server cap', async () => {
    renderPopover({
      options: CASCADE_OPTIONS,
      initialColumn: 'site_tag',
      loadValues: vi
        .fn()
        .mockResolvedValue({ column: 'site_tag', values: ['OUSC'], truncated: true }),
    })

    expect(
      await screen.findByText(/showing the first 1 values/i),
    ).toBeInTheDocument()
  })

  it('falls back to the static enum list when the live request fails', async () => {
    renderPopover({
      options: CASCADE_OPTIONS,
      initialColumn: 'site_tag',
      loadValues: vi.fn().mockRejectedValue(new Error('boom')),
    })

    expect(
      await screen.findByRole('checkbox', { name: 'OUSC Casino' }),
    ).toBeInTheDocument()
    expect(
      screen.getByText('Live values unavailable — showing known values.'),
    ).toBeInTheDocument()
  })

  it('does not claim narrowing over the un-narrowed fallback list', async () => {
    renderPopover({
      options: CASCADE_OPTIONS,
      initialColumn: 'site_name',
      declarations: CASCADE_DECLARATIONS,
      filters: [{ column: 'site_tag', values: ['OUSC'], kind: 'multi_select' }],
      loadValues: vi.fn().mockRejectedValue(new Error('boom')),
    })

    expect(
      await screen.findByText('Live values unavailable — showing known values.'),
    ).toBeInTheDocument()
    expect(screen.queryByText(/narrowed by/i)).not.toBeInTheDocument()
  })

  it('says so when the narrowed list has no values', async () => {
    renderPopover({
      options: CASCADE_OPTIONS,
      initialColumn: 'site_name',
      declarations: CASCADE_DECLARATIONS,
      filters: [{ column: 'site_tag', values: ['OUSC'], kind: 'multi_select' }],
      loadValues: vi
        .fn()
        .mockResolvedValue({ column: 'site_name', values: [], truncated: false }),
    })

    expect(
      await screen.findByText('No values under the current selection.'),
    ).toBeInTheDocument()
  })

  it('lets an editor declare a cascade via "Narrow by" on apply', async () => {
    const onDeclare = vi.fn()
    const loadValues = vi
      .fn()
      .mockResolvedValue({ column: 'site_name', values: ['Alpha'], truncated: false })
    const { onApply } = renderPopover({
      options: CASCADE_OPTIONS,
      initialColumn: 'site_name',
      canDeclare: true,
      onDeclare,
      loadValues,
    })

    await chooseOption(/narrow by column/i, 'Site Tag')
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Alpha' }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(onDeclare).toHaveBeenCalledWith({
      column: 'site_name',
      kind: 'multi_select',
      depends_on: 'site_tag',
    })
    expect(onApply).toHaveBeenCalledWith({
      column: 'site_name',
      values: ['Alpha'],
      kind: 'multi_select',
    })
  })

  it('persists a required-single kind declaration on apply', async () => {
    const onDeclare = vi.fn()
    renderPopover({
      options: CASCADE_OPTIONS,
      initialColumn: 'site_tag',
      canDeclare: true,
      onDeclare,
      loadValues: vi
        .fn()
        .mockResolvedValue({ column: 'site_tag', values: ['OUSC'], truncated: false }),
    })

    await userEvent.click(screen.getByRole('radio', { name: 'Required single' }))
    await userEvent.click(await screen.findByRole('radio', { name: 'OUSC Casino' }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(onDeclare).toHaveBeenCalledWith({
      column: 'site_tag',
      kind: 'required_single',
      depends_on: null,
    })
  })

  it('persists the neutralization of an existing declaration', async () => {
    const onDeclare = vi.fn()
    renderPopover({
      options: CASCADE_OPTIONS,
      initialColumn: 'site_name',
      declarations: CASCADE_DECLARATIONS,
      canDeclare: true,
      onDeclare,
      loadValues: vi
        .fn()
        .mockResolvedValue({ column: 'site_name', values: ['Alpha'], truncated: false }),
    })

    await chooseOption(/narrow by column/i, 'None')
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Alpha' }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(onDeclare).toHaveBeenCalledWith({
      column: 'site_name',
      kind: 'multi_select',
      depends_on: null,
    })
  })

  it('does not persist a declaration for a plain multi-select apply', async () => {
    const onDeclare = vi.fn()
    renderPopover({
      options: CASCADE_OPTIONS,
      initialColumn: 'site_tag',
      canDeclare: true,
      onDeclare,
      loadValues: vi
        .fn()
        .mockResolvedValue({ column: 'site_tag', values: ['OUSC'], truncated: false }),
    })

    await userEvent.click(
      await screen.findByRole('checkbox', { name: 'OUSC Casino' }),
    )
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(onDeclare).not.toHaveBeenCalled()
  })

  it('excludes cycle-forming columns from the "Narrow by" choices', async () => {
    renderPopover({
      options: CASCADE_OPTIONS,
      initialColumn: 'site_tag',
      declarations: CASCADE_DECLARATIONS,
      canDeclare: true,
      onDeclare: vi.fn(),
      loadValues: vi.fn().mockReturnValue(new Promise(() => {})),
    })

    const narrowBy = screen.getByRole('combobox', { name: /narrow by column/i })
    await userEvent.click(narrowBy)
    // site_name depends on site_tag, so offering it back would be a cycle.
    expect(screen.queryByRole('option', { name: 'Site Name' })).not.toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'None' })).toBeInTheDocument()
  })

  it('presets and locks a declared kind for non-editors', async () => {
    renderPopover({
      options: CASCADE_OPTIONS,
      initialColumn: 'site_tag',
      declarations: [
        { column: 'site_tag', kind: 'required_single', depends_on: null },
      ],
      canDeclare: false,
      loadValues: vi
        .fn()
        .mockResolvedValue({ column: 'site_tag', values: ['OUSC'], truncated: false }),
    })

    expect(screen.queryByLabelText(/filter column/i)).not.toBeInTheDocument()
    expect(screen.queryByRole('radio', { name: 'Required single' })).not.toBeInTheDocument()
    expect(screen.queryByRole('radio', { name: 'Multi-select' })).not.toBeInTheDocument()
    expect(
      screen.queryByLabelText(/narrow by column/i),
    ).not.toBeInTheDocument()
    expect(await screen.findByRole('radio', { name: 'OUSC Casino' })).toBeInTheDocument()
  })

  it('lets a viewer apply a declared value without the authoring column combobox', async () => {
    const { onApply } = renderPopover({
      options: CASCADE_OPTIONS,
      initialColumn: 'site_tag',
      declarations: [
        { column: 'site_tag', kind: 'required_single', depends_on: null },
      ],
      canDeclare: false,
      loadValues: vi
        .fn()
        .mockResolvedValue({ column: 'site_tag', values: ['OUSC', 'GSORG'], truncated: false }),
    })

    expect(screen.queryByLabelText(/filter column/i)).not.toBeInTheDocument()
    await userEvent.click(await screen.findByRole('radio', { name: 'OUSC Casino' }))
    await userEvent.click(screen.getByRole('button', { name: /^apply$/i }))

    expect(onApply).toHaveBeenCalledWith({
      column: 'site_tag',
      values: ['OUSC'],
      kind: 'required_single',
    })
  })

  it('keeps the column combobox in edit mode for a declared filter', () => {
    renderPopover({
      options: CASCADE_OPTIONS,
      initialColumn: 'site_tag',
      declarations: [
        { column: 'site_tag', kind: 'required_single', depends_on: null },
      ],
      canDeclare: true,
    })

    expect(screen.getByLabelText(/filter column/i)).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'Required single' })).toBeChecked()
  })
})
