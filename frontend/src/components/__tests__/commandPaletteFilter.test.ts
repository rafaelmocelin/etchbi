import {
  commandPaletteFilter,
  type PaletteItem,
} from '@/components/commandPaletteFilter'

const ITEMS: PaletteItem[] = [
  {
    id: 'conversation-1',
    type: 'conversation',
    label: 'Revenue follow-up',
    parentDatasetName: 'Orders',
    href: '/datasets/ds-orders/chat/conv-1',
    recentRank: 2,
  },
  {
    id: 'conversation-2',
    type: 'conversation',
    label: 'Churn deep dive',
    parentDatasetName: 'Customers',
    href: '/datasets/ds-customers/chat/conv-2',
  },
  {
    id: 'pin-1',
    type: 'pin',
    label: 'Top SKUs',
    parentDatasetName: 'Orders',
    href: '/datasets/ds-orders/pins',
    recentRank: 1,
  },
  {
    id: 'dashboard-1',
    type: 'dashboard',
    label: 'Executive Overview',
    parentDatasetName: 'Finance',
    href: '/datasets/ds-finance/dashboards/dash-1',
    recentRank: 0,
  },
  {
    id: 'dataset-1',
    type: 'dataset',
    label: 'Orders dataset',
    parentDatasetName: 'Warehouse',
    href: '/datasets/ds-orders/chat',
  },
  {
    id: 'action-go-dashboards',
    type: 'action',
    label: 'Go to dashboards',
    keywords: ['go dashboards'],
    actionId: 'go-dashboards',
  },
  {
    id: 'action-new-chat',
    type: 'action',
    label: 'New chat',
    keywords: ['go chat', 'new chat'],
    actionId: 'new-chat',
    quickAction: true,
  },
  {
    id: 'action-add-connection',
    type: 'action',
    label: 'Add connection',
    keywords: ['new connection'],
    actionId: 'add-connection',
    quickAction: true,
  },
]

describe('commandPaletteFilter', () => {
  it('returns up to five recent items when the query is empty', () => {
    const result = commandPaletteFilter(ITEMS, '')

    expect(result).toEqual([
      {
        key: 'conversations',
        label: 'Conversations',
        items: [ITEMS[0]],
      },
      {
        key: 'pins',
        label: 'Kept Answers',
        items: [ITEMS[2]],
      },
      {
        key: 'dashboards',
        label: 'Reports',
        items: [ITEMS[3]],
      },
    ])
  })

  it('falls back to quick actions for empty query when no recents exist', () => {
    const result = commandPaletteFilter(
      ITEMS.map((item) => ({ ...item, recentRank: undefined })),
      '',
    )

    expect(result).toEqual([
      {
        key: 'actions',
        label: 'Actions',
        items: [ITEMS[6], ITEMS[7]],
      },
    ])
  })

  it('matches case-insensitively against item label and parent dataset name', () => {
    const result = commandPaletteFilter(ITEMS, 'ord')

    expect(result).toEqual([
      {
        key: 'conversations',
        label: 'Conversations',
        items: [ITEMS[0]],
      },
      {
        key: 'pins',
        label: 'Kept Answers',
        items: [ITEMS[2]],
      },
      {
        key: 'datasets',
        label: 'Datasets',
        items: [ITEMS[4]],
      },
    ])
  })

  it('boosts more recent matches ahead of older ones within a group', () => {
    const result = commandPaletteFilter(
      [
        ITEMS[0],
        {
          ...ITEMS[1],
          id: 'conversation-3',
          label: 'Revenue snapshot',
          parentDatasetName: 'Orders',
          recentRank: 0,
        },
      ],
      'revenue',
    )

    expect(result).toEqual([
      {
        key: 'conversations',
        label: 'Conversations',
        items: [
          expect.objectContaining({ id: 'conversation-3' }),
          expect.objectContaining({ id: 'conversation-1' }),
        ],
      },
    ])
  })

  it('matches typed commands through their registered keywords', () => {
    const result = commandPaletteFilter(ITEMS, 'go dash')

    expect(result).toEqual([
      {
        key: 'actions',
        label: 'Actions',
        items: [ITEMS[5]],
      },
    ])
  })

  it('keeps group ordering stable and excludes unmatched items', () => {
    const result = commandPaletteFilter(
      [
        {
          ...ITEMS[0],
          label: 'Go review',
        },
        {
          ...ITEMS[4],
          label: 'Go-live dataset',
        },
        ITEMS[5],
        ITEMS[7],
      ],
      'go',
    )

    expect(result).toEqual([
      {
        key: 'conversations',
        label: 'Conversations',
        items: [expect.objectContaining({ label: 'Go review' })],
      },
      {
        key: 'datasets',
        label: 'Datasets',
        items: [expect.objectContaining({ label: 'Go-live dataset' })],
      },
      {
        key: 'actions',
        label: 'Actions',
        items: [ITEMS[5]],
      },
    ])
  })
})
