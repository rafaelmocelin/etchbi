// Generate the exact DatabaseEngine union for tsc from the reviewed packages.
// Only the public setup fields are bundled. No backend module runs in Node.
import {
  existsSync,
  lstatSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  renameSync,
  writeFileSync,
} from 'node:fs'
import { dirname, resolve } from 'node:path'
import { z } from 'zod'

const settings = z.strictObject({
  label: z.string().min(1),
  default_port: z.int().min(1).max(65535),
  identifier_quote: z.string().length(1),
  verified_tls_option: z.boolean(),
  postgres_url: z.boolean(),
  host_help: z.string(),
  connection_help: z.string(),
  select_help: z.string(),
})

const root = resolve(import.meta.dirname, '../../backend/query/adapters')
const engines = Object.create(null)
for (const name of readdirSync(root).sort()) {
  const directory = resolve(root, name)
  const manifest = resolve(directory, 'engine.json')
  if (!existsSync(manifest)) continue
  const entry = resolve(directory, '__init__.py')
  if (
    name === 'file' ||
    !/^[a-z][a-z0-9_]{0,31}$/.test(name) ||
    !lstatSync(directory).isDirectory() ||
    !lstatSync(manifest).isFile() ||
    !existsSync(entry) ||
    !lstatSync(entry).isFile()
  )
    throw new Error(`Invalid database adapter package: ${name}`)
  engines[name] = settings.parse(JSON.parse(readFileSync(manifest, 'utf8')))
}
if (!engines.postgresql)
  throw new Error('The PostgreSQL adapter is required for sample and file data.')

const target = resolve(import.meta.dirname, '../.cache/database-engines.json')
const contents = JSON.stringify(engines) + '\n'
if (!existsSync(target) || readFileSync(target, 'utf8') !== contents) {
  mkdirSync(dirname(target), { recursive: true })
  const temporary = `${target}.${process.pid}`
  writeFileSync(temporary, contents)
  renameSync(temporary, target)
}
