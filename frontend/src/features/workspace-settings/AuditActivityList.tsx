import { ChevronRight } from 'lucide-react'

import type { AuditLogEntry } from './api'
import { auditActivity } from './auditActivity'

export function AuditActivityList({ entries }: { entries: AuditLogEntry[] }) {
  return (
    <ul aria-label="Audit events" className="divide-y divide-rule">
      {entries.map((entry) => {
        const { title, version, time, actor, recipient } = auditActivity(entry)
        return (
          <li key={entry.id} className="text-sm [overflow-wrap:anywhere]">
            <details className="group">
              <summary className="flex cursor-pointer items-start gap-2 py-3 hover:bg-raised focus-visible:outline-ink">
                <ChevronRight aria-hidden className="mt-0.5 size-4 shrink-0 text-ink-soft group-open:rotate-90" />
                <span className="grid min-w-0 flex-1 gap-1 lg:grid-cols-[2fr_1fr_auto] lg:gap-4">
                  <span>
                    <span className="font-medium text-ink">{title}</span>
                    {version || recipient ? (
                      <span className="block text-xs text-ink-soft">{version ?? recipient}</span>
                    ) : null}
                  </span>
                  <span className="text-ink-soft">
                    <span>{actor}</span>
                    {entry.actor_email && actor !== entry.actor_email ? (
                      <span className="block text-xs">{entry.actor_email}</span>
                    ) : null}
                  </span>
                  <time dateTime={entry.created_at} className="text-xs tabular-nums text-ink-soft">{time}</time>
                </span>
              </summary>
              <dl className="grid gap-x-4 gap-y-1 bg-raised p-3 text-xs sm:grid-cols-[auto_1fr]">
                {title !== entry.event_type && <><dt>Event</dt><dd>{entry.event_type}</dd></>}
                <dt>Event ID</dt><dd>{entry.id}</dd>
                <dt>Target</dt><dd>{entry.target_type}</dd>
                <dt>Target ID</dt><dd>{entry.target_id}</dd>
                {entry.actor_user_id && <><dt>Actor ID</dt><dd>{entry.actor_user_id}</dd></>}
              </dl>
            </details>
          </li>
        )
      })}
    </ul>
  )
}
