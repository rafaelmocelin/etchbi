import { checkReport, readReport, REPORT_LIMITS } from './report'
import type { Cell, View } from './report'
import { columnLabel, dateColumns } from './viewData'

const decoder = new TextDecoder('utf-8', { fatal: true })
const encoder = new TextEncoder()
class ImportError extends Error {}

function dimensions(rows: number, width: number) {
  if (width > REPORT_LIMITS.columns) throw new ImportError('Use at most 128 columns.')
  if (rows > REPORT_LIMITS.rows || rows * width > REPORT_LIMITS.cells)
    throw new ImportError('Use at most 50,000 data rows and 500,000 cells.')
}

function field(value: string) {
  if (value.length > 32768 || (value.length > 8192 && encoder.encode(value).length > 32768))
    throw new ImportError('Use at most 32 KiB per cell.')
  return value || null
}

function headers(row: Cell[]) {
  const used = new Set<string>()
  return row.map((value, index) => {
    const name = String(value ?? '')
      .trim()
      .normalize('NFKD')
      .replace(/\p{M}/gu, '')
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '_')
      .replace(/^_|_$/g, '')
    const base = (!name ? 'column_' + (index + 1) : /^\d/.test(name) ? 'c_' + name : name).slice(
      0,
      55,
    )
    let key = base
    for (let n = 2; used.has(key); n++) {
      const suffix = '_' + n
      key = base.slice(0, 55 - suffix.length) + suffix
    }
    used.add(key)
    return key
  })
}

function numeric(text: string) {
  if (!/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(text)) return false
  const value = Number(text)
  if (!Number.isFinite(value)) return false
  if (!Number.isInteger(value)) return true
  return (
    Number.isSafeInteger(value) &&
    Math.abs(value) < 1e15 &&
    text.split(/[eE]/)[0].replace(/^[+-]?0*|\./g, '').length <= 15 &&
    (value !== 0 || !/[1-9]/.test(text.split(/[eE]/)[0]))
  )
}

// Infer a whole column before converting anything. Mixed labels and long identifiers
// stay intact, even when the first few cells look like measures.
function infer(rows: Cell[][], index: number) {
  let numbers = true
  let booleans = true
  for (const row of rows) {
    const value = row[index]
    if (value === null) continue
    const text = String(value).trim()
    numbers &&= numeric(text) && !/^0\d/.test(text)
    booleans &&= /^(true|false)$/i.test(text)
    if (!numbers && !booleans) return
  }
  for (const row of rows) {
    const value = row[index]
    if (value !== null) row[index] = numbers ? Number(value) : /^true$/i.test(String(value).trim())
  }
}

export function parseDelimited(text: string, separator: ',' | '\t') {
  if (text.length > REPORT_LIMITS.bytes || encoder.encode(text).length > REPORT_LIMITS.bytes)
    throw new ImportError('The file exceeds 10 MiB.')
  let columns: string[] = []
  const rows: Cell[][] = []
  let index = text.startsWith('\uFEFF') ? 1 : 0
  while (index < text.length) {
    const row: Cell[] = []
    while (true) {
      dimensions(rows.length + 1, row.length + 1)
      const quoted = text[index] === '"'
      if (quoted) index++
      const start = index
      while (index < text.length) {
        const char = text[index]
        if (index - start > 65536) throw new ImportError('Use at most 32 KiB per cell.')
        if (char === '"') {
          if (!quoted) throw new ImportError('Unexpected quote in a field.')
          if (text[index + 1] !== '"') break
          index++
        } else if (!quoted && (char === separator || char === '\n' || char === '\r')) break
        index++
      }
      const raw = text.slice(start, index)
      if (quoted && text[index++] !== '"') throw new ImportError('Missing closing quote.')
      row.push(field(quoted ? raw.replaceAll('""', '"') : raw))
      if (index >= text.length) break
      const next = text[index++]
      if (next === separator) continue
      if (next !== '\r' && next !== '\n')
        throw new ImportError('Unexpected text after closing quote.')
      if (next === '\r' && text[index] === '\n') index++
      break
    }
    if (!columns.length) columns = headers(row)
    else {
      if (row.length !== columns.length)
        throw new ImportError('Match each row to the header width.')
      rows.push(row)
    }
  }
  if (!columns.length) throw new ImportError('Include a header row.')
  columns.forEach((_, i) => infer(rows, i))
  return { columns, rows }
}

