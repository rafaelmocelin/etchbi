import { ModelSetupHint, type ModelSetup } from '@/components/ModelSetupHint'
import { Panel } from '@/components/ui/panel'
import { SectionLabel } from '@/components/ui/section-label'
import { Button } from '@/components/ui/button'
import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Input } from '@/components/ui/input'

import type { RelationColumn, RelationPreview, TableReference } from '@/features/configurator/api'
import {
  ArrowRightIcon,
  ChevronDownIcon,
  ChevronRightIcon,
  SearchIcon,
} from '@/features/configurator/components/icons'
import {
  capColumnsForDisplay,
  existingRelationAction,
  existingRelationFooter,
  formatSampleValue,
  groupRelationsBySchema,
  relationInUsePillLabel,
  relationRowSubtitle,
  previewHeaderLine,
  sampleCaptionLine,
  type SchemaGroup,
} from '@/features/configurator/tablePicker'
import { routePath } from '@/lib/routePolicy'

const MAX_VISIBLE_COLUMNS = 7

interface Step2TableProps {
  errorMessage: string | null
  existingDatasetId: string | null
  isLoading: boolean
  onBack: () => void
  modelSetup?: ModelSetup
  onContinue: () => void
  onSearchChange: (value: string) => void
  onSelect: (table: TableReference) => void
  searchValue: string
  selectedTable: TableReference | null
  tables: TableReference[]
  preview: RelationPreview | null
  isLoadingPreview: boolean
  previewError: string | null
}

function LoadingDots() {
  return (
    <span className="cf-dots" role="status" aria-label="Loading">
      <span />
      <span />
      <span />
    </span>
  )
}

function isSameRelation(a: TableReference | null, b: TableReference): boolean {
  return a !== null && a.schema_name === b.schema_name && a.table_name === b.table_name
}

function TableRow({
  relation,
  isSelected,
  onSelect,
}: {
  relation: TableReference
  isSelected: boolean
  onSelect: (table: TableReference) => void
}) {
  const inUsePill = relationInUsePillLabel(relation)
  const rowRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    if (isSelected) {
      rowRef.current?.scrollIntoView?.({ block: 'nearest' })
    }
  }, [isSelected])

  return (
    <button
      aria-label={`Select ${relation.schema_name}.${relation.table_name}`}
      aria-pressed={isSelected}
      className="cf-tbl"
      data-on={isSelected ? '1' : '0'}
      onClick={() => onSelect(relation)}
      ref={rowRef}
      type="button"
    >
      <span className="cf-extracted-123">
        <span className="cf-mono cf-extracted-124">{relation.table_name}</span>
        <span className="cf-extracted-125">{relationRowSubtitle(relation.row_estimate)}</span>
      </span>
      <span className="cf-extracted-126">
        {inUsePill ? (
          <span className="dx-pill cf-extracted-127" data-tone="ghost">
            {inUsePill}
          </span>
        ) : null}
        {isSelected ? (
          <span className="cf-extracted-128">
            <ChevronRightIcon size={13} strokeWidth={2.4} />
          </span>
        ) : null}
      </span>
    </button>
  )
}

function SchemaGroupBlock({
  group,
  collapsed,
  onToggle,
  selectedTable,
  onSelect,
}: {
  group: SchemaGroup<TableReference>
  collapsed: boolean
  onToggle: () => void
  selectedTable: TableReference | null
  onSelect: (table: TableReference) => void
}) {
  return (
    <div>
      <button aria-expanded={!collapsed} className="cf-tbl-group" onClick={onToggle} type="button">
        <span className="cf-tbl-group__chevron" data-open={collapsed ? '0' : '1'}>
          <ChevronDownIcon size={11} strokeWidth={2.6} />
        </span>
        <SectionLabel className="cf-eyebrow">{group.countLabel}</SectionLabel>
      </button>
      {collapsed ? null : (
        <div className="cf-extracted-129">
          {group.relations.map((relation) => (
            <TableRow
              isSelected={isSameRelation(selectedTable, relation)}
              key={`${relation.schema_name}.${relation.table_name}`}
              onSelect={onSelect}
              relation={relation}
            />
          ))}
        </div>
      )}
    </div>
  )
}

function ColumnChipsList({ columns }: { columns: RelationColumn[] }) {
  if (columns.length === 0) {
    return <span className="cf-extracted-130">No columns identified.</span>
  }

  const { visible, remaining } = capColumnsForDisplay(columns, MAX_VISIBLE_COLUMNS)

  return (
    <div className="cf-extracted-131">
      {visible.map((column) => (
        <span className="cf-col-chip" key={column.name}>
          {column.name}
          <span className="cf-col-chip__type">{column.data_type}</span>
        </span>
      ))}
      {remaining > 0 ? <span className="cf-extracted-132">+{remaining} more</span> : null}
    </div>
  )
}

