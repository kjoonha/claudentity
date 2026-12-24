import { expect, mock, test } from 'claude-code/testing'
import { ICONS, lastJson, ownCommand, ownPowerShell, statusBits, statusRow, withRow } from './register'

type Run = { argv: readonly string[], init?: { env?: Record<string, string>, stdin?: string, cwd?: string } }

let learnedOut: any = { identity: null, today: 0, lines: [] }  // claudentity learned --session <id> --json
let learnedGate: Promise<void> | null = null  // while set, a claudentity learned answers (as it was asked) only once it resolves
let sessionRecord: string | null = null  // sessions/sid-1.json in claudentity's home; null: no such file
let promptHookOut: any = {}  // claudentity hook prompt: what the session's identity learned elsewhere
let contexts: (readonly string[] | undefined)[] = []  // the context each prompt carried
let noPython3 = false  // python3 does not run here (the Windows Store stub): python does

let pythons: Record<string, string> = {}  // what `python3` and `python` say their own path is
let offerHookOut: any = {}  // claudentity hook person: the offer to join the project's team
let forgetOut: any = {}  // claudentity forget

function answer(args: readonly string[]) {
  if (args[0] === 'learned') return learnedOut
  if (args[0] === 'hook' && args[1] === 'prompt') return promptHookOut
  if (args[0] === 'hook' && args[1] === 'person') return offerHookOut
  if (args[0] === 'forget') return forgetOut
  return {}
}

// claudentity's record of this session (sessions/sid-1.json): what the mod reads to know the session is bound
function sessionFile(on: any) {
  on('fs.read', () => (sessionRecord === null ? { deny: 'missing' } : { value: sessionRecord }))
}

function engine(on: any, runs: Run[]) {
  on('process.run', (_: any, e: Run) => {
    runs.push({ argv: e.argv, init: e.init })
    if (noPython3 && e.argv[0] === 'python3') return { value: { exitCode: 9009, stdout: '', stderr: 'Python was not found' } }
    if (e.argv[1] === '-I') return { value: { exitCode: 0, stdout: pythons[e.argv[0]!] ?? '', stderr: '' } }
    if (e.argv[2] === 'learned' && learnedOut === 'fail') return { value: { exitCode: 2, stdout: '', stderr: 'boom' } }
    if (e.argv[2] === 'learned' && learnedGate) {
      const stdout = JSON.stringify(learnedOut)
      return learnedGate.then(() => ({ value: { exitCode: 0, stdout, stderr: '' } }))
    }
    return { value: { exitCode: 0, stdout: JSON.stringify(answer(e.argv.slice(2))), stderr: '' } }
  })
  on('session.id', () => ({ value: 'sid-1' }))
  on('session.usage', () => ({ value: { startedAt: 0, context: { window: 200000, percent: 34, breakdown: { isAutoCompactEnabled: true } }, rateLimits: [], cost: { usd: 1.2 } } }))
  on('session.model', () => ({ value: 'claude-sonnet-5-5' }))
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('prompt.submit', (_: any, e: any) => {
    contexts.push(e.context)
    return { text: e.text }
  })
  on('turn.complete', () => ({ text: '' }))
}

const TURN = { answer: '', durationMs: 1, isAborted: false, turnId: 't1' }

const BAND = {
  plugin: 'claudentity', component: 'AbovePrompt', requestId: 'band', surface: 'terminal',
  props: { hasSurvey: false, isCollapsed: false, isWorking: false, maxRows: 20, bodyColumns: 80,
    scroll: { offset: 0, bodyRows: 20 }, view: {} },
} as any

// a session record and learned.log rows name the identity's id; `learned` names the identity: the line shows the name
const TOY_ID = '0a1b2c3d4e5f'
const LEARNED = { identity: 'toy', today: 3, lines: [1, 2, 3, 4, 5, 6].map(n => ({ time: 't', identity: TOY_ID, target: 'x', text: `fact ${n}`, session: 's' })) }

const reset = () => {
  learnedOut = { identity: null, today: 0, lines: [] }
  sessionRecord = null
  promptHookOut = {}
  forgetOut = {}
}

test('an unbound session runs no python, ever', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { USERPROFILE: 'C:/Users/u' })
  const runs: Run[] = []
  sessionFile(on)
  engine(on, runs)
  try {
    for (const record of [null, '{"identity": null}']) {
      sessionRecord = record
      await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
      await clock.advance(600_000)
      await $.prompt.submit({ text: 'go' } as any)
      await $.turn.complete({ ...TURN, reason: 'answer' } as any)
      const ui = await $.ui.mount(BAND)
      expect(await ui.find({ type: 'Text', text: /learned/ })).toBeFalsy()
      await ui.unmount()
    }
    expect(runs.length).toBe(0)
  } finally {
    reset()
  }
})

test('a session without an identity shows a failure of the learning that lasts, and runs python only for one', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { CLAUDENTITY_HOME: 'C:/home' })
  let failed: string | null = '{"worked": 5}'
  on('fs.read', (_: any, e: any) => (String(e.path).replace(/\\/g, '/').endsWith('C:/home/learn/failed.json') && failed !== null
    ? { value: failed } : { deny: 'missing' }))
  const runs: Run[] = []
  engine(on, runs)
  const turn = async () => {
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await clock.settle()
  }
  learnedOut = { identity: null, today: 0, lines: [], problem: 'learning failed: no such model (claudentity learn status)' }
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    const ui = await $.ui.mount(BAND)
    expect(runs.length).toBe(0)  // the last extraction worked
    failed = '{"at": "t", "error": "OAuth token has expired", "untold": true}'
    await turn()
    expect(runs.length).toBe(0)  // Claude Code tells that itself
    failed = JSON.stringify({ at: new Date(Date.now() - 8 * 86400e3).toISOString().replace(/\.\d+/, ''), error: 'no such model' })
    await turn()
    expect(runs.length).toBe(0)  // nobody learned again for days: it says nothing any more
    failed = '{"at": "t", "error": "no such model"}'
    for (let i = 0; i < 2; i++) {  // it stays as long as it lasts
      await turn()
      expect(await ui.find({ type: 'Text', text: ' claudentity · learning failed: no such model (claudentity learn status)' })).toBeTruthy()
      expect(await ui.find({ type: 'Text', text: /learned 0/ })).toBeFalsy()
    }
    failed = '{"worked": 9}'
    await turn()
    expect(await ui.find({ type: 'Text', text: /learning failed/ })).toBeFalsy()
    failed = '{"at": "t", "error": "claude is updating itself"}'
    learnedOut = { identity: null, today: 0, lines: [] }  // claudentity keeps it quiet
    await turn()
    expect(await ui.find({ type: 'Text', text: /claudentity/ })).toBeFalsy()
    await ui.unmount()
  } finally {
    reset()
  }
})

test('a session without an identity shows a mistake in config.json, from its first prompt on and until it is fixed', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { CLAUDENTITY_HOME: 'C:/home' })
  let marked = false  // learn/config-problem, which the session start hook writes: it may not have run yet at session.start
  on('fs.read', () => ({ deny: 'missing' }))
  on('fs.stat', (_: any, e: any) => (marked && String(e.path).replace(/\\/g, '/').endsWith('C:/home/learn/config-problem')
    ? { value: { kind: 'file', size: 9, mtimeMs: 0, isLink: false } } : { deny: 'missing' }))
  const runs: Run[] = []
  engine(on, runs)
  learnedOut = { identity: null, today: 0, lines: [], problem: 'config.json: line 4 column 5', problem_detail: 'C:/home/config.json is not valid JSON' }
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    expect(runs.length).toBe(0)
    marked = true
    const ui = await $.ui.mount(BAND)
    await $.prompt.submit({ text: 'go' } as any)
    await clock.settle()
    expect(await ui.find({ type: 'Text', text: ' claudentity · config.json: line 4 column 5' })).toBeTruthy()
    await ui.press({ key: 'learned' })
    expect(await ui.find({ type: 'Text', text: 'C:/home/config.json is not valid JSON' })).toBeTruthy()
    marked = false
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await clock.settle()
    expect(await ui.find({ type: 'Text', text: /config\.json/ })).toBeFalsy()
    await ui.unmount()
  } finally {
    reset()
  }
})

