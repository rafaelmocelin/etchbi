import { useState } from 'react'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'

import type { DashboardDateRange } from '../api'
import {
  DATE_RANGE_PRESETS,
  buildCustomDateRange,
  buildPresetDateRange,
  formatLatestDataDate,
  type DateRangePreset,
} from '../lib/dateRange'

interface DateRangePopoverProps {
  value: DashboardDateRange | null
  /** Dataset data anchor — drives the "Latest data available" label and is
   * what relative presets resolve against (server-side). */
  latestDataDate?: string | null
  onApply: (dateRange: DashboardDateRange | null) => void
  onCancel: () => void
}

export function DateRangePopover({
  value,
  latestDataDate = null,
  onApply,
  onCancel,
}: DateRangePopoverProps) {
  const [preset, setPreset] = useState<DateRangePreset>(
    (value?.preset as DateRangePreset | undefined) ?? 'last_30_days',
  )
  const [start, setStart] = useState(value?.start ?? '')
  const [end, setEnd] = useState(value?.end ?? '')

  const latestDataLabel = formatLatestDataDate(latestDataDate)

  const applyDisabled = preset === 'custom' && !isValidDateRange(start, end)

  function handleApply() {
    if (applyDisabled) return

    const nextDateRange =
      preset === 'custom'
        ? buildCustomDateRange(start, end)
        : buildPresetDateRange(preset)

    onApply(nextDateRange)
  }

  return (
    <div
      role="dialog"
      aria-label="Date range popover"
      className="report-control-popover report-date-popover"
    >
      <div className="report-date-section">
        <span className="report-control-label">Reporting period</span>
        <div aria-label="Reporting period presets" className="report-date-presets">
          {DATE_RANGE_PRESETS.map((option) => (
            <Button
              key={option.preset}
              type="button"
              variant="ghost"
              aria-pressed={preset === option.preset}
              onClick={() => setPreset(option.preset)}
              className="report-date-preset"
              data-selected={preset === option.preset}
            >
              {option.label}
            </Button>
          ))}
        </div>
        {latestDataLabel ? (
          <span className="report-control-meta">
            Latest data available: {latestDataLabel}
          </span>
        ) : null}
      </div>

      {preset === 'custom' ? (
        <div className="report-date-fields">
          <label htmlFor="report-period-start" className="report-control-field">
            Start date
            <Input
              id="report-period-start"
              aria-label="Start date"
              type="date"
              value={start}
              onChange={(event) => setStart(event.target.value)}
              className="report-control-input"
            />
          </label>
          <label htmlFor="report-period-end" className="report-control-field">
            End date
            <Input
              id="report-period-end"
              aria-label="End date"
              type="date"
              value={end}
              onChange={(event) => setEnd(event.target.value)}
              className="report-control-input"
            />
          </label>
        </div>
      ) : null}

      <div className="report-control-actions report-control-actions-end">
        <Button type="button" variant="outline" onClick={onCancel} className="report-control-button report-control-button-secondary">
          Cancel
        </Button>
        <Button
          type="button"
          variant="default"
          onClick={handleApply}
          disabled={applyDisabled}
          className="report-control-button report-control-button-primary"
        >
          Apply
        </Button>
      </div>
    </div>
  )
}

function isValidDateRange(start: string, end: string): boolean {
  return start !== '' && end !== '' && start <= end
}
