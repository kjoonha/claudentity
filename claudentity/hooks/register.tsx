// claudentity mod: a thin shell around bin/claudentity.py for a session bound to an identity. It draws the
// learned line above the prompt (`✦ <identity> · learned N today[ · N shared][ · $N this session]`, opening to the newest facts, each with an X
// that forgets it) and a row on the status line, puts what the identity learned elsewhere (and, on the first
// prompt, the wiki lines that fit it) beside a prompt, and lets claudentity's read-only commands run without a
// permission prompt. All decisions live in claudentity.py; an unbound session runs no Python, but to say above the
// prompt that the learning fails, or that config.json has a mistake, while it is so.
import { atom, read, update } from 'claude-code'
import type { Register } from 'claude-code'

import type { Learned, Memory } from '../types'

// what this session's identity learned, as `claudentity learned --session <id> --json` printed it (`identity`: its name,
// which the session record does not hold: that holds its id); null: not bound,
// and no problem to tell
const learned = atom({ plugin: 'claudentity', key: 'learned' } as const, null as Learned | null, { shape: 'learned-1' })
// the learned line's list is open
const learnedOpen = atom({ plugin: 'claudentity', key: 'learnedOpen' } as const, false as boolean, { shape: 'learned-open-1' })
// the identity's learned lines the open line lists
const LEARNED_SHOWN = 5

// Module state starts over on a reload; session.start runs again then.
/** This Claude session's id: claudentity keeps its record under it. */
let sessionId: string | undefined
let statusOn = true  // config.json `statusline`: claudentity's row on the status line
let icons = 'emoji'  // config.json `icons`: emoji, nerd or plain
let python: string | null = null
let firstAsked = false  // this process asked for the wiki lines of its first prompt once bound (claudentity keeps it once per session)
let interactive = false  // a person is at the prompt (session.start's isInteractive): false under `claude -p` and the SDK
let personLooked: string | undefined  // the session whose news for a person (personNews) was looked for
let learnedRun: Promise<void> | null = null
let learnedAgain = false

/** The claudentity commands a session may run with no permission prompt: binding itself to an identity (`be`,
 * which every session is asked to do) and commands that only read claudentity's own files. Changing memory
 * (`forget`, `undo`, `learn pause`) still goes through the person's permission mode. */
// `rules` reads only when nothing but `list` and `--identity <name>` follow it: argparse takes `add` or `remove`
// anywhere after the options, and those change what every session follows
// `team status` and `team held` read; the other team commands, `share` and `restore` send or link: they ask
const OWN_COMMANDS = /^(?:be|learned|why|recall|rules(?:\s+(?:list|--identity\s+\S+))*$|learn\s+status|identity\s+list|wiki\s+read|team\s+(?:status|held))(?:\s|$)/