test('a failure of the learning runs no python where nobody sees the line', async ($, on) => {
  mock.clock(on)
  mock.env(on, { CLAUDENTITY_HOME: 'C:/home' })
  on('fs.read', (_: any, e: any) => (String(e.path).endsWith('failed.json') ? { value: '{"error": "no such model"}' } : { deny: 'missing' }))
  const runs: Run[] = []
  engine(on, runs)
  await $.session.start({ cwd: '/', surface: null, isInteractive: false } as any)
  expect(runs.length).toBe(0)
})

test('a session bound to an identity shows what it learned today, opening to its last lines', async ($, on) => {
  mock.clock(on)
  mock.env(on, { USERPROFILE: 'C:/Users/u' })
  learnedOut = LEARNED
  sessionRecord = `{"identity": "${TOY_ID}"}`
  const runs: Run[] = []
  sessionFile(on)
  engine(on, runs)
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    expect(runs.some(r => r.argv.slice(2).join(' ') === 'learned --session sid-1 --json --limit 5')).toBe(true)
    const ui = await $.ui.mount(BAND)
    expect(await ui.find({ type: 'Text', text: /toy · learned 3 today/ })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: /fact 6/ })).toBeFalsy()
    await ui.press({ key: 'learned' })
    expect(await ui.find({ type: 'Text', text: '• fact 6' })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: '• fact 2' })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: '• fact 1' })).toBeFalsy()
    await ui.unmount()
  } finally {
    reset()
  }
})

test('a bound session searches its identity\'s wikis with its first prompt once, gets its identity\'s news beside a prompt, and a later prompt with no news runs no python', async ($, on) => {
  mock.clock(on)
  mock.env(on, { CLAUDENTITY_HOME: 'C:/home' })
  learnedOut = LEARNED
  let record = `{"identity": "${TOY_ID}"}`
  let seen: string | null = '120\n'
  on('fs.read', (_: any, e: any) => {
    const p = String(e.path)
    if (p.endsWith('sid-1.seen')) return seen === null ? { deny: 'missing' } : { value: seen }
    return p.endsWith('sid-1.json') ? { value: record } : { deny: 'missing' }
  })
  on('fs.stat', (_: any, e: any) => (String(e.path).endsWith('learned.log')
    ? { value: { kind: 'file', size: 120, mtimeMs: 0, isLink: false } } : { deny: 'missing' }))
  const runs: Run[] = []
  contexts = []
  engine(on, runs)
  const hooks = () => runs.filter(r => r.argv[2] === 'hook')
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    await $.prompt.submit({ text: 'go' } as any)  // the first prompt: one search of the identity's wikis
    expect(hooks().map(h => h.argv.slice(2))).toEqual([['hook', 'first-prompt']])
    expect(JSON.parse(String(hooks()[0]!.init?.stdin))).toEqual({ session_id: 'sid-1', prompt: 'go' })
    expect(contexts.at(-1) ?? []).toEqual([])
    await $.prompt.submit({ text: 'again' } as any)  // seen is the log's size: nothing new, no python
    expect(hooks().length).toBe(1)
    seen = '80\n'
    promptHookOut = { hookSpecificOutput: { hookEventName: 'UserPromptSubmit', additionalContext: 'claudentity: your identity toy learned this in another session:\n- use pnpm' } }
    await $.prompt.submit({ text: 'go on' } as any)
    expect(hooks().length).toBe(2)
    expect(hooks()[1]!.argv.slice(2)).toEqual(['hook', 'prompt'])
    expect(JSON.parse(String(hooks()[1]!.init?.stdin))).toEqual({ session_id: 'sid-1' })
    expect(contexts.at(-1)).toEqual(['claudentity: your identity toy learned this in another session:\n- use pnpm'])
    record = '{"identity": null}'  // unbound: never asked
    await $.prompt.submit({ text: 'and more' } as any)
    expect(hooks().length).toBe(2)
  } finally {
    reset()
  }
})

test('a session that binds itself in its first turn searches its identity\'s wikis with the first prompt after', async ($, on) => {
  mock.clock(on)
  mock.env(on, { CLAUDENTITY_HOME: 'C:/home' })
  let record = '{"identity": null}'
  on('fs.read', (_: any, e: any) => (String(e.path).endsWith('sid-1.json') ? { value: record } : { deny: 'missing' }))
  on('fs.stat', () => ({ deny: 'missing' }))
  const runs: Run[] = []
  contexts = []
  engine(on, runs)
  const asked = () => runs.filter(r => r.argv[2] === 'hook' && r.argv[3] === 'first-prompt')
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    await $.prompt.submit({ text: 'fix the login bug' } as any)  // unbound: the turn runs `claudentity be backend`
    expect(asked().length).toBe(0)
    record = '{"identity": "5f4e3d2c1b0a"}'
    await $.prompt.submit({ text: 'and the session timeout' } as any)
    expect(asked().length).toBe(1)
    expect(JSON.parse(String(asked()[0]!.init?.stdin))).toEqual({ session_id: 'sid-1', prompt: 'and the session timeout' })
    await $.prompt.submit({ text: 'thanks' } as any)
    expect(asked().length).toBe(1)  // once
  } finally {
    reset()
  }
})

test('a bound session runs claudentity learned at session.start and after a turn, never on a timer', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { USERPROFILE: 'C:/Users/u' })
  learnedOut = LEARNED
  sessionRecord = `{"identity": "${TOY_ID}"}`
  const runs: Run[] = []
  sessionFile(on)
  engine(on, runs)
  const calls = () => runs.filter(r => r.argv[2] === 'learned').length
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    expect(calls()).toBe(1)
    await clock.advance(65_000)
    expect(calls()).toBe(1)
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await clock.settle()
    expect(calls()).toBe(2)
  } finally {
    reset()
  }
})

test('two overlapping learned refreshes leave the newer answer', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { USERPROFILE: 'C:/Users/u' })
  learnedOut = { ...LEARNED, today: 1 }
  sessionRecord = `{"identity": "${TOY_ID}"}`
  sessionFile(on)
  engine(on, [])
  let release = () => {}
  learnedGate = new Promise<void>(resolve => { release = resolve })
  try {
    const started = $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    await clock.settle()
    learnedOut = { ...LEARNED, today: 2 }
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await clock.settle()
    release()
    await started
    await clock.settle()
    const ui = await $.ui.mount(BAND)
    expect(await ui.find({ type: 'Text', text: /toy · learned 2 today/ })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: /learned 1 today/ })).toBeFalsy()
    await ui.unmount()
  } finally {
    learnedGate = null
    reset()
  }
})

test('a learned fact with a newline stays one row', async ($, on) => {
  mock.clock(on)
  mock.env(on, { USERPROFILE: 'C:/Users/u' })
  learnedOut = { identity: 'toy', today: 1, lines: [{ text: 'first\nsecond  part' }] }
  sessionRecord = `{"identity": "${TOY_ID}"}`
  sessionFile(on)
  engine(on, [])
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    const ui = await $.ui.mount(BAND)
    await ui.press({ key: 'learned' })
    expect(await ui.find({ type: 'Text', text: '• first second part' })).toBeTruthy()
    await ui.unmount()
  } finally {
    reset()
  }
})

