export type PaletteGroupKey =
  | 'conversations'
  | 'pins'
  | 'dashboards'
  | 'datasets'
  | 'actions'

export type PaletteItemType =
  | 'conversation'
  | 'pin'
  | 'dashboard'
  | 'dataset'
  | 'action'

export interface PaletteItem {
  id: string
  type: PaletteItemType
  label: string
  parentDatasetName?: string | null
  datasetId?: string
  href?: string
  actionId?: string
  keywords?: string[]
  recentRank?: number
  quickAction?: boolean
}

export interface PaletteGroupResult {
  key: PaletteGroupKey
  label: string
  items: PaletteItem[]
}

const GROUPS: Array<{ key: PaletteGroupKey; label: string; types: PaletteItemType[] }> = [
  { key: 'conversations', label: 'Conversations', types: ['conversation'] },
  { key: 'pins', label: 'Kept Answers', types: ['pin'] },
  { key: 'dashboards', label: 'Reports', types: ['dashboard'] },
  { key: 'datasets', label: 'Datasets', types: ['dataset'] },
  { key: 'actions', label: 'Actions', types: ['action'] },
]

const TYPE_TO_GROUP = new Map<PaletteItemType, PaletteGroupKey>(
  GROUPS.flatMap((group) => group.types.map((type) => [type, group.key] as const)),
)

export function commandPaletteFilter(
  items: PaletteItem[],
  query: string,
): PaletteGroupResult[] {
  const normalizedQuery = normalize(query)

  if (!normalizedQuery) {
    const recents = items
      .filter((item) => typeof item.recentRank === 'number')
      .sort((a, b) => (a.recentRank ?? Number.MAX_SAFE_INTEGER) - (b.recentRank ?? Number.MAX_SAFE_INTEGER))
      .slice(0, 5)

    if (recents.length > 0) {
      return groupItems(recents)
    }

    return groupItems(items.filter((item) => item.type === 'action' && item.quickAction))
  }

  const scored = items
    .map((item) => ({ item, score: scoreItem(item, normalizedQuery) }))
    .filter((entry) => entry.score > Number.NEGATIVE_INFINITY)

  const byGroup = new Map<PaletteGroupKey, Array<{ item: PaletteItem; score: number }>>()
  for (const entry of scored) {
    const key = TYPE_TO_GROUP.get(entry.item.type)
    if (!key) continue
    const group = byGroup.get(key) ?? []
    group.push(entry)
    byGroup.set(key, group)
  }

  return GROUPS.flatMap((group) => {
    const entries = byGroup.get(group.key)
    if (!entries || entries.length === 0) return []

    entries.sort((a, b) => {
      if (a.score !== b.score) return b.score - a.score
      const aRecent = a.item.recentRank ?? Number.MAX_SAFE_INTEGER
      const bRecent = b.item.recentRank ?? Number.MAX_SAFE_INTEGER
      if (aRecent !== bRecent) return aRecent - bRecent
      return a.item.label.localeCompare(b.item.label)
    })

    return [
      {
        key: group.key,
        label: group.label,
        items: entries.map((entry) => entry.item),
      },
    ]
  })
}

function groupItems(items: PaletteItem[]): PaletteGroupResult[] {
  return GROUPS.flatMap((group) => {
    const grouped = items.filter((item) => TYPE_TO_GROUP.get(item.type) === group.key)
    if (grouped.length === 0) return []
    return [{ key: group.key, label: group.label, items: grouped }]
  })
}

function scoreItem(item: PaletteItem, query: string): number {
  const fields = [
    item.label,
    item.parentDatasetName ?? '',
    ...(item.keywords ?? []),
  ].map(normalize)

  let bestScore = Number.NEGATIVE_INFINITY

  for (const field of fields) {
    if (!field.includes(query)) continue
    let score = 1
    if (field.startsWith(query)) score += 2
    if (field === query) score += 4
    if (typeof item.recentRank === 'number') {
      score += Math.max(0, 5 - item.recentRank)
    }
    bestScore = Math.max(bestScore, score)
  }

  return bestScore
}

function normalize(value: string): string {
  return value.trim().toLowerCase()
}