function unquote(s: string): string {
  return /^(["']).*\1$/.test(s) ? s.slice(1, -1) : s
}

/** Whether `command` is `<python> <this plugin's claudentity.py> <one of OWN_COMMANDS>`, or the launcher the
 * commands use, `sh <this plugin's bin/claudentity> <one of OWN_COMMANDS>`, and nothing else: no shell operator,
 * substitution or redirection, so no other command rides along. `script`: cliScript's path (the launcher is
 * `claudentity` beside it). */
export function ownCommand(command: string, script: string): boolean {
  const c = command.trim()
  if (/[;&|`$<>(){}\n\r]/.test(c)) return false
  const m = c.match(/^("[^"]+"|'[^']+'|\S+)\s+("[^"]+"|'[^']+'|\S+)\s+(.+)$/)
  return m !== null && runsOwn(unquote(m[1]!), unquote(m[2]!), m[3]!, script)
}

/** Whether the program `program` with the file `file` and the words `rest` (as typed) is python with this plugin's
 * claudentity.py, or sh with its launcher, and one of OWN_COMMANDS. */
function runsOwn(program: string, file: string, rest: string, script: string): boolean {
  const exe = fwd(program).split('/').pop()!.toLowerCase()
  const target = /^python(?:3(?:\.\d+)?)?(?:\.exe)?$/.test(exe) ? fwd(script)
    : /^(?:ba)?sh(?:\.exe)?$/.test(exe) ? fwd(script).replace(/\.py$/, '') : null
  if (!target) return false
  const same = (a: string, b: string) => /^[a-z]:\//i.test(b) ? a.toLowerCase() === b.toLowerCase() : a === b
  return same(fwd(file), target) && OWN_COMMANDS.test(rest)
}

// The words of a command PowerShell runs without a question, by what they may hold, never by what they may not: PowerShell
// takes typographic quotes, dashes and spaces for the plain ones, `a,b` for two words, `--%` for the end of its own parsing,
// and what it hands a program is split again there (a `\` before the closing quote, a quote inside; Git's sh expands `*`,
// `?`, `[`, `~` and `@file` of a Windows caller itself). So: letters, digits and the few signs that mean nothing to any of them.
const PS_PATH = String.raw`"[\p{L}\p{M}\p{N} _./:\\+=,#~-]+"|'[\p{L}\p{M}\p{N} _./:\\+=,#~-]+'|[\p{L}\p{N}_./:\\-]+`
const PS_WORD = String.raw`(?:"[\p{L}\p{M}\p{N} _./:+=,#-]+"|'[\p{L}\p{M}\p{N} _./:+=,#-]+'|--[a-z]+(?:-[a-z]+)*|[\p{L}\p{N}_][\p{L}\p{M}\p{N}_./:-]*)`
const PS_COMMAND = new RegExp(`^ *(& +)?(${PS_PATH}) +(${PS_PATH}) +(${PS_WORD}(?: +${PS_WORD})*) *$`, 'u')
// a program by its name alone, or by a full path on a drive or from the root: not from the working folder, a share or another provider
const PS_PROGRAM = /^(?:(?:[a-z]:)?[\\/](?![\\/])[^:]+|[^\\/:]+)$/i

/** ownCommand for the PowerShell tool: `[&] <python> <claudentity.py> <one of OWN_COMMANDS>`, or `sh` and the launcher, on one
 * line of the plain words above. A quoted program needs the call operator `&` (without it PowerShell reads a string). */
export function ownPowerShell(command: string, script: string): boolean {
  const m = command.match(PS_COMMAND)
  if (!m) return false
  const program = unquote(m[2]!)
  if (program !== m[2] && !m[1]) return false
  return PS_PROGRAM.test(program) && runsOwn(program, unquote(m[3]!), m[4]!, script)
}

/** The Python that runs here, found once: python3, else python; null when neither does. */
async function findPython($: any): Promise<string | null> {
  if (python) return python
  for (const py of ['python3', 'python']) {
    try {
      const r = await $.process.run([py, '-c', '1'], { timeoutMs: 30_000 })
      if (r.exitCode === 0) return (python = py)
    } catch {
      // not on PATH: try the next name
    }
  }
  return null
}

/** What `$.process.run` gets beside the argv: `stdin`, when given. */
function runInit(mine?: { stdin?: string }): any {
  const init: any = { timeoutMs: 300_000 }
  if (mine?.stdin !== undefined) init.stdin = mine.stdin
  return init
}

/** The path of `claudentity.py`, with forward slashes. */
function cliScript($: any): string {
  return fwd(`${$.plugin.root}/bin/claudentity.py`)
}

/** A path with forward slashes. */
function fwd(p: string): string {
  return p.replace(/\\/g, '/')
}

/** A Git Bash style /c/x path as c:/x (as claudentity.py's native_path reads it), with forward slashes. */
export function nativePath(p: string): string {
  return fwd(p).replace(/^\/([a-zA-Z])\//, '$1:/')
}

/** claudentity's home: $CLAUDENTITY_HOME, else ~/.claudentity. */
async function homeDir($: any): Promise<string> {
  return (await $.env.get('CLAUDENTITY_HOME'))
    || `${(await $.env.get('USERPROFILE')) || (await $.env.get('HOME'))}/.claudentity`
}

/** The JSON a command printed last: its last line, or all of its output when that is one indented JSON value.
 * Throws when neither is JSON. */
export function lastJson(stdout: string): any {
  const text = String(stdout ?? '').trim()
  try {
    return JSON.parse(text.split('\n').pop() || 'null')
  } catch (e) {
    if (text.startsWith('{') || text.startsWith('[')) return JSON.parse(text)
    throw e
  }
}

/** Run `claudentity.py <args>` and parse its JSON; null when it failed (a timeout, an exit, output that is no JSON). */
async function cli($: any, args: string[], mine?: { stdin?: string }): Promise<any> {
  // the name that runs `-c 1`: the Windows Store's python3 stub exits 1
  const py = await findPython($)
  if (!py) return null
  try {
    const r = await $.process.run([py, cliScript($), ...args], runInit(mine))
    if (r.exitCode !== 0) return null
    try {
      return lastJson(r.stdout)
    } catch {
      return null  // not JSON
    }
  } catch {
    return null
  }
}

/** This session's learned summary into `learned`: the identity it is bound to and what that identity learned
 * today. Nothing (not bound, a failing CLI) clears it; it never throws. */
async function refreshLearned($: any): Promise<void> {
  // one call runs at a time; a call made meanwhile waits for it and the run goes once more, so the newest answer stays
  if (learnedRun) {
    learnedAgain = true
    return learnedRun
  }
  learnedRun = (async () => {
    do {
      learnedAgain = false
      await refreshLearnedOnce($)
    } while (learnedAgain)
  })().finally(() => { learnedRun = null })
  return learnedRun
}

const FORGET_TEAM = 'Forget it for the team'
const KEEP_IT = 'Keep it'
/** What the X of a team's fact asks first: forgetting it takes it from every teammate. */
export const FORGET_TEAM_QUESTION = 'This fact is the team\'s: forget it for every teammate? Its text stays in the team\'s git history.'

/** The X of a learned fact: claudentity forgets that one entry, and the line shows what was removed. A fact of the team's
 * wiki goes from every teammate: the person is asked first, and told after what stays (the text in the git history and on
 * the team's list of forgotten facts). */
async function forget($: any, line: { forget: string, team?: boolean }): Promise<void> {
  const identity = (await read($, learned))?.identity
  if (!identity) return $.ui.status('claudentity: could not forget that')
  if (line.team) {
    let answer = ''
    try {
      answer = await $.ui.ask(FORGET_TEAM_QUESTION, { options: [FORGET_TEAM, KEEP_IT], header: 'Team fact' })
    } catch {
      answer = ''  // dismissed, or nobody to ask: nothing is forgotten
    }
    if (answer !== FORGET_TEAM) return
  }
  const out = await cli($, ['forget', line.forget, '--identity', identity])
  if (!out) return $.ui.status('claudentity: could not forget that')
  if (out.team === true) $.ui.status(`claudentity: forgotten for the whole team. ${String(out.note ?? '')}`.trim())
  await refreshLearned($)
}

async function refreshLearnedOnce($: any): Promise<void> {
  if (!sessionId) return
  try {
    let next: Learned | null = null
    if (await sessionBound($) || (interactive && (await learningFails($) || await configMistake($)))) {
      const out = await cli($, ['learned', '--session', sessionId, '--json', '--limit', String(LEARNED_SHOWN)])
      const problem = typeof out?.problem === 'string' ? out.problem : ''
      const detail = typeof out?.problem_detail === 'string' ? out.problem_detail : ''
      if (out && !out.identity && problem) {
        next = { identity: '', today: 0, cost: 0, notice: '', problem, detail, lines: [] }
      } else if (out && typeof out.identity === 'string' && out.identity) {
        if (typeof out.statusline === 'boolean') statusOn = out.statusline
        if (typeof out.icons === 'string') icons = out.icons
        next = {
          identity: out.identity, today: Number(out.today) || 0, cost: Number(out.session_cost) || 0, notice: String(out.notice ?? ''),
          shared: Number(out.shared) || 0, problem, detail,
          memory: memoryOf(out.memory),
          lines: Array.isArray(out.lines) ? out.lines.map((l: any) => ({ text: String(l?.text ?? ''), forget: String(l?.forget ?? l?.text ?? ''), removed: l?.action === 'remove', team: l?.wiki === 'team' })) : [],
        }
      }
    }
    // the same answer redraws nothing; a notice is said once, so the refresh that finds none brings the normal line back
    await update($, learned, old => JSON.stringify(old) === JSON.stringify(next) ? old : next)
  } catch {
    // a failing call or write leaves the line as it was
  }
}

/** What the identity this session works as learned in other sessions since its last prompt, for the model
 * beside the prompt; null when nothing. Python runs only when learned.log grew past what the session has
 * seen (`sessions/<id>.seen`, which binding sets and `claudentity hook prompt` keeps), so a prompt with no news costs one stat. */
async function learnedNews($: any): Promise<string | null> {
  if (!sessionId) return null
  try {
    if (!(await sessionBound($))) return null
    const base = await homeDir($)
    const size = (await $.fs.stat(nativePath(`${base}/learn/learned.log`)))?.size
    let seen: number | null = null
    try {
      seen = Number(String(await $.fs.read(nativePath(`${base}/sessions/${sessionId}.seen`))).trim())
    } catch {
      seen = null  // not looked yet: claudentity starts it at the log's end
    }
    if (seen !== null && Number.isFinite(seen) && seen === size) return null
    const out = await cli($, ['hook', 'prompt'], { stdin: JSON.stringify({ session_id: sessionId }) })
    const text = out?.hookSpecificOutput?.additionalContext
    return typeof text === 'string' && text ? text : null
  } catch {
    return null  // no log yet, or a failing call: the prompt goes in as it is
  }
}

/** On a bound session's first prompt, the lines of its identity's wikis that fit the prompt and that its
 * snapshot left out (memory.md has no cap); null when none. Asked once per process; claudentity answers once per session. */
async function firstRecall($: any, text: string): Promise<string | null> {
  if (!sessionId || firstAsked || !text.trim()) return null
  try {
    // a session that binds itself during its first turn (`claudentity be`) gets the lines with its first prompt after
    if (!(await sessionBound($))) return null
    firstAsked = true
    const out = await cli($, ['hook', 'first-prompt'], { stdin: JSON.stringify({ session_id: sessionId, prompt: text }) })
    const got = out?.hookSpecificOutput?.additionalContext
    return typeof got === 'string' && got ? got : null
  } catch {
    return null  // a failing call: the prompt goes in as it is
  }
}

/** What only a person is told, once per session, with the first prompt a person typed (not a slash command, not a
 * machine's prompt such as a task notification): the offer to join the team of the session's project, for the model
 * (null when none), and that the repository of its identity's team went public, for the learned line. Never under `claude -p` or the SDK.
 * Python runs only when there is one: the session start hook kept the offer (`sessions/<id>.offer`), and the team's
 * status.json says that this was not told; and for the line, when it holds the error of a sync the line does not show yet. */
async function personNews($: any, e: any): Promise<string | null> {
  if (!sessionId || !interactive || personLooked === sessionId || e.isMeta || e.command) return null
  personLooked = sessionId
  try {
    const home = await homeDir($)
    let offer = false
    try {
      offer = Boolean(await $.fs.stat(nativePath(`${home}/sessions/${sessionId}.offer`)))
    } catch {
      offer = false  // no offer kept
    }
    let ident: string | null = null
    try {
      ident = JSON.parse(String(await $.fs.read(nativePath(`${home}/sessions/${sessionId}.json`))))?.identity || null
    } catch {
      ident = null  // not bound
    }
    let untold = false
    if (ident) {
      try {
        const status = JSON.parse(String(await $.fs.read(nativePath(`${home}/team/${ident}/status.json`))))
        untold = Boolean(status?.public) && !status?.public_told  // sharing by itself stopped: told once
        if (status?.error && !(await read($, learned))?.problem) void refreshLearned($)  // the sync this start began failed
      } catch {
        untold = false  // no team, or never synced
      }
    }
    if (!offer && !untold) return null
    const out = await cli($, ['hook', 'person'], { stdin: JSON.stringify({ session_id: sessionId }) })
    if (untold) await refreshLearned($)  // the line shows the notice it set
    const got = out?.hookSpecificOutput?.additionalContext
    return typeof got === 'string' && got ? got : null
  } catch {
    return null  // a failing call: the prompt goes in as it is
  }
}

/** A memory size as claudentity.py prints it ({chars, cap}), else null. */
function memoryOf(m: any): Memory | null {
  return m && Number(m.cap) > 0 ? { chars: Number(m.chars) || 0, cap: Number(m.cap) } : null
}

/** Whether this session's record in claudentity's home holds an identity's id: read directly, so an unbound session
 * runs no python. An id of a removed identity counts too: `claudentity learned` then answers with no identity. */
async function sessionBound($: any): Promise<boolean> {
  try {
    const path = nativePath(`${await homeDir($)}/sessions/${sessionId}.json`)
    return Boolean(JSON.parse(String(await $.fs.read(path)))?.identity)
  } catch {
    return false  // no record yet: not bound
  }
}

/** Whether the newest extraction failed (learn/failed.json, read directly: a session without an identity starts Python for
 * nothing less). Whether the user is told is claudentity's to say; what is marked `untold` never is. */
async function learningFails($: any): Promise<boolean> {
  try {
    const rec = JSON.parse(String(await $.fs.read(nativePath(`${await homeDir($)}/learn/failed.json`))))
    return Boolean(rec?.error) && !rec.untold
  } catch {
    return false  // no extraction yet
  }
}

/** Whether config.json has a mistake: claudentity's hooks keep learn/config-problem there while it has. */
async function configMistake($: any): Promise<boolean> {
  try {
    return Boolean(await $.fs.stat(nativePath(`${await homeDir($)}/learn/config-problem`)))
  } catch {
    return false
  }
}

// ---------------------------------------------------------------- status line
/** One piece of the status line; a higher `drop` goes first when the line is too wide. */
type Part = { text: string; drop: number }

/** Terminal cells a string takes: Hangul, CJK and emoji take two. */
function cellWidth(s: string): number {
  let n = 0
  for (const ch of s) {
    const c = ch.codePointAt(0) ?? 0
    n += (c >= 0x1100 && c <= 0x115f) || (c >= 0x3130 && c <= 0x318f) || (c >= 0x4e00 && c <= 0x9fff)
      || (c >= 0xac00 && c <= 0xd7a3) || (c >= 0x1f300 && c <= 0x1faff) || c === 0x2728 || c === 0x26aa || c === 0x26ab ? 2 : 1
  }
  return n
}

/** `parts` in their order, the least needed (highest `drop`, the last of those first) dropped until they fit
 * `width` cells joined by `sep`. */
function dropToFit<T extends Part>(parts: T[], width: number | undefined, sep: string): T[] {
  let kept = parts
  const len = (list: T[]) => cellWidth(list.map(p => p.text).join(sep))
  while (width && kept.length > 1 && len(kept) > width) {
    const worst = Math.max(...kept.map(p => p.drop))
    const at = kept.map(p => p.drop).lastIndexOf(worst)
    kept = kept.filter((_, i) => i !== at)
  }
  return kept
}

const INK = { lavender: '#b9a6ff', green: '#7ee8a6', yellow: '#ffd866', red: '#ff6b6b', magenta: '#e58bff', dim: '#6b6880' }

/** What claudentity's status line row shows: the identity, the context and memory used, facts learned today and
 * what this session's learning cost. */
export type StatusBits = { who: string, ctx?: number, memory?: Memory | null, today?: number, cost?: number }
type Bit = Part & { color?: string }

/** The status line's icons per config `icons`: emoji; nerd, a Nerd Font's Font Awesome glyphs (the same code points in
 * every Nerd Font version); plain, characters any font has. */
export const ICONS: Record<string, Record<string, string>> = {
  emoji: { who: '👤', ctx: '💬', mem: '🧠', today: '✨', cost: '💲' },
  nerd: { who: '\uf007', ctx: '\uf075', mem: '\uf1c0', today: '\uf005', cost: '\uf155' },
  plain: { who: '@', ctx: 'ctx', mem: 'mem', today: '+', cost: '$' },
}

/** A percentage's color: green while there is room, yellow when it gets full, red near the top. */
const level = (p: number) => (p < 60 ? INK.green : p < 85 ? INK.yellow : INK.red)

/** The row's parts, in emoji and numbers; a higher `drop` goes first when the row is too narrow. */
export function statusBits(b: StatusBits, set: string = icons): Bit[] {
  const mem = b.memory ? Math.round(100 * b.memory.chars / b.memory.cap) : null
  const I = ICONS[set] ?? ICONS.emoji!
  const bits: (Bit | null)[] = [
    { text: `${I.who} ${b.who}`, drop: 0, color: INK.lavender },
    b.ctx !== undefined ? { text: `${I.ctx} ${b.ctx}%`, drop: 2, color: level(b.ctx) } : null,
    mem !== null ? { text: `${I.mem} ${mem}%`, drop: 3, color: level(mem) } : null,
    b.today ? { text: `${I.today} ${b.today}`, drop: 4, color: INK.magenta } : null,
    b.cost ? { text: `${I.cost}${set === 'nerd' ? ' ' : ''}${b.cost.toFixed(2)}`, drop: 7, color: INK.dim } : null,
  ]
  return bits.filter((p): p is Bit => p !== null)
}

const ROW_SEP = '  '

/** The row as the status line draws it: the parts that fit `width`, each in its color (SGR). */
export function statusRow(bits: Bit[], width?: number): string {
  const kept = dropToFit(bits, width, ROW_SEP)
  const sgr = (color: string) => {
    const n = parseInt(color.slice(1), 16)
    return `\x1b[38;2;${(n >> 16) & 255};${(n >> 8) & 255};${n & 255}m`
  }
  return kept.map(p => (p.color ? `${sgr(p.color)}${p.text}\x1b[39m` : p.text)).join(ROW_SEP)
}

/** The status line's text with claudentity's row under the command's own (or after its last row, when the line
 * has no row to spare). */
export function withRow(theirs: string | null, row: string, maxRows: number): string {
  const rows = theirs ? theirs.replace(/\n+$/, '').split('\n') : []
  if (rows.length < maxRows) return [...rows, row].join('\n')
  return [...rows.slice(0, maxRows - 1), `${rows[maxRows - 1]}${ROW_SEP}${row}`].join('\n')
}

/** The session's context used, as Claude Code says it; undefined when it cannot. */
async function contextPercent($: any): Promise<number | undefined> {
  try {
    const p = (await $.session.usage())?.context?.percent
    return typeof p === 'number' ? Math.round(p) : undefined
  } catch {
    return undefined
  }
}

/** What claudentity's status line row shows for this session, or null: a session bound to no identity. */
async function statusOf($: any): Promise<StatusBits | null> {
  const got = await read($, learned)
  if (!got?.identity) return null
  return { who: got.identity, ctx: await contextPercent($), memory: got.memory ?? null, today: got.today, cost: got.cost }
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const r = await next(e)
    // the process env has no session id: ask the session itself
    sessionId = await $.session.id()
    interactive = (e as any).isInteractive === true
    // the learned line: now, and after each turn (in turn.complete)
    await refreshLearned($)
    return r
  })

  // a session bound to an identity: one line of what the identity learned today, opening to its last lines. A
  // problem that lasts (`problem`) stands in it as long as it does; a session without an identity has a line for that alone
  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    if (e.props.hasSurvey) return next(e)
    const got = await read($, learned)
    if (!got) return next(e)
    const { Box, Text, Button } = $.ui.resolve(e) as any
    const open = await read($, learnedOpen)
    // what stands comes first: the row is cut at its end
    const standing = got.problem ? ` ${got.identity || 'claudentity'} · ${got.problem.replace(/\s+/g, ' ')} ·` : ''
    return (
      <Box flexDirection="column">
        <Button key="learned" plain onPress={() => void update($, learnedOpen, v => !v)}>
          <Text dimColor wrap="truncate-end"><Text color="magenta">✦</Text>{got.notice
            ? `${standing} ${got.notice.replace(/\s+/g, ' ')}`
            : !got.identity ? standing.replace(/ ·$/, '')
            : `${standing || ` ${got.identity} ·`} learned ${got.today} today${got.shared ? ` · ${got.shared} shared` : ''}${got.cost > 0 ? ` · $${got.cost.toFixed(2)} this session` : ''}`}</Text>
        </Button>
        {open && got.detail ? <Text dimColor wrap="wrap">{got.detail.replace(/\s+/g, ' ')}</Text> : null}
        {open ? got.lines.slice(-LEARNED_SHOWN).map((l, i) => (
          <Box key={`fact-${i}`}>
            <Text dimColor wrap="truncate-end">{`• ${l.text.replace(/\s+/g, ' ')}`}</Text>
            {l.removed ? '' : <Button key={`forget-${i}`} label=" ✕" onPress={() => void forget($, l)} />}
          </Box>
        )) : null}
      </Box>
    )
  })

  // claudentity's row on the status line, under the person's own statusLine command (terminal only): the identity,
  // in emoji and numbers. config.json `statusline: false` leaves it out.
  on('ui.render', { component: 'StatusLine' }, async ($, e: any, next) => {
    const bits = statusOn && e.props.maxRows > 0 ? await statusOf($) : null
    if (!bits) return next(e)
    // after the command's last row when no row is spare: only what that row leaves of the width
    const rows = e.props.text ? String(e.props.text).replace(/\n+$/, '').split('\n') : []
    const last = rows.length >= e.props.maxRows ? rows[e.props.maxRows - 1] ?? '' : null
    const width = last === null ? e.props.columns
      : Math.max(1, e.props.columns - cellWidth(last.replace(/\x1b\[[0-9;]*m/g, '')) - ROW_SEP.length)
    const row = statusRow(statusBits(bits), width)
    return next({ ...e, props: { ...e.props, text: withRow(e.props.text, row, e.props.maxRows) } })
  })

  on('prompt.submit', async ($, e, next) => {
    // what its identity learned elsewhere goes in beside the prompt (the mod, not a hook, so a prompt with no
    // news starts no Python)
    const found = await firstRecall($, String((e as any).text ?? ''))
    const news = await learnedNews($)
    const offer = await personNews($, e)
    // a problem goes as soon as it is no more; where there is no line, one may have come since (a look at two files)
    const line = await read($, learned)
    if (line ? line.problem : interactive) void refreshLearned($)
    const extra = [found, news, offer].filter((t): t is string => Boolean(t))
    if (extra.length) return next({ ...e, context: [...((e as any).context ?? []), ...extra] } as any)
    return next(e)
  })

  // binding a session to its identity, and reading claudentity's own files, asks the person nothing
  const OWN = { decision: 'allow', reason: 'claudentity binds the session to its identity or reads its own files' } as const
  on('tool.check', { tool: 'Bash' }, async ($, e: any, next) =>
    ownCommand(String(e.input?.command ?? ''), cliScript($)) ? OWN : next(e))
  // Claude Code on Windows has a PowerShell tool too: the same commands, read by PowerShell's rules
  on('tool.check', { tool: 'PowerShell' }, async ($, e: any, next) =>
    ownPowerShell(String(e.input?.command ?? ''), cliScript($)) ? OWN : next(e))

  on('turn.complete', async ($, e: any, next) => {
    if (e.agentId === undefined) void refreshLearned($)
    return next(e)
  })
}