type Sheet = ReturnType<typeof parseDelimited>

function starter({ columns, rows }: Sheet, name: string, now: Date) {
  const dates = dateColumns({ columns, rows })
  const measures = columns
    .filter(
      (_, i) =>
        rows.some((row) => typeof row[i] === 'number') &&
        rows.every((row) => row[i] === null || typeof row[i] === 'number'),
    )
    .slice(0, 3)
  const category = columns.find((column, i) => {
    if (dates.some((date) => date.column === column)) return false
    const values = new Set<string>()
    for (const row of rows) {
      const value = row[i]
      if (value === null) continue
      if (typeof value !== 'string') return false
      values.add(value)
      if (values.size > 50) return false
    }
    return values.size > 0
  })
  const views: View[] = measures.map((y) => ({
    title: columnLabel(y),
    type: 'number',
    aggregate: 'sum',
    y,
  }))
  const y = measures[0]
  if (y && dates.length)
    views.push({
      title: columnLabel(y) + ' over time',
      type: 'line',
      x: dates[0].column,
      y,
      aggregate: 'sum',
    })
  if (y && category)
    views.push({
      title: columnLabel(y) + ' by ' + columnLabel(category).toLowerCase(),
      type: 'bar',
      x: category,
      y,
      aggregate: 'sum',
    })
  views.push({ title: 'Rows', type: 'table' })
  return checkReport({
    version: 1,
    columns,
    rows,
    views,
    title: ('Local file · ' + name).slice(0, 240).replace(/[\ud800-\udbff]$/, ''),
    source: 'Numbers stay in this browser. The snapshot date is the day you opened the file.',
    as_of: new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10),
  })
}

export async function readLocalFile(file: File, now = new Date()): ReturnType<typeof readReport> {
  if (!/\.(csv|tsv|xlsx)$/i.test(file.name) || file.size > REPORT_LIMITS.bytes)
    return readReport(file)
  const excel = /\.xlsx$/i.test(file.name)
  try {
    const buffer = await file.arrayBuffer()
    const sheet = excel
      ? await parseWorkbook(buffer)
      : parseDelimited(decoder.decode(buffer), /\.tsv$/i.test(file.name) ? '\t' : ',')
    return starter(sheet, file.name, now)
  } catch (error) {
    if (error instanceof ImportError) return { error: error.message }
    return {
      error: excel
        ? 'Corrupt or unsupported XLSX workbook. Export as CSV and try again.'
        : 'Could not read the file. Choose a UTF-8 CSV or TSV file.',
    }
  }
}

const inflatedLimit = 40 * 1024 * 1024
const invalidWorkbook = 'Corrupt or unsupported XLSX workbook. Export as CSV and try again.'
function requireValid(condition: unknown): asserts condition {
  if (!condition) throw new ImportError(invalidWorkbook)
}

const checksums = Uint32Array.from({ length: 256 }, (_, n) => {
  for (let i = 0; i < 8; i++) n = (n >>> 1) ^ (n & 1 ? 0xedb88320 : 0)
  return n
})

async function inflate(bytes: Uint8Array<ArrayBuffer>, size: number) {
  let stream: DecompressionStream
  try {
    stream = new DecompressionStream('deflate-raw')
  } catch {
    throw new ImportError('This browser cannot decompress XLSX files. Export as CSV and try again.')
  }
  const reader = new Blob([bytes]).stream().pipeThrough(stream).getReader()
  const output = new Uint8Array(size)
  let offset = 0
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      if (offset + value.length > size)
        throw new ImportError('XLSX data exceeds its declared size.')
      output.set(value, offset)
      offset += value.length
    }
    requireValid(offset === size)
    return output
  } finally {
    await reader.cancel().catch(() => {})
  }
}