test('the line shows what this session\'s learning cost, a notice once, and a fact\'s X runs claudentity forget', async ($, on) => {
  mock.clock(on)
  mock.env(on, { USERPROFILE: 'C:/Users/u' })
  learnedOut = { identity: 'toy', today: 2, cost: 1.97, session_cost: 0.0412, notice: 'new identity toy: the toy shop', lines: [
    { text: 'fact a', forget: 'fact a' }, { text: 'page t: line b (+1 lines)', forget: 'line b' }, { text: 'removed: fact c', action: 'remove' }] }
  sessionRecord = `{"identity": "${TOY_ID}"}`
  const runs: Run[] = []
  sessionFile(on)
  engine(on, runs)
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    const ui = await $.ui.mount(BAND)
    expect(await ui.find({ type: 'Text', text: /new identity toy: the toy shop/ })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: /learned 2 today/ })).toBeFalsy()
    // the next refresh finds no notice: the normal line, with the cost
    learnedOut = { ...learnedOut, notice: undefined }
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    expect(await ui.find({ type: 'Text', text: /toy · learned 2 today · \$0\.04 this session$/ })).toBeTruthy()
    await ui.press({ key: 'learned' })
    expect(await ui.find({ type: 'Text', text: '• removed: fact c' })).toBeTruthy()
    expect(await ui.find({ key: 'forget-2' })).toBeFalsy()
    await ui.press({ key: 'forget-1' })
    expect(runs.some(r => r.argv.slice(2).join(' ') === 'forget line b --identity toy')).toBe(true)
    await ui.unmount()
  } finally {
    reset()
  }
})

test('the X of a team\'s fact asks first, and says after what stays of it; another fact is forgotten at once', async ($, on) => {
  mock.clock(on)
  mock.env(on, { USERPROFILE: 'C:/Users/u' })
  learnedOut = { identity: 'toy', today: 2, lines: [
    { text: 'my fact', forget: 'my fact', identity: TOY_ID }, { text: 'team fact', forget: 'team fact', identity: TOY_ID, wiki: 'team' }] }
  sessionRecord = `{"identity": "${TOY_ID}"}`
  const runs: Run[] = []
  sessionFile(on)
  engine(on, runs)
  const NOTE = 'the text stays in the git history and in the team\'s list of forgotten facts'
  forgetOut = { identity: 'toy', removed: 'my fact' }
  const statuses: (string | undefined)[] = []
  on('ui.status', (_: any, e: any) => {
    statuses.push(e.text)
    return { value: undefined }
  })
  const questions: string[] = []
  let choice = 'Keep it'
  on('tool.call', (_: any, e: any) => {
    if (e.tool !== 'AskUserQuestion') return { result: { stdout: '' } }
    const q = String(e.questions?.[0]?.question ?? '')
    questions.push(q)
    return { result: { answers: { [q]: choice } } }
  })
  const forgets = () => runs.filter(r => r.argv[2] === 'forget').map(r => r.argv.slice(3).join(' '))
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    const ui = await $.ui.mount(BAND)
    await ui.press({ key: 'learned' })
    await ui.press({ key: 'forget-0' })  // the user's own: no question
    expect(questions).toEqual([])
    expect(forgets()).toEqual(['my fact --identity toy'])
    await ui.press({ key: 'forget-1' })  // the team's: asked, and kept
    expect(questions.length).toBe(1)
    expect(questions[0]).toMatch(/team/)
    expect(forgets()).toEqual(['my fact --identity toy'])
    choice = 'Forget it for the team'
    forgetOut = { identity: 'toy', team: true, removed: 'team fact', note: NOTE }
    await ui.press({ key: 'forget-1' })
    expect(forgets()).toEqual(['my fact --identity toy', 'team fact --identity toy'])
    expect(statuses.some(t => String(t).includes(NOTE))).toBe(true)
    await ui.unmount()
  } finally {
    reset()
  }
})

test('the line says what went up to the team today, only when something did', async ($, on) => {
  mock.clock(on)
  mock.env(on, { USERPROFILE: 'C:/Users/u' })
  sessionRecord = `{"identity": "${TOY_ID}"}`
  sessionFile(on)
  engine(on, [])
  try {
    for (const [shared, line] of [[2, ' shop · learned 3 today · 2 shared'], [0, ' shop · learned 3 today'], [undefined, ' shop · learned 3 today']] as const) {
      learnedOut = { ...LEARNED, identity: 'shop', shared }
      await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
      const ui = await $.ui.mount(BAND)
      expect(await ui.find({ type: 'Text', text: line })).toBeTruthy()
      if (!shared) expect(await ui.find({ type: 'Text', text: /shared/ })).toBeFalsy()
      await ui.unmount()
    }
  } finally {
    reset()
  }
})

for (const interactive of [true, false]) {
  test(`a session ${interactive ? 'with a person gets the offer to join its project\'s team with its first prompt, once' : 'without a person (claude -p, the SDK) is offered nothing and runs no python'}`, async ($, on) => {
    mock.clock(on)
    mock.env(on, { CLAUDENTITY_HOME: 'C:/home' })
    offerHookOut = { hookSpecificOutput: { hookEventName: 'UserPromptSubmit', additionalContext: 'claudentity: join shop?' } }
    let offer = true  // sessions/sid-1.offer, which the session start hook wrote
    // endsWith, here and below: off Windows C:/home is no absolute path, and the runner puts its folder before it
    on('fs.read', () => ({ deny: 'missing' }))  // unbound
    on('fs.stat', (_: any, e: any) => (offer && String(e.path).replace(/\\/g, '/').endsWith('C:/home/sessions/sid-1.offer')
      ? { value: { kind: 'file', size: 9, mtimeMs: 0, isLink: false } } : { deny: 'missing' }))
    const runs: Run[] = []
    contexts = []
    engine(on, runs)
    try {
      await $.session.start({ cwd: '/', surface: interactive ? 'terminal' : null, isInteractive: interactive } as any)
      // a slash command or a machine's prompt (a task notification, a loop's wakeup) may never reach the model: no offer yet
      await $.prompt.submit({ text: '/claudentity:memory', command: { name: 'claudentity:memory', args: '' } } as any)
      await $.prompt.submit({ text: '<task-notification>', isMeta: true } as any)
      expect(runs.filter(r => r.argv[2] === 'hook')).toEqual([])
      await $.prompt.submit({ text: 'go' } as any)
      if (interactive) {
        expect(runs.filter(r => r.argv[2] === 'hook').map(r => r.argv.slice(2))).toEqual([['hook', 'person']])
        expect(JSON.parse(String(runs.at(-1)!.init?.stdin))).toEqual({ session_id: 'sid-1' })
        expect(contexts.at(-1)).toEqual(['claudentity: join shop?'])
        offer = false  // claudentity took it
      } else {
        expect(runs.length).toBe(0)
        expect(contexts.at(-1) ?? []).toEqual([])
      }
      const before = runs.length
      await $.prompt.submit({ text: 'again' } as any)
      expect(runs.length).toBe(before)
      expect(contexts.at(-1) ?? []).toEqual([])
    } finally {
      offerHookOut = {}
      reset()
    }
  })
}