function SampleRowsTable({ rows }: { rows: Array<Record<string, unknown>> }) {
  if (rows.length === 0) {
    return <span className="cf-extracted-133">No sample rows.</span>
  }

  const columns = Object.keys(rows[0] ?? {})

  return (
    <div className="cf-extracted-134">
      <table className="dx-table">
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column}>{column}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            // Sample rows have no stable id of their own to key on.
            <tr key={index}>
              {columns.map((column) => {
                const value = row[column]
                return (
                  <td className={typeof value === 'number' ? 'num' : undefined} key={column}>
                    {formatSampleValue(value)}
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function PreviewPanel({
  selectedTable,
  preview,
  isLoadingPreview,
  previewError,
  onBack,
  modelSetup,
  onContinue,
}: {
  selectedTable: TableReference | null
  preview: RelationPreview | null
  isLoadingPreview: boolean
  previewError: string | null
  onBack: () => void
  modelSetup?: ModelSetup
  onContinue: () => void
}) {
  const columnCount = preview?.columns.length ?? null
  const rowEstimate = preview?.row_estimate ?? selectedTable?.row_estimate ?? null
  const existingDatasetId = selectedTable?.existing_dataset_id ?? null
  const relationAction = existingRelationAction(selectedTable)
  const setup = selectedTable && relationAction === 'profile' ? modelSetup : undefined

  return (
    <div className="cf-preview">
      <div className="cf-preview__body">
        {selectedTable === null ? (
          <div className="cf-extracted-135">
            <p className="cf-extracted-136">
              Select a table on the left to preview its columns and a sample of its rows.
            </p>
          </div>
        ) : (
          <>
            <div className="cf-extracted-137">
              <div className="cf-extracted-138">
                <div className="cf-mono cf-extracted-139">
                  {selectedTable.schema_name}.{selectedTable.table_name}
                </div>
                <div className="cf-extracted-140">
                  {previewHeaderLine(selectedTable.kind, columnCount, rowEstimate)}
                </div>
              </div>
              <div className="cf-extracted-141" />
              {existingDatasetId && relationAction === 'continue' ? (
                <Link
                  className="dx-pill cf-extracted-142"
                  data-tone="ghost"
                  to={routePath('datasetConfigure', { datasetId: existingDatasetId })}
                >
                  Configuration in progress
                </Link>
              ) : existingDatasetId ? (
                <Link
                  className="dx-pill cf-extracted-143"
                  data-tone="ghost"
                  to={routePath('datasetSettings', { datasetId: existingDatasetId })}
                >
                  Already a dataset
                </Link>
              ) : (
                <span className="dx-pill cf-extracted-144" data-tone="sage">
                  Not used by a dataset yet
                </span>
              )}
            </div>

            {previewError ? (
              <div className="cf-extracted-145">
                <span className="cf-extracted-146">
                  Couldn&apos;t load a preview: {previewError}
                </span>
              </div>
            ) : (
              <>
                <div className="cf-extracted-147">
                  <SectionLabel className="cf-eyebrow cf-extracted-148">Columns</SectionLabel>
                  {isLoadingPreview ? (
                    <LoadingDots />
                  ) : (
                    <ColumnChipsList columns={preview?.columns ?? []} />
                  )}
                </div>

                <div className="cf-extracted-149">
                  <SectionLabel className="cf-eyebrow cf-extracted-150">
                    {isLoadingPreview || preview === null
                      ? 'Sample'
                      : sampleCaptionLine(preview.sample_rows.length, rowEstimate)}
                  </SectionLabel>
                  {isLoadingPreview ? (
                    <LoadingDots />
                  ) : (
                    <SampleRowsTable rows={preview?.sample_rows ?? []} />
                  )}
                </div>
              </>
            )}
          </>
        )}
      </div>

      <div className="cf-preview__footer">
        <span className="cf-extracted-151">
          {setup ? (
            <>The Configurator needs a model. <ModelSetupHint setup={setup} /></>
          ) : existingRelationFooter(relationAction)}
        </span>
        <div className="cf-extracted-152" />
        <Button className="cf-btn" onClick={onBack} type="button">
          Back
        </Button>
        {relationAction === 'profile' && !setup ? (
          <Button
            className="cf-btn cf-btn--brand"
            disabled={selectedTable === null}
            onClick={onContinue}
            type="button"
          >
            Profile this table
            <ArrowRightIcon size={13} strokeWidth={2.2} />
          </Button>
        ) : relationAction === 'continue' && existingDatasetId !== null ? (
          <Link
            className="cf-btn cf-btn--brand"
            to={routePath('datasetConfigure', { datasetId: existingDatasetId })}
          >
            Continue configuration
            <ArrowRightIcon size={13} strokeWidth={2.2} />
          </Link>
        ) : existingDatasetId !== null ? (
          <Link
            className="cf-btn cf-btn--brand"
            to={routePath('datasetChat', { datasetId: existingDatasetId })}
          >
            Open the existing dataset
            <ArrowRightIcon size={13} strokeWidth={2.2} />
          </Link>
        ) : null}
      </div>
    </div>
  )
}

export function Step2Table({
  errorMessage,
  existingDatasetId,
  isLoading,
  onBack,
  modelSetup,
  onContinue,
  onSearchChange,
  onSelect,
  searchValue,
  selectedTable,
  tables,
  preview,
  isLoadingPreview,
  previewError,
}: Step2TableProps) {
  const [collapsedSchemas, setCollapsedSchemas] = useState<Set<string>>(new Set())

  function toggleSchema(schema: string) {
    setCollapsedSchemas((prev) => {
      const next = new Set(prev)
      if (next.has(schema)) {
        next.delete(schema)
      } else {
        next.add(schema)
      }
      return next
    })
  }

  function handleSearchKeyDown(event: React.KeyboardEvent<HTMLInputElement>) {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
    event.preventDefault()

    const flat = groups.flatMap((group) => group.relations)
    if (flat.length === 0) return

    const currentIndex = selectedTable
      ? flat.findIndex((relation) => isSameRelation(selectedTable, relation))
      : -1
    const delta = event.key === 'ArrowDown' ? 1 : -1
    const nextIndex =
      currentIndex === -1
        ? event.key === 'ArrowDown'
          ? 0
          : flat.length - 1
        : Math.min(Math.max(currentIndex + delta, 0), flat.length - 1)

    const next = flat[nextIndex]
    if (next) onSelect(next)
  }

  if (isLoading) {
    return (
      <Panel className="cf-card cf-card--fill">
        <div className="cf-extracted-153">
          <LoadingDots />
          <span className="cf-extracted-154">Loading tables…</span>
          <Button className="cf-btn" onClick={onBack} type="button">Back</Button>
        </div>
      </Panel>
    )
  }

  const groups = groupRelationsBySchema(tables, searchValue)
  const tableWord = tables.length === 1 ? 'table' : 'tables'

  return (
    <Panel className="cf-card cf-card--fill">
      {errorMessage ? (
        <div className="cf-extracted-155">
          <span className="cf-extracted-156">{errorMessage}</span>
          {existingDatasetId ? (
            <div className="cf-extracted-157">
              <Link
                className="cf-btn cf-extracted-158"
                to={routePath('datasetSettings', { datasetId: existingDatasetId })}
              >
                Open semantic layer
              </Link>
              <Link
                className="cf-btn cf-extracted-159"
                to={routePath('datasetChat', { datasetId: existingDatasetId })}
              >
                Go to existing dataset
              </Link>
            </div>
          ) : null}
        </div>
      ) : null}

      <div className="cf-tbl-split">
        <div className="cf-tbl-pane">
          <div className="cf-extracted-160">
            <label className="sr-only" htmlFor="configurator-table-search">
              Search tables
            </label>
            <div className="cf-extracted-161">
              <span className="cf-search__icon">
                <SearchIcon />
              </span>
              <Input
                className="cf-search"
                id="configurator-table-search"
                onChange={(event) => onSearchChange(event.target.value)}
                onKeyDown={handleSearchKeyDown}
                placeholder={`Search ${tables.length} ${tableWord}…`}
                value={searchValue}
              />
            </div>
          </div>

          <div className="cf-tbl-list">
            {groups.length === 0 ? (
              <div className="cf-extracted-162">No matching tables.</div>
            ) : (
              groups.map((group) => (
                <SchemaGroupBlock
                  collapsed={collapsedSchemas.has(group.schema)}
                  group={group}
                  key={group.schema}
                  onSelect={onSelect}
                  onToggle={() => toggleSchema(group.schema)}
                  selectedTable={selectedTable}
                />
              ))
            )}
          </div>
        </div>

        <PreviewPanel
          isLoadingPreview={isLoadingPreview}
          onBack={onBack}
          modelSetup={modelSetup}
          onContinue={onContinue}
          preview={preview}
          previewError={previewError}
          selectedTable={selectedTable}
        />
      </div>
    </Panel>
  )
}