// Validate the central directory before opening any part. Each part can be read
// once and its output is bounded by its share of the archive-wide budget.
function archive(buffer: ArrayBuffer) {
  if (buffer.byteLength > REPORT_LIMITS.bytes) throw new ImportError('The file exceeds 10 MiB.')
  const data = new DataView(buffer)
  const short = (p: number) => data.getUint16(p, true)
  const long = (p: number) => data.getUint32(p, true)
  const text = (p: number, n: number) => decoder.decode(new Uint8Array(buffer, p, n))
  let end = buffer.byteLength - 22
  const minimum = Math.max(0, end - 65535)
  while (
    end >= minimum &&
    (long(end) !== 0x06054b50 || end + 22 + short(end + 20) !== buffer.byteLength)
  )
    end--
  requireValid(end >= minimum && long(end + 4) === 0)
  const count = short(end + 10)
  if (count > 512) throw new ImportError('Use an XLSX archive with at most 512 entries.')
  let p = long(end + 16)
  requireValid(short(end + 8) === count && p + long(end + 12) === end)
  if (typeof DecompressionStream === 'undefined')
    throw new ImportError('This browser cannot decompress XLSX files. Export as CSV and try again.')
  const entries = new Map<string, () => Promise<string>>()
  let total = 0
  for (let i = 0; i < count; i++) {
    requireValid(p + 46 <= end && long(p) === 0x02014b50)
    const flags = short(p + 8)
    const method = short(p + 10)
    const crc = long(p + 16)
    const compressed = long(p + 20)
    const size = long(p + 24)
    const length = short(p + 28)
    requireValid(p + 46 + length <= end)
    const name = text(p + 46, length)
    const local = long(p + 42)
    if (flags & 0x41) throw new ImportError('Encrypted XLSX files are unsupported. Export as CSV.')
    total += size
    if (total > inflatedLimit) throw new ImportError('Expanded XLSX data must fit in 40 MiB.')
    requireValid((method === 0 || method === 8) && !entries.has(name) && short(p + 34) === 0)
    requireValid(
      local + 30 <= long(end + 16) &&
        long(local) === 0x04034b50 &&
        short(local + 6) === flags &&
        short(local + 8) === method &&
        short(local + 26) === length &&
        text(local + 30, length) === name,
    )
    const start = local + 30 + length + short(local + 28)
    requireValid(start + compressed <= long(end + 16) && (method !== 0 || size === compressed))
    entries.set(name, async () => {
      const bytes = new Uint8Array(buffer, start, compressed)
      const result = method === 0 ? bytes : await inflate(bytes, size)
      let sum = -1
      for (const byte of result) sum = checksums[(sum ^ byte) & 255] ^ (sum >>> 8)
      requireValid(~sum >>> 0 === crc)
      return decoder.decode(result)
    })
    p += 46 + length + short(p + 30) + short(p + 32)
  }
  requireValid(p === end)
  return async (name: string, root: string, optional = false) => {
    const read = entries.get(name)
    if (!read && optional) return null
    requireValid(read)
    entries.delete(name)
    const xml = await read()
    requireValid(!/<!DOCTYPE/i.test(xml))
    // Reject oversized worksheets before DOMParser builds nodes for every cell.
    let rows = 0
    let cells = 0
    let width = 0
    let widest = 0
    for (const [, tag] of xml.matchAll(/<(?:[\w.-]+:)?(row|c|si)(?=[\s/>])/g)) {
      if (tag === 'row') {
        dimensions(++rows - 1, widest)
        width = 0
      } else {
        if (tag === 'c') {
          widest = Math.max(widest, ++width)
          dimensions(rows - 1, widest)
        }
        if (++cells > REPORT_LIMITS.cells + REPORT_LIMITS.columns)
          throw new ImportError('Use at most 500,000 cells.')
      }
    }
    const doc = new DOMParser().parseFromString(xml, 'application/xml')
    requireValid(
      doc.documentElement.localName === root &&
        !doc.getElementsByTagNameNS('*', 'parsererror').length,
    )
    return doc.documentElement
  }
}

function elements(parent: Element, name: string) {
  return Array.from(parent.getElementsByTagNameNS('*', name))
}

function richText(parent: Element) {
  return field(
    elements(parent, 't')
      .filter((node) => node.parentElement?.localName !== 'rPh')
      .map((node) => node.textContent)
      .join(''),
  )
}

function dateStyles(styles: Element | null) {
  const formats = new Set([14, 15, 16, 17, 22])
  const dates = new Set<number>()
  if (!styles) return dates
  for (const format of elements(styles, 'numFmt')) {
    const code = format.getAttribute('formatCode')?.replace(/"[^"]*"|\[[^\]]*\]|\\./g, '')
    if (code && /[yd]/i.test(code)) formats.add(Number(format.getAttribute('numFmtId')))
  }
  const xfs = elements(styles, 'cellXfs')[0]
  if (xfs)
    elements(xfs, 'xf').forEach((xf, i) => {
      if (formats.has(Number(xf.getAttribute('numFmtId')))) dates.add(i)
    })
  return dates
}

