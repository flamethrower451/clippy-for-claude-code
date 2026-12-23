import type { EngineInterface, Register, SessionRateLimit } from 'claude-code'

// Only watches the session: it adds no tool and no text to requests, so it uses no tokens.
/** Clippy's folder: the one this add-on's folder is in. */
const home = ($: EngineInterface): string => $.plugin.root.replaceAll('\\', '/').replace(/\/[^/]+\/?$/, '')

type Link = {
  status: string
  waitingFor?: string
  statusAt: number
  helloAt: number
  compacting: boolean
  usage?: { kind: string; used: number; resetsAt?: string }[]
  usageAt?: number
}

const link: Link = { status: 'idle', statusAt: 0, helloAt: 0, compacting: false }
let writes: Promise<void> = Promise.resolve()

/** Hands Clippy the latest state, one write at a time. */
const tell = ($: EngineInterface, change: Partial<Link>): Promise<void> => {
  Object.assign(link, change)
  const text = JSON.stringify(link)
  writes = writes
    .then(async () => $.fs.write(`${home($)}/link/${await $.session.id()}.json`, text))
    .catch(() => {})
  return writes
}

/** The plan's 5-hour and weekly limits, as the last reply reported them: nothing is requested for this. */
const tellUsage = async ($: EngineInterface, limits: readonly SessionRateLimit[]): Promise<void> => {
  if (!limits.length) return
  await tell($, {
    usage: limits.map(w => ({ kind: w.kind, used: w.percentUsed, resetsAt: w.resetsAt })),
    usageAt: Date.now(),
  })
}

const isAway = async ($: EngineInterface): Promise<boolean> => {
  try {
    return JSON.parse(await $.fs.read(`${home($)}/clippy.json`)).away === true
  } catch {
    return false
  }
}

/** Opened through Explorer so he outlives this session; a second copy closes itself. */
const wake = async ($: EngineInterface): Promise<void> => {
  if (await isAway($)) return
  const running = await $.process.run(['tasklist', '/fi', 'windowtitle eq Clippy', '/fo', 'csv', '/nh'])
  if (running.stdout.includes('pythonw.exe')) return
  await $.process.run(['explorer.exe', `${home($)}/Start Clippy.bat`.replaceAll('/', '\\')])
}

export const register: Register = on => {
  on('session.start', ($, e, next) => {
    void tell($, { helloAt: Date.now() })
    void wake($).catch(() => {})
    return next(e)
  })

  on('session.state', ($, e, next) => {
    void tell($, { status: e.status, waitingFor: e.waitingFor, statusAt: Date.now() })
    return next(e)
  })

  on('session.measure', ($, e, next) => {
    void tellUsage($, e.rateLimits)
    return next(e)
  })

  on('session.compact', async ($, e, next) => {
    if (e.agentId !== undefined || e.trigger === 'precompute') return next(e)
    void tell($, { compacting: true })
    try {
      return await next(e)
    } finally {
      void tell($, { compacting: false })
    }
  })

  on('session.end', async ($, e, next) => {
    await writes
    await $.fs.remove(`${home($)}/link/${e.sessionId}.json`).catch(() => {})
    return next(e)
  })
}
