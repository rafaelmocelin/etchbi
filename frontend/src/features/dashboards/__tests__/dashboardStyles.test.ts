import { readFileSync } from 'fs'
import { resolve } from 'path'

const mainSource = readFileSync(resolve(__dirname, '../../../main.tsx'), 'utf-8')
const widgetTokensCss = readFileSync(
  resolve(__dirname, '../../../styles/widget-tokens.css'),
  'utf-8',
)
const dashboardsCss = readFileSync(
  resolve(__dirname, '../../../styles/dashboards.css'),
  'utf-8',
)
const dashboardTileSource = readFileSync(
  resolve(__dirname, '../components/DashboardTile.tsx'),
  'utf-8',
)

describe('dashboard styling contracts', () => {
  it('loads react-grid-layout vendor CSS from the frontend entrypoint', () => {
    expect(mainSource).toContain("import 'react-grid-layout/css/styles.css'")
  })

  it('defines the RGL override block in widget-tokens.css', () => {
    expect(widgetTokensCss).toContain('.react-grid-placeholder')
    expect(widgetTokensCss).toContain(
      '.dashboard-grid-layout .react-grid-item > .react-resizable-handle',
    )
    expect(widgetTokensCss).toContain('width: 32px')
    expect(widgetTokensCss).toContain('height: 32px')
    expect(widgetTokensCss).toContain('.react-draggable-dragging')
    expect(widgetTokensCss).toContain('.react-grid-item.cssTransforms')
    expect(widgetTokensCss).toContain(
      '.dashboard-grid-layout .react-grid-item:hover > .react-resizable-handle',
    )
    expect(widgetTokensCss).toContain('cursor: nwse-resize')
  })

  it('keeps edit-mode drag feedback to cursor affordances without a hover fill', () => {
    expect(widgetTokensCss).not.toContain('.dashboard-tile.is-editing::before')
    expect(widgetTokensCss).not.toContain('.dashboard-tile.is-editing:hover::before')
    expect(widgetTokensCss).not.toContain('button.dashboard-tile-title:hover')
    expect(widgetTokensCss).toContain('.dashboard-tile.is-editing .dashboard-tile-header')
    expect(widgetTokensCss).toContain('cursor: grab')
    expect(widgetTokensCss).toContain('cursor: grabbing')
  })

  it('styles the tile headline bar and its inline-rename control', () => {
    expect(widgetTokensCss).toContain('.dashboard-tile-header')
    expect(widgetTokensCss).toContain('align-items: center')
    expect(widgetTokensCss).toContain('min-height: 56px')
    expect(widgetTokensCss).toContain('padding: 0 24px')
    expect(widgetTokensCss).toContain('.dashboard-tile-title')
    expect(widgetTokensCss).not.toContain('.dashboard-tile-by')
    expect(dashboardTileSource).not.toContain('Break down by')
    expect(dashboardsCss).toContain('padding-top: 0')
    // The edit-mode headline reads as click-to-rename, not a drag target.
    expect(widgetTokensCss).toContain('button.dashboard-tile-title')
    expect(widgetTokensCss).toContain('cursor: text')
  })

  it('lifts an open tile menu above sticky widget headers', () => {
    expect(widgetTokensCss).toContain(
      '.dashboard-grid-layout .react-grid-item:has(.dashboard-tile.is-menu-open)',
    )
    expect(widgetTokensCss).toContain('.dashboard-tile.is-menu-open .dashboard-tile-header')
    expect(widgetTokensCss).toContain('z-index: 30')
    expect(dashboardTileSource).not.toContain("overflow: menuOpen ? 'visible' : 'hidden'")
  })

  it('lets a trend chart take the height of its report tile and keeps 240px elsewhere', () => {
    expect(widgetTokensCss).toMatch(/\.widget-chart-fill\s*\{\s*height:\s*240px/)
    expect(dashboardsCss).toContain('.dx-tile__widget:has(> section > .widget-chart-fill)')
    expect(dashboardsCss).toMatch(/\.dx-tile__widget \.widget-chart-fill\s*\{[^}]*flex:\s*1 1 0/)
    expect(dashboardsCss).toMatch(/\.dx-tile__widget \.widget-chart-fill\s*\{[^}]*height:\s*auto/)
  })

  it('lets a tile scroll its bar rows (so "More below" shows) while chat keeps the card scroll', () => {
    // Inside a tile the row container must not scroll or shrink on its own.
    expect(dashboardsCss).toMatch(
      /\.dx-tile__widget \.widget-bars-rows\s*\{[^}]*flex:\s*none\s*!important/,
    )
    expect(dashboardsCss).toMatch(
      /\.dx-tile__widget \.widget-bars-rows\s*\{[^}]*overflow:\s*visible\s*!important/,
    )
    // The card's inline height: 100% must not clip the rows inside a tile.
    expect(dashboardsCss).toMatch(
      /\.dx-tile__widget > section:has\(> \.widget-bars-rows\)\s*\{[^}]*height:\s*auto\s*!important/,
    )
    // Scoped to the tile: no unscoped rule that would change chat or Kept Answer.
    expect(dashboardsCss).not.toMatch(/(^|\n)\.widget-bars-rows\s*\{/)
  })
})