test('a team sync that keeps failing stands in the line until one works, and opens to the whole text', async ($, on) => {
  const clock = mock.clock(on)
  mock.env(on, { CLAUDENTITY_HOME: 'C:/home' })
  const problem = 'team sync failing: Could not resolve host: example.com'
  const failing = { ...LEARNED, identity: 'shop', problem, problem_detail: 'the last sync failed: git fetch failed: ...: Could not resolve host: example.com' }
  learnedOut = { ...LEARNED, identity: 'shop' }
  let status = '{"synced": "t", "error": null}'
  on('fs.read', (_: any, e: any) => {
    const p = String(e.path).replace(/\\/g, '/')
    if (p.endsWith(`C:/home/team/${TOY_ID}/status.json`)) return { value: status }
    return p.endsWith('sid-1.json') ? { value: `{"identity": "${TOY_ID}"}` } : { deny: 'missing' }
  })
  on('fs.stat', () => ({ deny: 'missing' }))
  const runs: Run[] = []
  engine(on, runs)
  const hooks = () => runs.filter(r => r.argv[2] === 'hook' && r.argv[3] === 'person').length
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true } as any)
    const ui = await $.ui.mount(BAND)
    status = '{"synced": "t", "error": "git fetch failed: ..."}'  // the sync the session's start began failed
    learnedOut = failing
    await $.prompt.submit({ text: 'go' } as any)
    await clock.settle()
    expect(await ui.find({ type: 'Text', text: ` shop · ${problem} · learned 3 today` })).toBeTruthy()
    for (let i = 0; i < 3; i++) {
      await $.turn.complete({ ...TURN, reason: 'answer' } as any)
      await clock.settle()
      expect(await ui.find({ type: 'Text', text: ` shop · ${problem} · learned 3 today` })).toBeTruthy()
    }
    learnedOut = { ...failing, notice: 'a notice' }  // which has the line for one turn, but not alone
    await $.turn.complete({ ...TURN, reason: 'answer' } as any)
    await clock.settle()
    expect(await ui.find({ type: 'Text', text: ` shop · ${problem} · a notice` })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: /the last sync failed/ })).toBeFalsy()
    await ui.press({ key: 'learned' })
    expect(await ui.find({ type: 'Text', text: failing.problem_detail })).toBeTruthy()
    learnedOut = { ...LEARNED, identity: 'shop' }  // a sync worked meanwhile: gone with the next prompt
    await $.prompt.submit({ text: 'go on' } as any)
    await clock.settle()
    expect(await ui.find({ type: 'Text', text: ' shop · learned 3 today' })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: /sync fail/ })).toBeFalsy()
    const before = runs.length
    await $.prompt.submit({ text: 'and on' } as any)  // nothing to tell: a prompt starts no Python again
    await clock.settle()
    expect(runs.length).toBe(before)
    expect(hooks()).toBe(0)  // nothing goes to the model
    await ui.unmount()
  } finally {
    reset()
  }
})

test('a repository found public is told with a person\'s first prompt', async ($, on) => {
  mock.clock(on)
  mock.env(on, { CLAUDENTITY_HOME: 'C:/home' })
  learnedOut = { ...LEARNED, identity: 'shop' }
  on('fs.read', (_: any, e: any) => {
    const p = String(e.path).replace(/\\/g, '/')
    if (p.endsWith(`C:/home/team/${TOY_ID}/status.json`)) return { value: '{"synced": "t", "error": null, "public": "t", "public_told": false}' }
    return p.endsWith('sid-1.json') ? { value: `{"identity": "${TOY_ID}"}` } : { deny: 'missing' }
  })
  on('fs.stat', () => ({ deny: 'missing' }))
  const runs: Run[] = []
  engine(on, runs)
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true } as any)
    await $.prompt.submit({ text: 'go' } as any)
    expect(runs.filter(r => r.argv[2] === 'hook' && r.argv[3] === 'person').length).toBe(1)
  } finally {
    reset()
  }
})

test('a bound session with no identity in the answer, or a failing learned call, shows no line', async ($, on) => {
  mock.clock(on)
  mock.env(on, { USERPROFILE: 'C:/Users/u' })
  sessionFile(on)
  engine(on, [])
  sessionRecord = `{"identity": "${TOY_ID}"}`
  try {
    for (const out of [{ identity: null, today: 0, lines: [] }, 'fail']) {
      learnedOut = out
      await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
      const ui = await $.ui.mount(BAND)
      expect(await ui.find({ type: 'Text', text: /learned/ })).toBeFalsy()
      await ui.unmount()
    }
  } finally {
    reset()
  }
})

