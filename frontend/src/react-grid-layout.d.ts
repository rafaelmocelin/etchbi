declare module 'react-grid-layout' {
  import type { ComponentType, ReactNode } from 'react'

  export interface Layout {
    i: string
    x: number
    y: number
    w: number
    h: number
    minW?: number
    minH?: number
    isDraggable?: boolean
    isResizable?: boolean
  }

  export type CompactType = 'vertical' | 'horizontal' | null

  type LayoutCallback = (
    layout: Layout[],
    oldItem: Layout,
    newItem: Layout,
  ) => void

  interface ResponsiveProps {
    children?: ReactNode
    layouts?: Record<string, Layout[]>
    breakpoints?: Record<string, number>
    cols?: Record<string, number>
    compactType?: CompactType
    preventCollision?: boolean
    allowOverlap?: boolean
    rowHeight?: number
    isDraggable?: boolean
    isResizable?: boolean
    draggableCancel?: string
    margin?: [number, number]
    containerPadding?: [number, number] | Record<string, [number, number]>
    className?: string
    onLayoutChange?: (layout: Layout[]) => void
    onDragStart?: LayoutCallback
    onDrag?: LayoutCallback
    onDragStop?: LayoutCallback
    onResizeStart?: LayoutCallback
    onResize?: LayoutCallback
    onResizeStop?: LayoutCallback
  }

  export const Responsive: ComponentType<ResponsiveProps>
  export function WidthProvider<T>(component: T): T
}
