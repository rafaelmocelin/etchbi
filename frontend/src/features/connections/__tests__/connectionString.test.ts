import { parseConnectionString } from '@/features/connections/connectionString'

describe('parseConnectionString', () => {
  describe('postgresql:// / postgres:// URIs', () => {
    it('parses a full URI with user, password, host, port, and database', () => {
      expect(parseConnectionString('postgresql://etchbi_ro:secret@dwh.internal:5433/gold')).toEqual({
        host: 'dwh.internal',
        port: 5433,
        username: 'etchbi_ro',
        password: 'secret',
        database_name: 'gold',
        name: 'gold',
      })
    })

    it('accepts the postgres:// alias scheme', () => {
      const result = parseConnectionString('postgres://user@host/db')
      expect(result).not.toBeNull()
      expect(result?.host).toBe('host')
    })

    it('decodes a percent-encoded password', () => {
      const result = parseConnectionString('postgresql://user:p%40ss%20word@host:5432/db')
      expect(result?.password).toBe('p@ss word')
    })

    it('defaults the port to 5432 when missing', () => {
      const result = parseConnectionString('postgresql://user@host/db')
      expect(result?.port).toBe(5432)
    })

    it('parses with no user present', () => {
      const result = parseConnectionString('postgresql://host:5432/db')
      expect(result).toEqual({
        host: 'host',
        port: 5432,
        database_name: 'db',
        name: 'db',
      })
      expect(result?.username).toBeUndefined()
      expect(result?.password).toBeUndefined()
    })

    it('strips brackets from an IPv6 host', () => {
      const result = parseConnectionString('postgresql://user:pass@[::1]:5432/db')
      expect(result?.host).toBe('::1')
    })

    it('parses an IPv6 host with no explicit port', () => {
      const result = parseConnectionString('postgresql://user@[2001:db8::1]/db')
      expect(result?.host).toBe('2001:db8::1')
      expect(result?.port).toBe(5432)
    })

    it('ignores query parameters', () => {
      const result = parseConnectionString(
        'postgresql://user:pass@host:5432/db?sslmode=require&application_name=etchbi',
      )
      expect(result).toEqual({
        host: 'host',
        port: 5432,
        username: 'user',
        password: 'pass',
        database_name: 'db',
        name: 'db',
      })
    })

    it('derives the display name from the host when there is no database segment', () => {
      const result = parseConnectionString('postgresql://user@dwh.panther.internal:5432')
      expect(result?.name).toBe('dwh.panther.internal')
      expect(result?.database_name).toBeUndefined()
    })

    it('returns null for a bare scheme with no host', () => {
      expect(parseConnectionString('postgresql:///dbname')).toBeNull()
    })

    it('returns null for a URI that fails to parse', () => {
      expect(parseConnectionString('postgresql://[not-valid-ipv6/db')).toBeNull()
    })
  })

  describe('libpq key=value DSNs', () => {
    it('parses a full DSN', () => {
      expect(
        parseConnectionString('host=dwh.internal port=5433 dbname=gold user=etchbi_ro password=secret'),
      ).toEqual({
        host: 'dwh.internal',
        port: 5433,
        database_name: 'gold',
        username: 'etchbi_ro',
        password: 'secret',
        name: 'gold',
      })
    })

    it('defaults the port to 5432 when missing', () => {
      const result = parseConnectionString('host=dwh.internal dbname=gold user=etchbi_ro')
      expect(result?.port).toBe(5432)
    })

    it('parses with no user present', () => {
      const result = parseConnectionString('host=dwh.internal dbname=gold')
      expect(result?.username).toBeUndefined()
      expect(result?.host).toBe('dwh.internal')
    })

    it('handles a single-quoted value with a space', () => {
      const result = parseConnectionString("host=dwh.internal password='p@ss word' dbname=gold")
      expect(result?.password).toBe('p@ss word')
    })

    it('handles a backslash-escaped quote inside a quoted value', () => {
      const result = parseConnectionString("host=dwh.internal password='it\\'s a secret' dbname=gold")
      expect(result?.password).toBe("it's a secret")
    })

    it('falls back to hostaddr when host is absent', () => {
      const result = parseConnectionString('hostaddr=10.0.0.5 dbname=gold')
      expect(result?.host).toBe('10.0.0.5')
    })

    it('derives the display name from the host when dbname is absent', () => {
      const result = parseConnectionString('host=dwh.internal user=etchbi_ro')
      expect(result?.name).toBe('dwh.internal')
    })
  })

  describe('garbage input', () => {
    it('returns null for empty input', () => {
      expect(parseConnectionString('')).toBeNull()
      expect(parseConnectionString('   ')).toBeNull()
    })

    it('returns null for plain prose', () => {
      expect(parseConnectionString('please connect me to the database')).toBeNull()
    })

    it('returns null for an unrelated URI scheme', () => {
      expect(parseConnectionString('https://example.com/db')).toBeNull()
    })

    it('returns null for a string with no recognizable key=value pairs', () => {
      expect(parseConnectionString('just some random text without equals signs')).toBeNull()
    })
  })
})
