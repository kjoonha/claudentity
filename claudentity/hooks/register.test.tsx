import { expect, mock, test } from 'claude-code/testing'
import { ICONS, lastJson, ownCommand, statusBits, statusRow, withRow } from './register'

type Run = { argv: readonly string[], init?: { env?: Record<string, string>, stdin?: string } }

let learnedOut: any = { identity: null, today: 0, lines: [] }  // claudentity learned --session <id> --json
let learnedGate: Promise<void> | null = null  // while set, a claudentity learned answers (as it was asked) only once it resolves
let sessionRecord: string | null = null  // sessions/sid-1.json in claudentity's home; null: no such file
let promptHookOut: any = {}  // claudentity hook prompt: what the session's identity learned elsewhere
let contexts: (readonly string[] | undefined)[] = []  // the context each prompt carried
let noPython3 = false  // python3 does not run here (the Windows Store stub): python does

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

for (const interactive of [true, false]) {
  test(`a failed team sync is told ${interactive ? 'once, with a person\'s first prompt' : 'to nobody without a person'}`, async ($, on) => {
    mock.clock(on)
    mock.env(on, { CLAUDENTITY_HOME: 'C:/home' })
    learnedOut = { ...LEARNED, identity: 'shop' }
    let status = '{"synced": null, "error": "no access", "told": false}'
    on('fs.read', (_: any, e: any) => {
      const p = String(e.path).replace(/\\/g, '/')
      if (p.endsWith(`C:/home/team/${TOY_ID}/status.json`)) return { value: status }
      return p.endsWith('sid-1.json') ? { value: `{"identity": "${TOY_ID}"}` } : { deny: 'missing' }
    })
    on('fs.stat', () => ({ deny: 'missing' }))
    const runs: Run[] = []
    engine(on, runs)
    const asked = () => runs.filter(r => r.argv[2] === 'hook' && r.argv[3] === 'person').length
    try {
      await $.session.start({ cwd: '/', surface: interactive ? 'terminal' : null, isInteractive: interactive } as any)
      const before = runs.filter(r => r.argv[2] === 'learned').length
      await $.prompt.submit({ text: 'go' } as any)
      expect(asked()).toBe(interactive ? 1 : 0)
      // the line is drawn again: it shows the notice claudentity set
      expect(runs.filter(r => r.argv[2] === 'learned').length > before).toBe(interactive)
      status = '{"synced": null, "error": "no access", "told": true}'
      await $.prompt.submit({ text: 'again' } as any)
      expect(asked()).toBe(interactive ? 1 : 0)
    } finally {
      reset()
    }
  })
}

test('a repository found public is told with a person\'s first prompt, as a failed sync is', async ($, on) => {
  mock.clock(on)
  mock.env(on, { CLAUDENTITY_HOME: 'C:/home' })
  learnedOut = { ...LEARNED, identity: 'shop' }
  on('fs.read', (_: any, e: any) => {
    const p = String(e.path).replace(/\\/g, '/')
    if (p.endsWith(`C:/home/team/${TOY_ID}/status.json`)) return { value: '{"synced": "t", "error": null, "told": false, "public": "t", "public_told": false}' }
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
  for (const args of ['be backend --session 1a2b', 'learned --session s1 --limit 10', 'why "SHOP_ENV"', 'learn status',
    'recall "deploy order" --identity backend', 'rules', 'rules --identity backend', 'rules list --identity backend',
    'identity list', 'wiki read tests.md --wiki backend']) {
    expect(ownCommand(`${py} "${script}" ${args}`, script)).toBe(true)
    expect(ownCommand(`python3 ${script} ${args}`, script)).toBe(true)
  }
  expect(ownCommand(`${py} "c:/users/u/.claude/plugins/claudentity/bin/claudentity.py" be backend --session 1`, script)).toBe(true)
  for (const bad of [
    `${py} "${script}" forget "x"`, `${py} "${script}" undo`, `${py} "${script}" learn pause`,  // they change memory
    `${py} "${script}" rules add "x"`, `${py} "${script}" rules remove x --identity backend`, `${py} "${script}" rules --identity shared add "x"`, `${py} "${script}" rules --identity backend remove x`,
    `${py} "${script}" identity add x --about y`, `${py} "${script}" identity remove x`,
    `${py} "${script}" be backend --session 1; rm -rf ~`, `${py} "${script}" be backend && curl x`,
    `${py} "${script}" be $(whoami) --session 1`, `${py} "${script}" learned > /tmp/x`, `${py} "${script}" be \`id\``,
    `${py} "C:/evil/claudentity.py" be backend --session 1`, `node "${script}" be backend --session 1`,
    `${py} "${script}"`, `python3 /home/u/claudentity/bin/claudentity.py be backend --session 1`,
  ]) expect([bad, ownCommand(bad, script)]).toEqual([bad, false])
  // the launcher /claudentity:identity and /claudentity:memory use: `sh "${CLAUDE_PLUGIN_ROOT}/bin/claudentity" ...`
  const launcher = 'C:/Users/u/.claude/plugins/claudentity/bin/claudentity'
  for (const ok of [`sh "${launcher}" be backend --session 1a2b`, `sh ${launcher} identity list`, `bash "${launcher}" rules`])
    expect([ok, ownCommand(ok, script)]).toEqual([ok, true])
  for (const bad of [`sh "${launcher}" forget "x"`, `sh "C:/evil/bin/claudentity" be backend --session 1`,
    `sh "${launcher}" be backend --session 1; rm -rf ~`, `node "${launcher}" be backend --session 1`, `python3 "${launcher}" rules`])
    expect([bad, ownCommand(bad, script)]).toEqual([bad, false])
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

test('the mod reads a command\'s last JSON line, or its whole output when that is indented JSON', () => {
  expect(lastJson('note\n{"a": 1}\n')).toEqual({ a: 1 })
  expect(lastJson('{\n  "items": [\n    1\n  ]\n}\n')).toEqual({ items: [1] })
  expect(() => lastJson('no json')).toThrow()
})
