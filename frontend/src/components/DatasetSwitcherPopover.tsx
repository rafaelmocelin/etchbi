import { preferChat, datasetTitle } from '@/features/datasets/datasetIndex'
import { forwardRef, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ChevronDown, Database } from 'lucide-react'

import { listDatasets, workspacePath } from '@/features/datasets/api'
import type { DatasetListItem } from '@/features/datasets/api'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { Chip } from '@/components/ui/chip'
import { StatusDot } from '@/components/ui/status-dot'
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip'
import { resolveDatasetPrimaryDestination, routePath } from '@/lib/routePolicy'
import { useCapabilities } from '@/lib/useCapabilities'

interface Props {
  datasetId: string
  datasetName: string
  schemaVersion?: string
  hasDrift?: boolean
}

export function DatasetSwitcherPopover({ datasetId, datasetName, schemaVersion, hasDrift }: Props) {
  const [open, setOpen] = useState(false)
  const [datasets, setDatasets] = useState<DatasetListItem[]>([])
  const [focusIndex, setFocusIndex] = useState(0)
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([])
  const loadGeneration = useRef(0)
  const navigate = useNavigate()
  const { hasCapability } = useCapabilities()

  function handleOpenChange(next: boolean) {
    const generation = ++loadGeneration.current
    setOpen(next)
    setDatasets([])
    if (next) {
      setFocusIndex(0)
      const wsPath = workspacePath()
      const workspaceId = wsPath.replace('/api/workspaces/', '')
      listDatasets(workspaceId)
        .then((loaded) => {
          if (loadGeneration.current === generation) setDatasets(loaded)
        })
        .catch(() => {})
    }
  }

  useEffect(() => {
    if (open && (datasets.length > 0 || focusIndex === datasets.length)) {
      itemRefs.current[focusIndex]?.focus()
    }
  }, [focusIndex, open, datasets.length])

  function handleKeyDown(e: React.KeyboardEvent) {
    const total = datasets.length + 1 // +1 for "All datasets"
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      setFocusIndex((i) => (i + 1) % total)
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setFocusIndex((i) => (i - 1 + total) % total)
    }
  }

  function handleSelect(dataset: DatasetListItem) {
    setOpen(false)
    navigate(resolveDatasetPrimaryDestination(dataset.id, hasCapability, preferChat(dataset)).path)
  }

  function handleAllDatasets() {
    setOpen(false)
    navigate(routePath('datasets'))
  }

  const chipLabel = datasetName || '…'

  return (
    <TooltipProvider delayDuration={500}>
      <Popover open={open} onOpenChange={handleOpenChange}>
        <Tooltip>
          <TooltipTrigger asChild>
            <PopoverTrigger asChild>
              <button
                type="button"
                aria-label={`Active dataset: ${chipLabel}. Click to switch.`}
                aria-expanded={open}
                aria-haspopup="listbox"
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                  width: '100%',
                  padding: '6px 10px',
                  textAlign: 'left',
                }}
                className="shell-switcher-trigger"
              >
                <span
                  style={{
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                    flex: 1,
                    minWidth: 0,
                  }}
                  className="shell-switcher-name"
                >
                  {chipLabel}
                </span>
                {schemaVersion && <Chip className="shell-switcher-version">{schemaVersion}</Chip>}
                {hasDrift && (
                  <StatusDot
                    status="warning"
                    className="shell-switcher-drift"
                    label="Schema drift detected"
                    title="Schema drift detected"
                  />
                )}
                <ChevronDown
                  size={14}
                  aria-hidden
                  className={`shell-switcher-chevron${open ? ' is-open' : ''}`}
                />
              </button>
            </PopoverTrigger>
          </TooltipTrigger>
          <TooltipContent side="right">
            <span>{chipLabel}</span>
          </TooltipContent>
        </Tooltip>

        <PopoverContent
          side="bottom"
          align="start"
          style={{ width: 240, padding: 6 }}
          onKeyDown={handleKeyDown}
        >
          <div role="listbox" aria-label="Switch dataset">
            {datasets.length === 0 ? (
              <div className="shell-dataset-loading">Loading…</div>
            ) : (
              datasets.map((ds, idx) => (
                <DatasetOption
                  key={ds.id}
                  dataset={ds}
                  isActive={ds.id === datasetId}
                  ref={(el) => {
                    itemRefs.current[idx] = el
                  }}
                  onSelect={() => handleSelect(ds)}
                />
              ))
            )}

            <div
              className={`shell-dataset-all-wrap${datasets.length > 0 ? ' has-datasets' : ''}`}
              style={{
                marginTop: datasets.length > 0 ? 4 : 0,
                paddingTop: datasets.length > 0 ? 4 : 0,
              }}
            >
              <button
                type="button"
                ref={(el) => {
                  itemRefs.current[datasets.length] = el
                }}
                role="option"
                aria-selected={false}
                onClick={handleAllDatasets}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                  width: '100%',
                  padding: '7px 10px',
                  textAlign: 'left',
                }}
                className="shell-dataset-option shell-dataset-all"
              >
                <Database size={14} aria-hidden />
                All datasets
              </button>
            </div>
          </div>
        </PopoverContent>
      </Popover>
    </TooltipProvider>
  )
}

interface DatasetOptionProps {
  dataset: DatasetListItem
  isActive: boolean
  onSelect: () => void
}

const DatasetOption = forwardRef<HTMLButtonElement, DatasetOptionProps>(
  ({ dataset, isActive, onSelect }, ref) => {
    const label = datasetTitle(dataset)

    return (
      <button
        type="button"
        ref={ref}
        role="option"
        aria-selected={isActive}
        onClick={onSelect}
        className={`shell-dataset-option${isActive ? ' is-active' : ''}`}
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 6,
          width: '100%',
          padding: '7px 10px',
          textAlign: 'left',
        }}
      >
        <span
          style={{
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
            flex: 1,
            minWidth: 0,
          }}
          className="shell-dataset-option-name"
        >
          {label}
        </span>
        {isActive && <span className="shell-dataset-active-dot" aria-hidden />}
      </button>
    )
  },
)
DatasetOption.displayName = 'DatasetOption'
