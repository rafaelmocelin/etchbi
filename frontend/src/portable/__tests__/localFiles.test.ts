import { Blob as NodeBlob } from 'node:buffer'
import { crc32, deflateRawSync } from 'node:zlib'
import { afterEach, expect, it, vi } from 'vitest'
import { parseDelimited, parseWorkbook, readLocalFile } from '../localFiles'

afterEach(() => {
  vi.unstubAllGlobals()
})

it('preserves quoted fields and infers types across the entire column', () => {
  const sheet = parseDelimited(
    '\uFEFF  Café Name ,Café name,Value,Flag,ID,empty\r\n"Jo, ""Z""","a\r\nb",2.5,TRUE,1234567890123456,\r\nAna,,1e2,false,12,',
    ',',
  )
  expect(sheet.columns).toEqual(['cafe_name', 'cafe_name_2', 'value', 'flag', 'id', 'empty'])
  expect(sheet.rows).toEqual([
    ['Jo, "Z"', 'a\r\nb', 2.5, true, '1234567890123456', null],
    ['Ana', null, 100, false, '12', null],
  ])
  expect(parseDelimited('x\ty\n"\t"\t009\n', '\t').rows).toEqual([['\t', '009']])
  const name = 'a'.repeat(60)
  const columns = parseDelimited(name + ',' + name + ',9,,', ',').columns
  expect(new Set(columns).size).toBe(5)
  expect(columns.every((c) => /^[a-z][a-z0-9_]{0,54}$/.test(c))).toBe(true)
})

it.each([
  ['a\n"broken', /closing quote/],
  ['a,b\n1', /width/],
  ['a\n' + 'é'.repeat(16385), /32 KiB/],
  ['a,'.repeat(128), /128/],
  ['a\n'.repeat(50002), /50,000/],
  [('a,'.repeat(99) + 'a\n').repeat(5002), /500,000/],
  ['a'.repeat(10485761), /10 MiB/],
] as const)('rejects malformed or oversized input %#', (text, error) => {
  expect(() => parseDelimited(text, ',')).toThrow(error)
})

it('builds validated local views and a local calendar snapshot date', async () => {
  const file = new File([], 'orders.tsv')
  const data = 'When\tSite\tUnits\tViews\tOrders\tOther\n2026-01-01\tSão Paulo\t1\t2\t3\t4'
  Object.defineProperty(file, 'arrayBuffer', {
    value: async () => new TextEncoder().encode(data).buffer,
  })
  const { value } = await readLocalFile(file, new Date(2026, 0, 5, 23))
  expect(value?.as_of).toBe('2026-01-05')
  expect(value?.views.map((v) => v.type)).toEqual([
    'number',
    'number',
    'number',
    'line',
    'bar',
    'table',
  ])
  expect(value?.views[3]).toMatchObject({ x: 'when', y: 'units', aggregate: 'sum' })
  expect(value?.views[4].x).toBe('site')
})

const workbook = {
  'xl/workbook.xml':
    '<workbook xmlns:r="urn:rels"><sheets><sheet state="hidden" r:id="one"/><sheet r:id="two"/></sheets></workbook>',
  'xl/_rels/workbook.xml.rels':
    '<Relationships><Relationship Id="one" Target="missing.xml"/><Relationship Id="two" Target="/xl/worksheets/sheet2.xml"/></Relationships>',
  'xl/sharedStrings.xml': '<sst><si><r><t>Caf</t></r><r><t>é</t></r></si></sst>',
  'xl/styles.xml':
    '<styleSheet><cellXfs><xf numFmtId="0"/><xf numFmtId="14"/></cellXfs></styleSheet>',
  'xl/worksheets/sheet2.xml': `<worksheet><sheetData>
    <row><c t="inlineStr"><is><t>Site</t></is></c><c t="str"><v>Units</v></c><c t="str"><v>Active</v></c><c/><c t="str"><v>Day</v></c></row>
    <row><c t="s"><v>0</v></c><c><f>1+1</f><v>2</v></c><c t="b"><v>1</v></c><c r="E2" s="1"><v>45292</v></c></row>
    </sheetData></worksheet>`,
}