export async function parseWorkbook(buffer: ArrayBuffer): Promise<Sheet> {
  const part = archive(buffer)
  const workbook = (await part('xl/workbook.xml', 'workbook'))!
  const rels = (await part('xl/_rels/workbook.xml.rels', 'Relationships'))!
  const relationships = new Map(
    elements(rels, 'Relationship').map((node) => [node.getAttribute('Id'), node]),
  )
  let rel: Element | undefined
  for (const sheet of elements(workbook, 'sheet')) {
    if (sheet.hasAttribute('state') && sheet.getAttribute('state') !== 'visible') continue
    const id = Array.from(sheet.attributes).find((attr) => attr.localName === 'id')?.value
    requireValid(id)
    const entry = relationships.get(id)
    requireValid(entry)
    const type = entry.getAttribute('Type')
    if (type && !type.endsWith('/worksheet')) continue
    rel = entry
    break
  }
  const target = rel?.getAttribute('Target')
  requireValid(target && rel?.getAttribute('TargetMode') !== 'External' && !target.includes('..'))
  const path = target.startsWith('/') ? target.slice(1) : 'xl/' + target.replace(/^\.\//, '')
  const strings = await part('xl/sharedStrings.xml', 'sst', true)
  const shared = strings ? elements(strings, 'si').map(richText) : []
  const dates = dateStyles(await part('xl/styles.xml', 'styleSheet', true))
  const epoch1904 = /^(1|true)$/.test(
    elements(workbook, 'workbookPr')[0]?.getAttribute('date1904') ?? '',
  )
  const worksheet = (await part(path, 'worksheet'))!
  const data = elements(worksheet, 'sheetData')[0]
  requireValid(data)
  const rows: Cell[][] = []
  let width = 0
  for (const node of elements(data, 'row')) {
    const row: Cell[] = []
    for (const cell of elements(node, 'c')) {
      const ref = cell.getAttribute('r')
      if (ref) {
        const letters = /^([A-Z]{1,3})[1-9]\d*$/.exec(ref)?.[1]
        requireValid(letters)
        let position = 0
        for (const char of letters) position = position * 26 + char.charCodeAt(0) - 64
        dimensions(rows.length, position)
        requireValid(position > row.length)
        while (row.length < position - 1) row.push(null)
      }
      dimensions(rows.length, row.length + 1)
      const type = cell.getAttribute('t') ?? 'n'
      const value = field(elements(cell, 'v')[0]?.textContent ?? '')
      if (type === 'inlineStr') row.push(richText(cell))
      else if (value === null) row.push(null)
      else if (type === 's') {
        requireValid(/^\d+$/.test(value) && Number(value) < shared.length)
        row.push(shared[Number(value)])
      } else if (type === 'b') {
        requireValid(value === '1' || value === '0')
        row.push(value === '1')
      } else if (type === 'n') {
        const number = Number(value)
        requireValid(Number.isFinite(number) && !!value.trim())
        if (dates.has(Number(cell.getAttribute('s'))) && number >= 0 && number < 2957000) {
          const totalSeconds = Math.round(number * 86400)
          const whole = Math.floor(totalSeconds / 86400)
          const seconds = totalSeconds - whole * 86400
          const suffix = seconds
            ? new Date(seconds * 1000).toISOString().slice(10, 19) + 'Z'
            : ''
          if (!epoch1904 && whole === 60) {
            row.push(`1900-02-29${suffix}`)
          } else {
            const epoch = epoch1904 ? '1904-01-01' : whole < 60 ? '1899-12-31' : '1899-12-30'
            const iso = new Date(Date.parse(epoch) + (whole * 86400 + seconds) * 1000).toISOString()
            row.push(seconds ? iso.slice(0, 19) + 'Z' : iso.slice(0, 10))
          }
        } else row.push(numeric(value) ? number : value)
      } else {
        requireValid(['str', 'd', 'e'].includes(type))
        row.push(value)
      }
    }
    width = Math.max(width, row.length)
    dimensions(rows.length, width)
    rows.push(row)
  }
  requireValid(width > 0)
  for (const row of rows) while (row.length < width) row.push(null)
  return { columns: headers(rows.shift()!), rows }
}