const plainText = (s: string | null) => String(s ?? '').replace(/\x1b\[[0-9;]*m/g, '')

test('the status line icons: emoji, Nerd Font glyphs or plain characters', () => {
  const b = { who: 'toy', ctx: 40, today: 2, cost: 1.5 }
  expect(statusBits(b, 'emoji').map(x => x.text)).toEqual(['👤 toy', '💬 40%', '✨ 2', '💲1.50'])
  expect(statusBits(b, 'nerd').map(x => x.text)).toEqual(['\uf007 toy', '\uf075 40%', '\uf005 2', '\uf155 1.50'])
  expect(statusBits(b, 'plain').map(x => x.text)).toEqual(['@ toy', 'ctx 40%', '+ 2', '$1.50'])
  expect(Object.keys(ICONS)).toEqual(['emoji', 'nerd', 'plain'])
})

test('the status line row: emoji and numbers, the least needed dropped first, under the command\'s own rows', () => {
  const bits = statusBits({ who: 'toy', ctx: 38, memory: { chars: 716, cap: 2200 }, today: 7, cost: 0.43 })
  expect(bits.map(b => b.text)).toEqual(['👤 toy', '💬 38%', '🧠 33%', '✨ 7', '💲0.43'])
  expect(plainText(statusRow(bits))).toBe('👤 toy  💬 38%  🧠 33%  ✨ 7  💲0.43')
  expect(statusRow(bits)).toMatch(/\x1b\[38;2;\d+;\d+;\d+m👤 toy\x1b\[39m/)
  // an emoji takes two cells: 20 cells keep who and the context
  expect(plainText(statusRow(bits, 20))).toBe('👤 toy  💬 38%')
  expect(statusBits({ who: 'toy', today: 0 }).map(b => b.text)).toEqual(['👤 toy'])  // nothing learned: no ✨
  expect(statusBits({ who: 'x', ctx: 90 })[1]!.color).not.toBe(statusBits({ who: 'x', ctx: 10 })[1]!.color)  // nearly full: another color
  expect(withRow('their line', 'ROW', 3)).toBe('their line\nROW')
  expect(withRow('a\nb\nc\n', 'ROW', 3)).toBe('a\nb\nc  ROW')  // no row to spare: after the last
  expect(withRow(null, 'ROW', 1)).toBe('ROW')
})

const STATUS_LINE = {
  plugin: 'claudentity', component: 'StatusLine', requestId: 'status', surface: 'terminal',
  props: { text: 'their line', isManaged: false, isWorking: false, maxRows: 3, columns: 80 },
} as any

for (const on_ of [true, false]) {
  test(`a session bound to an identity ${on_ ? 'gets' : 'with statusline false gets no'} claudentity row on its status line`, async ($, on) => {
    mock.clock(on)
    mock.env(on, { USERPROFILE: 'C:/Users/u' })
    learnedOut = { ...LEARNED, memory: { chars: 1100, cap: 2200 }, statusline: on_ }
    sessionRecord = `{"identity": "${TOY_ID}"}`
    sessionFile(on)
    engine(on, [])
    let drawn: string | null = null
    on('ui.render', { component: 'StatusLine' }, (_: any, e: any, next: any) => {
      drawn = e.props.text
      return next(e)
    })
    try {
      await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
      const ui = await $.ui.mount(STATUS_LINE)
      expect(plainText(drawn)).toBe(on_ ? 'their line\n👤 toy  💬 34%  🧠 50%  ✨ 3' : 'their line')
      await ui.unmount()
      if (on_) {
        // no row to spare: after the command's row, in what that row leaves of the width
        const long = 'x'.repeat(60)
        const one = await $.ui.mount({ ...STATUS_LINE, props: { ...STATUS_LINE.props, text: long, maxRows: 1 } })
        expect(plainText(drawn)).toBe(`${long}  👤 toy  💬 34%`)
        await one.unmount()
      }
    } finally {
      reset()
    }
  })
}

// [what python3 says its path is, the program claudentity.py runs with, whether it runs in the plugin's own folder]
for (const [says, want, inBin] of [
    [{ python3: '/opt/a python/bin/python3\n' }, '/opt/a python/bin/python3', false],
    // no full path to start: by its name still, but never from the folder the session works in
    [{ python3: 'tools/python' }, 'python3', true], [{}, 'python3', true]] as [Record<string, string>, string, boolean][])
  test(`claudentity.py runs with ${want} when python3 says it is ${says.python3?.trim() ?? 'nothing'}, asked in the plugin's own folder`, async ($, on) => {
    mock.clock(on)
    mock.env(on, { USERPROFILE: 'C:/Users/u' })
    reset()
    const runs: Run[] = []
    engine(on, runs)
    sessionFile(on)
    pythons = says
    sessionRecord = JSON.stringify({ identity: TOY_ID })
    learnedOut = LEARNED
    try {
      await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
      const asked = runs.filter(r => r.argv[1] === '-I'), own = runs.filter(r => String(r.argv[1]).endsWith('claudentity.py'))
      expect(runs.length).toBe(asked.length + own.length)
      expect(asked.every(r => /\/bin$/.test(String(r.init?.cwd)))).toBe(true)
      expect(own.length > 0).toBe(true)
      expect(own.map(r => [r.argv[0], /\/bin$/.test(String(r.init?.cwd))])).toEqual(own.map(() => [want, inBin]))
    } finally {
      pythons = {}
      reset()
    }
  })

test('a bound session runs claudentity.py with python where python3 does not run', async ($, on) => {
  mock.clock(on)
  mock.env(on, { USERPROFILE: 'C:/Users/u' })
  noPython3 = true
  sessionRecord = JSON.stringify({ identity: TOY_ID })
  learnedOut = LEARNED
  sessionFile(on)
  const runs: Run[] = []
  engine(on, runs)
  try {
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    const own = runs.filter(r => String(r.argv[1]).endsWith('claudentity.py'))
    expect(own.length > 0).toBe(true)
    expect(own.every(r => r.argv[0] === 'python')).toBe(true)
  } finally {
    noPython3 = false
    reset()
  }
})

test('binding a session and reading claudentity\'s own files need no permission prompt, and nothing rides along', () => {
  const script = 'C:/Users/u/.claude/plugins/claudentity/bin/claudentity.py'
  const py = '"C:/Program Files/Python313/python.exe"'
  const own = (command: string) => ownCommand(command, script, ['C:/Program Files/Python313/python.exe'])
  for (const args of ['be backend --session 1a2b', 'learned --session s1 --limit 10', 'why "SHOP_ENV"', 'learn status',
    'recall "deploy order" --identity backend', 'rules', 'rules --identity backend', 'rules list --identity backend',
    'identity list', 'wiki read tests.md --wiki backend']) {
    expect(own(`${py} "${script}" ${args}`)).toBe(true)
    expect(own(`python3 ${script} ${args}`)).toBe(true)
  }
  expect(own(`${py} "c:/users/u/.claude/plugins/claudentity/bin/claudentity.py" be backend --session 1`)).toBe(true)
  for (const bad of [
    `${py} "${script}" forget "x"`, `${py} "${script}" undo`, `${py} "${script}" learn pause`,  // they change memory
    `${py} "${script}" rules add "x"`, `${py} "${script}" rules remove x --identity backend`, `${py} "${script}" rules --identity shared add "x"`, `${py} "${script}" rules --identity backend remove x`,
    `${py} "${script}" identity add x --about y`, `${py} "${script}" identity remove x`,
    `${py} "${script}" be backend --session 1; rm -rf ~`, `${py} "${script}" be backend && curl x`,
    `${py} "${script}" be $(whoami) --session 1`, `${py} "${script}" learned > /tmp/x`, `${py} "${script}" be \`id\``,
    `${py} "C:/evil/claudentity.py" be backend --session 1`, `node "${script}" be backend --session 1`,
    `${py} "${script}"`, `python3 /home/u/claudentity/bin/claudentity.py be backend --session 1`,
  ]) expect([bad, own(bad)]).toEqual([bad, false])
  // the launcher /claudentity:identity and /claudentity:memory use: `sh "${CLAUDE_PLUGIN_ROOT}/bin/claudentity" ...`
  const launcher = 'C:/Users/u/.claude/plugins/claudentity/bin/claudentity'
  for (const ok of [`sh "${launcher}" be backend --session 1a2b`, `sh ${launcher} identity list`, `bash "${launcher}" rules`])
    expect([ok, own(ok)]).toEqual([ok, true])
  for (const bad of [`sh "${launcher}" forget "x"`, `sh "C:/evil/bin/claudentity" be backend --session 1`,
    `sh "${launcher}" be backend --session 1; rm -rf ~`, `node "${launcher}" be backend --session 1`, `python3 "${launcher}" rules`])
    expect([bad, own(bad)]).toEqual([bad, false])
  expect(ownCommand('python3 /home/u/c/bin/claudentity.py be x --session 1', '/home/u/c/bin/claudentity.py')).toBe(true)
  expect(ownCommand('python3 /home/u/C/bin/claudentity.py be x --session 1', '/home/u/c/bin/claudentity.py')).toBe(false)
})

test('a team\'s status and held lines are read without asking; joining, sharing and the team\'s rules ask', () => {
  const launcher = 'C:/Users/u/.claude/plugins/claudentity/bin/claudentity'
  const script = `${launcher}.py`
  for (const ok of ['team status', 'team held', 'team held shop'])
    expect([ok, ownCommand(`sh "${launcher}" ${ok}`, script)]).toEqual([ok, true])
  for (const bad of ['team join --cwd "C:/code"', 'team join --cwd C:/code --into shop', 'team decline --cwd C:/code',
    'team create shop --cwd C:/code --plan', 'team create shop --private --tags 1a2b3c4d', 'share "Run make lint"',
    'share --tags 1a2b3c4d', 'team leave shop', 'restore "make lint"', 'rules add "Ask first" --team',
    'rules remove "Ask first" --team', 'team sync', 'team status; rm -rf ~', 'team held && curl x'])
    expect([bad, ownCommand(`sh "${launcher}" ${bad}`, script)]).toEqual([bad, false])
})

const PS_SCRIPT = 'C:/Users/u/.claude/plugins/claudentity/bin/claudentity.py'
const PS_PY = '"C:/Program Files/Python313/python.exe"'
const PS_HERE = ['C:/Program Files/Python313/python.exe', 'C:/Python/3.12/python3.exe']  // what `python` and `python3` say they are

test('PowerShell: the same commands need no permission prompt, in their exact simple forms', () => {
  const launcher = PS_SCRIPT.replace(/\.py$/, '')
  const back = PS_SCRIPT.replace(/\//g, '\\')
  for (const args of ['be backend --session 1a2b-3c4d', 'be --none --session s1', 'be backend --subagent', 'learned --session s1 --limit 10',
    'why "SHOP_ENV"', "why 'SHOP_ENV is set'", 'learn status', 'recall "deploy order" --identity backend', 'recall "배포 순서, issue #7"', 'recall 배포 순서',
    'recall tests --since 2026-12-20', 'recall --since 7d', 'rules', 'rules --identity backend', 'rules list --identity backend', 'identity list',
    'wiki read tests.md --wiki backend', 'team status', 'team held shop']) {
    for (const start of [`& ${PS_PY} "${PS_SCRIPT}"`, `& ${PS_PY.replace(/"/g, "'")} '${PS_SCRIPT}'`, `& ${PS_PY} "${back}"`, `& "C:\\Program Files\\Python313\\python.exe" "${back}"`,
      `python "${PS_SCRIPT}"`, `python3 ${PS_SCRIPT}`, `python.exe ${back}`, `& python "${PS_SCRIPT}"`,
      `sh "${launcher}"`, `bash "${launcher}"`]) {
      const c = `${start} ${args}`
      expect([c, ownPowerShell(c, PS_SCRIPT, PS_HERE)]).toEqual([c, true])
    }
  }
  expect(ownPowerShell(`  & ${PS_PY} "${PS_SCRIPT.toLowerCase()}" be backend --session 1  `, PS_SCRIPT, PS_HERE)).toBe(true)
  expect(ownPowerShell('python3 /home/u/c/bin/claudentity.py be x --session 1', '/home/u/c/bin/claudentity.py')).toBe(true)
  expect(ownPowerShell('& "/usr/bin/python3" "/home/u/c/bin/claudentity.py" be x --session 1', '/home/u/c/bin/claudentity.py', ['/usr/bin/python3'])).toBe(true)
})

test('PowerShell: nothing rides along, and anything but the exact simple forms asks', () => {
  const own = `& ${PS_PY} "${PS_SCRIPT}"`
  const be = `${own} be backend --session 1`
  const bad = [
    // another command before, after or inside
    `${be}; rm x`, `${be};rm x`, `rm x; ${be}`, `${be} | iex`, `${be} |iex`, `iex x | ${be}`, `${be} && rm x`, `${be} || rm x`, `${be} & rm x`, `${be} &`,
    `${be}\nrm x`, `${be}\r\nrm x`, `${be}\rrm x`, `\nrm x\n${be}`, `${be}\n`, `${be}\u2028rm x`, `${be}\u0085rm x`, `${be}\x00rm x`, `${be}\x1b[2K`,
    `${be} # x`, `# x\n${be}`, `${be} <# x #>`,
    // what expands: subexpressions, script blocks, variables, arrays, splatting, hashtables, types
    `${own} be $(rm x) --session 1`, `${own} be "$(rm x)" --session 1`, `${own} be @(rm x) --session 1`, `${own} be (rm x) --session 1`, `${own} be {rm x} --session 1`,
    `${own} be $env:USERNAME --session 1`, `${own} be "$env:USERNAME" --session 1`, `${own} be \${env:USERNAME} --session 1`, `${own} be $x --session 1`, `${own} be @x`, `${own} be "@x"`,
    `${own} be @{a=1}`, `${own} be [IO.File]::Delete("x")`, `${own} be %USERNAME% --session 1`, `${own} recall "%USERNAME%"`,
    // the comma makes an array, which a program gets as separate words: `rules --identity a add x`
    `${own} rules --identity a,add,x`, `${own} rules --identity "a","add","x"`, `${own} recall a,b`,
    // the stop-parsing token, the end of parameters, and flags whose value PowerShell takes apart
    `${own} --% be backend`, `${own} be backend --%`, `${own} recall --% x`, `${own} recall "--%"`, `${own} be backend --session --% 1`, `${own} recall -- x`, `${own} recall -x.y`, `${own} recall -x:y`,
    // escapes and quotes that do not end where they seem to
    `${own} be back\`end --session 1`, `${be} \`\nrm x`, `${own} why "a\`"; rm x; \`""`, `${own} why "a""b"`, `${own} why 'a''b'`, `${own} why "a"b`, `${own} why a"b"`, `${own} why "a" "b`, `${own} why 'a`,
    `${own} why "a'`, `${own} why 'a" add "b'`, `${own} why "a' add 'b"`, `${own} why ""`, `${own} why ''`, `${own} why "a\\" "b"`, `${own} rules --identity "a b\\" --identity x`, `${own} rules --identity a\\`,
    // the quotes, dashes and spaces PowerShell takes for the plain ones
    `${own} why \u201ca\u201d`, `${own} why "a\u201d; rm x; \u201cb"`, `${own} why 'a\u2019; rm x; \u2018b'`, `${own} why "a\u201eb"`, `${own} why "a\u201bb"`, `${own} be backend \u2013\u2013session 1`, `${own} be backend \u2014session 1`, `${own} be backend \u2015session 1`,
    `${own}\u00a0be backend`, `${own} be\u3000backend`, `${own}\tbe backend`, `\ufeff${be}`,
    // here-strings and redirection
    `${own} why @"\na\n"@`, `${own} why @'\na\n'@`, `${be} > x`, `${be} >> x`, `${be} 2>&1`, `${be} *> x`, `${be} 2>x`, `${be} < x`, `${own} learned >x`,
    // names a program or a shell expands to files: `rules --identity *` in a folder with files a, add, x
    `${own} rules --identity *`, `${own} rules --identity "*"`, `${own} rules --identity ?`, `${own} rules --identity [a-z]`, `${own} recall ~`, `${own} recall "a*"`, `${own} be a^b`, `${own} be a!b`,
    // the call operator with anything but a name or a quoted path, or twice; dot-sourcing; a quoted path without it
    `& & ${PS_PY} "${PS_SCRIPT}" rules`, `&${PS_PY} "${PS_SCRIPT}" rules`, `. ${PS_PY} "${PS_SCRIPT}" rules`, `& (gcm python) "${PS_SCRIPT}" rules`, `& $py "${PS_SCRIPT}" rules`, `& {rm x} "${PS_SCRIPT}" rules`,
    `${PS_PY} "${PS_SCRIPT}" rules`, `& "$env:PY/python.exe" "${PS_SCRIPT}" rules`, `& ("C:/x/python.exe") "${PS_SCRIPT}" rules`,
    // another program, or python from a relative folder, a share, a device or a provider's path
    `& "C:/evil/evil.exe" "${PS_SCRIPT}" rules`, `node "${PS_SCRIPT}" rules`, `pwsh "${PS_SCRIPT}" rules`, `iex "${PS_SCRIPT}" rules`, `& "C:/x/python.ps1" "${PS_SCRIPT}" rules`, `python.bat "${PS_SCRIPT}" rules`,
    `./python "${PS_SCRIPT}" rules`, `.\\python.exe "${PS_SCRIPT}" rules`, `& "x/python.exe" "${PS_SCRIPT}" rules`, `& "../python.exe" "${PS_SCRIPT}" rules`, `& "C:python.exe" "${PS_SCRIPT}" rules`,
    `& "\\\\evil\\share\\python.exe" "${PS_SCRIPT}" rules`, `& "//evil/share/python.exe" "${PS_SCRIPT}" rules`, `& "/\\evil/share/python.exe" "${PS_SCRIPT}" rules`, `& "FileSystem::\\\\evil\\share\\python.exe" "${PS_SCRIPT}" rules`,
    `& "/FileSystem::\\\\evil\\share\\python.exe" "${PS_SCRIPT}" rules`, `& "C:/FileSystem::/evil/python.exe" "${PS_SCRIPT}" rules`, `& "C:/x/python.exe:python.exe" "${PS_SCRIPT}" rules`, `/a::/b/python "${PS_SCRIPT}" rules`,
    `& "Env:/python" "${PS_SCRIPT}" rules`, `& "C:/x/python.exe " "${PS_SCRIPT}" rules`, `& "python.exe\\" "${PS_SCRIPT}" rules`,
    // another script, options before it, or none
    `& ${PS_PY} "C:/evil/claudentity.py" be backend --session 1`, `& ${PS_PY} -c "x" "${PS_SCRIPT}" rules`, `& ${PS_PY} -i "${PS_SCRIPT}" rules`, `& ${PS_PY} "${PS_SCRIPT}"`, `${own} `, `& ${PS_PY}`, '&', '',
    `& ${PS_PY} "${PS_SCRIPT}x" rules`, `& ${PS_PY} "${PS_SCRIPT}" "rules"`, `python "${PS_SCRIPT.replace(/\.py$/, '')}" rules`, `sh "${PS_SCRIPT}" rules`,
    `$env:CLAUDENTITY_HOME="x"; ${be}`, `$env:PYTHONSTARTUP='x.py'; ${be}`, `PYTHONPATH=x ${be}`, `Start-Process ${PS_PY} "${PS_SCRIPT}" rules`, `powershell -c "${be}"`, `cmd /c ${be}`,
    // the commands that change something ask here too
    ...['forget "x"', 'undo', 'learn pause', 'learn exclude', 'rules add "x"', 'rules remove x --identity backend', 'rules --identity shared add "x"', 'rules --identity backend remove x', 'identity add x --about y',
      'identity remove x', 'team join', 'team sync', 'team leave shop', 'share "x"', 'restore "x"', 'wiki write x', 'hook stop', 'setup embeddings', 'BE backend', 'beX'].map(a => `${own} ${a}`),
  ]
  for (const c of bad) expect([c, ownPowerShell(c, PS_SCRIPT, PS_HERE)]).toEqual([c, false])
  // whatever Bash asks about, PowerShell asks about: no character that Bash refuses comes in through a quoted word
  for (const ch of ';&|`$<>(){}\n\r') for (const c of [`${own} why "a${ch}b"`, `${own} why 'a${ch}b'`, `${own} why a${ch}b`])
    expect([c, ownPowerShell(c, PS_SCRIPT, PS_HERE)]).toEqual([c, false])
})

// both shells: [the program and the file as typed, whether that is what claudentity gives]
const both = (command: string, script: string, here: string[]) => [ownCommand(command, script, here), ownPowerShell(`& ${command}`, script, here)]

test('a program goes by its bare name or by the very path of the Python that runs claudentity; no other path does', () => {
  const launcher = PS_SCRIPT.replace(/\.py$/, '')
  for (const program of ['python', 'python3', 'python3.12', 'python.exe', '"python3"', PS_PY, '"C:/Python/3.12/python3.exe"', 'C:/Python/3.12/python3.exe', '"c:/program files/python313/PYTHON.exe"'])
    expect([program, ...both(`${program} "${PS_SCRIPT}" rules`, PS_SCRIPT, PS_HERE)]).toEqual([program, true, true])
  for (const program of ['./python', 'python/', 'tools/python', '"tools/python3"', '../python', '.venv/bin/python', '"C:/code/shop/tools/python"', '"C:/code/shop/python.exe"', 'C:/code/python', '/c/code/python',
    '"C:/Program Files/Python313/python"', '"C:/Program Files/Python313/../python.exe"', '"C:/Program Files/Python313/./python.exe"', '"C:/Program Files//Python313/python.exe"', '"C:/Program Files/Python313/python.exe "',
    '//host/share/python.exe', '"//host/share/python"', 'C:python.exe', 'py', 'python.bat', 'python.cmd', 'python4', 'python3.12.exe.bat', '"C:/Program Files/Python313/pythonw.exe"', '""'])
    expect([program, ...both(`${program} "${PS_SCRIPT}" rules`, PS_SCRIPT, PS_HERE)]).toEqual([program, false, false])
  for (const program of ['sh', 'bash', 'sh.exe', '"sh"']) expect([program, ...both(`${program} "${launcher}" rules`, PS_SCRIPT, PS_HERE)]).toEqual([program, true, true])
  for (const program of ['./sh', 'tools/sh', '"C:/code/shop/sh"', '"C:/Program Files/Git/bin/sh.exe"', '/bin/sh', '//host/share/bash', PS_PY, 'dash'])
    expect([program, ...both(`${program} "${launcher}" rules`, PS_SCRIPT, [...PS_HERE, '/bin/sh'].slice(0, 2))]).toEqual([program, false, false])
  // a Python nobody could ask about: bare names alone. What is no full path on this machine is none of claudentity's
  expect(both(`${PS_PY} "${PS_SCRIPT}" rules`, PS_SCRIPT, [])).toEqual([false, false])
  for (const here of ['', 'python', 'tools/python', './python', '//host/share/python', '\\\\host\\share\\python'])
    expect([here, ...both(`"${here}" "${PS_SCRIPT}" rules`.replace('"python"', 'tools/python'), PS_SCRIPT, [here])]).toEqual([here, false, false])
  // a venv, a version of its own, letters of any language: whatever the path is, that one
  for (const here of ['/home/u/shop/.venv/bin/python', '/opt/homebrew/opt/python@3.13/bin/python3.13'.replace('@', '-'), '/Users/u/내 파이썬/bin/python3'])
    expect([here, ...both(`"${here}" "/home/u/c/bin/claudentity.py" be shop --session s1`, '/home/u/c/bin/claudentity.py', [here])]).toEqual([here, true, true])
})

test('a backslash is a slash on Windows alone, and in Bash only within quotes', () => {
  const back = PS_SCRIPT.replace(/\//g, '\\'), unix = '/home/u/c/bin/claudentity.py'
  expect(ownCommand(`python "${back}" rules`, PS_SCRIPT, [])).toBe(true)
  expect(ownCommand(`python ${back} rules`, PS_SCRIPT, [])).toBe(false)
  for (const file of [unix.replace(/\//g, '\\'), `"${unix.replace(/\//g, '\\')}"`, `"/home\\u/c/bin/claudentity.py"`]) expect([file, ...both(`python ${file} rules`, unix, [])]).toEqual([file, false, false])
})

test('every argument is one its command has, whole and once, with a value of its own kind', () => {
  const own = (args: string) => both(`python "${PS_SCRIPT}" ${args}`, PS_SCRIPT, [])
  for (const args of ['be shop --session 0a1b2c3d-4e5f-6789-abcd-ef0123456789', 'be --session _a.b-C shop', 'be shop --subagent', 'be --none --session s1', 'learned', 'learned --session s1 --json --limit 5', 'learned --since 2026-12-01',
    'learned --since 2026-12-01T10:00:00Z --identity shared', 'why "Run make lint before a commit" --identity shop --json', 'recall deploy order --since 7d --until 12h --limit 3 --no-journal --json', 'recall "//host/share is a share"', 'recall --since 7d',
    'rules --identity shared', 'rules list', 'learn status', 'identity list', 'wiki read build.md --wiki shared', 'team status', 'team held', 'team held shop'])
    expect([args, ...own(args)]).toEqual([args, true, true])
  for (const args of [
    // a session's id is a name: no path, no drive, no share
    ...['a/b', '../a', '/a', '"C:/code/package"', 'C:a', '//host/share/x', '..', '.a', '"a b"', 'a:b', '배포', '""', '-a', '--none', 'a,b', 'a=b', 'a+b', '"s1 "'].flatMap(id => [`be shop --session ${id}`, `be --none --session ${id}`, `learned --session ${id}`]),
    // so is an identity, and a page is a name with .md
    ...['a/b', '../a', '//host/share', 'C:/x', 'Shop', '"a b"', 'shop.md', 'a.b', '-a', '1a'].flatMap(name => [`be ${name} --session s1`, `be ${name} --subagent`, `learned --identity ${name}`, `why x --identity ${name}`, `recall x --identity ${name}`,
      `rules --identity ${name}`, `wiki read build.md --wiki ${name}`, `team held ${name}`]),
    ...['../build.md', 'pages/build.md', '//host/share/build.md', 'C:/x.md', 'build', 'x.md.bak', '.md', '"a b.md"'].map(page => `wiki read ${page} --wiki shop`),
    // no short form of an option, none joined to its value, twice, unknown, or without its value
    'be shop --sess s1', 'be shop --session=s1', 'be shop --session', 'be shop --session s1 --session s2', 'be shop --sub', 'be --no --session s1', 'learned --lim 5', 'learned --limit=5', 'learned --i shop', 'learned --json --json', 'rules --id shop',
    'rules --identity=shop', 'rules --identity shop --identity shop', 'rules --team', 'rules --again', 'rules list list', 'rules "add" x', 'rules list add x', 'rules --identity shop "add" "x"', 'recall x --unknown', 'recall -h', 'be --help', 'recall "--json=1"', 'recall "-x y"',
    'learned --limit x', 'learned --limit -1', 'learned --limit 1e9', 'recall x --since tomorrow', 'recall x --since //host/x', 'learned extra', 'be shop other --session s1', 'why a b', 'learn status x', 'learn status --json', 'identity list x', 'team status x', 'team held a b',
    'wiki read build.md other.md --wiki shop', 'wiki write build.md --wiki shop', 'constructor', 'toString x', 'learn', 'wiki', 'team'])
    expect([args, ...own(args)]).toEqual([args, false, false])
})

test('no word of a Bash command can become the names of files', () => {
  for (const args of ['rules --identity *', 'rules --identity ?', 'rules --identity [a-z]', 'rules --identity sho*', 'rules --identity "*"', 'recall *', 'recall a*', 'recall ~', 'recall ~/x', 'recall a?', 'recall x "a"?', 'why [a]', 'why a?', 'team held *', 'be * --session s1', 'be shop --session *',
    'recall a\\ b', 'recall "a\\" b "c"', "recall a'b'", 'recall "a"b', 'recall "a', "recall 'a", 'recall x #y', 'recall =x', '*', 'recall a\u00a0b\u3000*', 'recall x\x00', 'recall x\ry'])
    expect([args, ownCommand(`python "${PS_SCRIPT}" ${args}`, PS_SCRIPT, [])]).toEqual([args, false])
  // in quotes they are search words of `recall` and `why`, and of nothing else, for Bash alone. One that a program could still
  // take for a pattern (a Windows Python that expands its own arguments) must not name a folder, a drive or a host
  for (const sign of ['*', '?', '[', '[a-z]', '~', '**'])
    for (const quote of ['"', "'"]) {
      const word = `${quote}how do I ${sign} deploy${quote}`, short = `${quote}a${sign}${quote}`
      for (const args of [`recall ${word}`, `recall ${short}`, `why ${word}`, `why ${short} --identity shop`, `recall ${word} b ${short} --limit 5`])
        expect([args, ...both(`python "${PS_SCRIPT}" ${args}`, PS_SCRIPT, [])]).toEqual([args, true, false])
      for (const args of [`rules ${short}`, `be ${short}`, `team held ${short}`, `recall x --identity ${short}`, `recall x --since ${short}`, `recall x --limit ${short}`, `why x --identity ${short}`,
        `learned --session ${short}`, `wiki read ${short} --wiki shop`, `wiki read build.md --wiki ${short}`, `forget ${short}`, `recall ${short}${sign}`, `recall x${short}`, `why ${short} ${short}`])
        expect([args, ...both(`python "${PS_SCRIPT}" ${args}`, PS_SCRIPT, [])]).toEqual([args, false, false])
    }
  for (const args of ['recall "how do I deploy?"', "recall 'who said: why?' b", 'recall "~/notes"', 'recall "note: b?"'])
    expect([args, ownCommand(`python "${PS_SCRIPT}" ${args}`, PS_SCRIPT, [])]).toEqual([args, true])
  for (const args of ['recall "//host/share/*"', 'recall "/*"', 'recall "a/b?"', 'recall "C:*"', "why 'c:x?'", 'recall "-*"', 'recall "--*"'])
    expect([args, ownCommand(`python "${PS_SCRIPT}" ${args}`, PS_SCRIPT, [])]).toEqual([args, false])
  for (const sign of ['$', '`', '\\', '!', '$x', '\\*'])
    for (const word of [`"a${sign}b"`, `'a${sign}b'`, `a${sign}b`, `"a ${sign} b?"`, `'${sign}'`])
      expect([word, ...both(`python "${PS_SCRIPT}" recall ${word}`, PS_SCRIPT, [])]).toEqual([word, false, false])
  expect(ownCommand(`python "${PS_SCRIPT}" recall "it's the user's, isn't it" 'say "hi"' a_b/c.py:12`, PS_SCRIPT, [])).toBe(true)
})

test('each shell\'s command is judged by that shell\'s rules, and any other call goes on to the normal permission question', async ($, on) => {
  mock.clock(on)
  mock.env(on, { USERPROFILE: 'C:/Users/u' })
  const asked: string[] = []
  on('tool.check', (_: any, e: any) => {
    asked.push(e.tool)
    return { decision: 'ask' }
  })
  sessionRecord = `{"identity": "${TOY_ID}"}`
  const runs: Run[] = []
  sessionFile(on)
  pythons = { python3: 'C:/Python/python.exe\n', python: 'tools/python' }
  engine(on, runs)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const script = String(runs.find(r => r.argv[2] === 'learned')!.argv[1])  // this plugin's claudentity.py, as the mod runs it
  reset()
  const check = async (tool: string, input: any) => (await ($ as any).tool.check({ tool, input }))?.decision
  expect(await check('PowerShell', { command: `& "C:/Python/python.exe" "${script}" be backend --session 1` })).toBe('allow')
  expect(await check('PowerShell', { command: `python "${script}" be backend --session 1` })).toBe('allow')
  expect(await check('Bash', { command: `"C:/Python/python.exe" "${script}" be backend --session 1` })).toBe('allow')
  expect(asked).toEqual([])
  const looked = runs.filter(r => r.argv[1] === '-I')  // asked once, of both names, from no folder of the project's
  expect(looked.map(r => r.argv[0]).sort()).toEqual(['python', 'python3'])
  for (const r of looked) expect((r.init as any).cwd.replace(/\\/g, '/')).toBe(script.replace(/\\/g, '/').replace(/\/claudentity\.py$/, ''))
  expect(await check('Bash', { command: `tools/python "${script}" be backend --session 1` })).toBe('ask')
  expect(await check('PowerShell', { command: `& "C:/code/tools/python" "${script}" be backend --session 1` })).toBe('ask')
  asked.length = 0
  expect(await check('PowerShell', { command: `& "C:/Python/python.exe" "${script}" rules --identity a,add,x` })).toBe('ask')
  expect(await check('PowerShell', { command: `"C:/Python/python.exe" "${script}" be backend --session 1` })).toBe('ask')  // Bash's form
  expect(await check('Bash', { command: `& "C:/Python/python.exe" "${script}" be backend --session 1` })).toBe('ask')
  expect(await check('PowerShell', {})).toBe('ask')
  expect(asked).toEqual(['PowerShell', 'PowerShell', 'Bash', 'PowerShell'])
})

test('the mod reads a command\'s last JSON line, or its whole output when that is indented JSON', () => {
  expect(lastJson('note\n{"a": 1}\n')).toEqual({ a: 1 })
  expect(lastJson('{\n  "items": [\n    1\n  ]\n}\n')).toEqual({ items: [1] })
  expect(() => lastJson('no json')).toThrow()
})