// Minimal ZIP fixtures with independent Node CRC and raw DEFLATE implementations.
function zip(method: number, parts: Record<string, string> = workbook) {
  const locals: Buffer[] = []
  const directory: Buffer[] = []
  let offset = 0
  for (const [path, xml] of Object.entries(parts)) {
    const name = Buffer.from(path)
    const raw = Buffer.from(xml)
    const bytes = method === 8 ? deflateRawSync(raw) : raw
    const local = Buffer.alloc(30)
    local.writeUInt32LE(0x04034b50)
    local.writeUInt16LE(20, 4)
    local.writeUInt16LE(method, 8)
    local.writeUInt32LE(crc32(raw), 14)
    local.writeUInt32LE(bytes.length, 18)
    local.writeUInt32LE(raw.length, 22)
    local.writeUInt16LE(name.length, 26)
    const entry = Buffer.alloc(46)
    entry.writeUInt32LE(0x02014b50)
    local.copy(entry, 6, 4)
    entry.writeUInt32LE(offset, 42)
    locals.push(local, name, bytes)
    directory.push(entry, name)
    offset += local.length + name.length + bytes.length
  }
  const end = Buffer.alloc(22)
  end.writeUInt32LE(0x06054b50)
  end.writeUInt16LE(directory.length / 2, 8)
  end.writeUInt16LE(directory.length / 2, 10)
  end.writeUInt32LE(Buffer.concat(directory).length, 12)
  end.writeUInt32LE(offset, 16)
  return Uint8Array.from(Buffer.concat([...locals, ...directory, end])).buffer
}

it.each([0, 8])(
  'reads visible worksheet, shared, inline, cached, sparse and date cells (method %i)',
  async (method) => {
    vi.stubGlobal('Blob', NodeBlob)
    expect(await parseWorkbook(zip(method))).toEqual({
      columns: ['site', 'units', 'active', 'column_4', 'day'],
      rows: [['Café', 2, true, null, '2024-01-01']],
    })
  },
)

it('preserves Excel date-time serials and serial 60 as text instead of additive measures', async () => {
  vi.stubGlobal('Blob', NodeBlob)
  const buffer = zip(0, {
    ...workbook,
    'xl/worksheets/sheet2.xml': `<worksheet><sheetData>
      <row><c t="inlineStr"><is><t>Created</t></is></c><c t="inlineStr"><is><t>Leap</t></is></c><c t="inlineStr"><is><t>Rollover</t></is></c><c t="inlineStr"><is><t>Units</t></is></c></row>
      <row><c s="1"><v>45292.5</v></c><c s="1"><v>60</v></c><c s="1"><v>45292.9999999</v></c><c><v>7</v></c></row>
      <row><c s="1"><v>45293.25</v></c><c s="1"><v>60.5</v></c><c s="1"><v>60.9999999</v></c><c><v>3</v></c></row>
    </sheetData></worksheet>`,
  })
  expect(await parseWorkbook(buffer)).toEqual({
    columns: ['created', 'leap', 'rollover', 'units'],
    rows: [
      ['2024-01-01T12:00:00Z', '1900-02-29', '2024-01-02', 7],
      ['2024-01-02T06:00:00Z', '1900-02-29T12:00:00Z', '1900-03-01', 3],
    ],
  })
  const file = new File([], 'events.xlsx')
  Object.defineProperty(file, 'arrayBuffer', { value: async () => buffer })
  const result = await readLocalFile(file, new Date(2026, 0, 10))
  expect(result.error).toBeUndefined()
  expect(result.value?.views.filter((v) => v.type === 'number').map((v) => v.y)).toEqual(['units'])
})

it('suggests CSV without raw decompression support', async () => {
  vi.stubGlobal('DecompressionStream', undefined)
  await expect(parseWorkbook(zip(8))).rejects.toThrow(/CSV/)
})

it('rejects encrypted, corrupt, oversized and falsely declared ZIP entries', async () => {
  vi.stubGlobal('Blob', NodeBlob)
  for (const [at, value, error] of [
    [8, 1, /Encrypted/],
    [16, 0, /Corrupt/],
    [24, 40 * 1024 * 1024, /40 MiB/],
    [24, 1, /declared size/],
  ] as const) {
    const buffer = zip(8)
    const view = new DataView(buffer)
    const central = view.getUint32(buffer.byteLength - 6, true)
    view.setUint32(central + at, value, true)
    await expect(parseWorkbook(buffer)).rejects.toThrow(error)
  }
  const many = zip(0)
  new DataView(many).setUint16(many.byteLength - 12, 513, true)
  await expect(parseWorkbook(many)).rejects.toThrow(/512/)
  await expect(parseWorkbook(new ArrayBuffer(10485761))).rejects.toThrow(/10 MiB/)
})

it.each([
  '<row><c r="DY1"/></row>',
  '<row/>'.repeat(50002),
  '<row><c t="s"><v>2</v></c></row>',
  '<row>',
])('rejects invalid or oversized sheets %#', async (xml) => {
  const buffer = zip(0, {
    ...workbook,
    'xl/worksheets/sheet2.xml': '<worksheet><sheetData>' + xml + '</sheetData></worksheet>',
  })
  await expect(parseWorkbook(buffer)).rejects.toThrow()
})
