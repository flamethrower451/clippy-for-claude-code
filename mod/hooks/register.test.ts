import { expect, test } from 'claude-code/testing'

test('a session waiting on the person is passed to the desktop', async ($, on) => {
  const files: Record<string, string> = {}
  on('fs.write', (_, e) => { files[e.path] = e.text; return { value: undefined } })
  on('session.id', () => ({ value: 'abc' }))
  on('session.state', (_, e) => ({ status: e.status }))
  await $.session.state({ status: 'waiting', waitingFor: 'permission prompt' })
  for (let i = 0; i < 50 && !Object.keys(files).length; i++) await Promise.resolve()
  const [path, text] = Object.entries(files)[0] ?? ['', '{}']
  expect(path.replaceAll('\\', '/')).toMatch(/link\/abc.json$/)
  expect(JSON.parse(text).waitingFor).toBe('permission prompt')
})

test('usage limits are passed to the desktop', async ($, on) => {
  const files: Record<string, string> = {}
  on('fs.write', (_, e) => { files[e.path] = e.text; return { value: undefined } })
  on('session.id', () => ({ value: 'abc' }))
  on('session.measure', (_, e) => ({ changed: e.changed }))
  await $.session.measure({
    context: {} as never,
    rateLimits: [{ kind: 'five_hour', percentUsed: 47, resetsAt: '2026-12-23T06:40:00.000Z' }],
    changed: ['rateLimits'],
  })
  for (let i = 0; i < 50 && !Object.keys(files).length; i++) await Promise.resolve()
  const data = JSON.parse(Object.values(files)[0] ?? '{}')
  expect(data.usage[0].used).toBe(47)
  expect(data.usageAt > 0).toBe(true)
})
