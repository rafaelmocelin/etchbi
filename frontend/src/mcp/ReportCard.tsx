import { useState } from 'react'
import { ArrowUpRight, ChartBar, ChartLine, Table2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import type { Report, ReportView } from './report'

function Rows({ view, selected }: { view: ReportView; selected?: number }) {
  return (
    // The result can be both wider and taller than the iframe.
    // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
    <div className="table-scroll" role="region" aria-label={view.title} tabIndex={0}>
      <Table aria-label={view.title}>
        <TableHeader>
          <TableRow>
            {view.columns.map((column) => (
              <TableHead key={column.key} scope="col" className={column.numeric ? 'numeric' : ''}>
                {column.label}
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {view.cells.map((row, i) => (
            <TableRow key={i} aria-current={selected === i || undefined}>
              {row.map((value, j) => (
                <TableCell key={j} className={view.columns[j].numeric ? 'figures numeric' : ''}>
                  {value}
                </TableCell>
              ))}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}

function Chart({ view }: { view: ReportView }) {
  const { bars, line } = view
  const [table, setTable] = useState(false)
  const [selected, select] = useState<number>()
  const Icon = table ? (line ? ChartLine : ChartBar) : Table2
  return (
    <>
      <div className="chart-actions">
        <span className="caption">
          {table ? view.count : line ? 'Select a point for details.' : 'Select a bar for details.'}
        </span>
        <Button size="sm" variant="ghost" onClick={() => setTable(!table)}>
          <Icon aria-hidden="true" strokeWidth={1.5} />
          {table ? 'Show chart' : 'Show table'}
        </Button>
      </div>
      {table ? (
        <Rows view={view} selected={selected} />
      ) : (
        <>
          {line && (
            <div role="group" aria-label={view.title}>
              <span className="caption">{line.seriesLabel}</span>
              <svg className="trend" viewBox="0 0 510 220">
                {line.yTicks.map(({ y, label, zero }, i) => (
                  <g key={i} aria-hidden="true">
                    <line
                      x1="20"
                      x2="400"
                      y1={y}
                      y2={y}
                      className={zero ? 'baseline' : undefined}
                    />
                    <text x="412" y={y} dominantBaseline="middle">
                      {label}
                    </text>
                  </g>
                ))}
                {line.xLabels.map(({ x, label, anchor }) => (
                  <text key={x} x={x} y="211" textAnchor={anchor} aria-hidden="true">
                    {label}
                  </text>
                ))}
                <polyline points={line.points.map(({ x, y }) => [x, y].join(',')).join(' ')} />
                {line.points.map(({ x, y, label, display, rowIndex, targetWidth }) => {
                  const toggle = () => select(rowIndex === selected ? undefined : rowIndex)
                  return (
                    <g
                      key={rowIndex}
                      role="button"
                      tabIndex={0}
                      aria-label={label + ' ' + display}
                      aria-pressed={selected === rowIndex}
                      onClick={toggle}
                      onKeyDown={(event) => {
                        if (event.key === 'Enter' || event.key === ' ') {
                          event.preventDefault()
                          toggle()
                        }
                      }}
                    >
                      <rect
                        x={x - targetWidth / 2}
                        y={y - 20}
                        width={targetWidth}
                        height="40"
                        fill="transparent"
                      />
                      <circle
                        cx={x}
                        cy={y}
                        r={Math.min(4, targetWidth / 4)}
                        className="marker"
                        pointerEvents="none"
                      />
                    </g>
                  )
                })}
              </svg>
            </div>
          )}
          {bars && (
            <div className="bars" role="group" aria-label={view.title}>
              {bars.items.map(({ label, display, left, width }, index) => (
                <button
                  type="button"
                  key={index}
                  aria-pressed={index === selected}
                  onClick={() => select(index === selected ? undefined : index)}
                >
                  <span>{label}</span>
                  <span className="widget-bar-track" aria-hidden="true">
                    <span className="fill" style={{ left: `${left}%`, width: `${width}%` }} />
                    {bars.zero !== undefined && (
                      <span className="zero" style={{ left: `${bars.zero}%` }} />
                    )}
                  </span>
                  <span className="figures">{display}</span>
                </button>
              ))}
            </div>
          )}
          <div role="status" aria-atomic="true">
            {selected !== undefined && (
              <dl className="inspection">
                {view.columns.map((column, index) => (
                  <div key={column.key}>
                    <dt className="label">{column.label}</dt>
                    <dd className={column.numeric ? 'figures' : ''}>
                      {view.cells[selected][index]}
                    </dd>
                  </div>
                ))}
              </dl>
            )}
          </div>
        </>
      )}
    </>
  )
}

function Figure({ view }: { view: ReportView }) {
  return (
    <>
      <div className="widget-figure figures">{view.figure}</div>
      {view.comparison && <div className={view.comparison.tone}>{view.comparison.description}</div>}
    </>
  )
}

function View({ view }: { view: ReportView }) {
  return (
    <>
      {view.notice && (
        <p className={view.empty ? 'caption' : view.failed ? 'failure' : 'warning'} role="status">
          {view.notice}
        </p>
      )}
      {view.figure ? (
        <Figure view={view} />
      ) : view.bars || view.line ? (
        <Chart view={view} />
      ) : view.columns.length ? (
        <Rows view={view} />
      ) : null}
    </>
  )
}

type OpenLink = (url: string) => Promise<boolean>

function ReportLink({ link, openLink }: { link?: string; openLink?: OpenLink }) {
  const [blocked, setBlocked] = useState(false)
  if (!link) return null
  if (!openLink || blocked)
    return (
      <span className="caption" role="status">
        Use the Report link in the conversation.
      </span>
    )
  return (
    <Button
      size="sm"
      variant="link"
      onClick={async () => {
        if (!(await openLink(link))) setBlocked(true)
      }}
    >
      Open in EtchBI <ArrowUpRight aria-hidden="true" strokeWidth={1.5} />
    </Button>
  )
}

export function ReportCard({ report, openLink }: { report: Report; openLink?: OpenLink }) {
  const { title, version, notice, headlines, views } = report
  const [active, setActive] = useState(String(report.initial))
  const current = views[Number(active)]
  const time = current ? current.time : headlines[0]?.time
  return (
    <main>
      <header>
        <div>
          <span className="label">Published report{version && ` · v${version}`}</span>
          <h1>{title}</h1>
        </div>
        {headlines.length > 0 && (
          <div className="headlines">
            {headlines.map((headline, i) => (
              <div className="headline" key={i}>
                <span className="label">{headline.title}</span>
                <Figure view={headline} />
              </div>
            ))}
          </div>
        )}
      </header>
      {notice && (
        <p className="warning" role="status">
          {notice}
        </p>
      )}
      {(current || !headlines.length) && (
        <section className="widget-frame widget-frame--chart" aria-label="Report views">
          {!current ? (
            <p className="caption">This report has no views.</p>
          ) : views.length === 1 ? (
            <>
              <h2>{current.title}</h2>
              <View view={current} />
            </>
          ) : (
            <Tabs value={active} onValueChange={setActive}>
              <TabsList aria-label="Report views">
                {views.map((view, i) => (
                  <TabsTrigger value={String(i)} key={i} aria-description={view.notice}>
                    {view.title}
                    {view.notice && !view.empty && (
                      <span className={view.failed ? 'failure' : 'warning'} aria-hidden="true">
                        !
                      </span>
                    )}
                  </TabsTrigger>
                ))}
              </TabsList>
              {views.map((view, i) => (
                <TabsContent value={String(i)} key={i}>
                  <View view={view} />
                </TabsContent>
              ))}
            </Tabs>
          )}
        </section>
      )}
      <footer>
        {time && <span>Refreshed {time}</span>}
        <ReportLink link={report.link} openLink={openLink} />
      </footer>
    </main>
  )
}
