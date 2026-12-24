/** An identity's rules.md, the one file of its own a session is shown whole (memory.md has no cap): its characters and its cap. */
export type Memory = { chars: number; cap: number }

/** What a session's identity learned, as `claudentity learned --session <id> --json` printed it. */
export type Learned = {
  /** The identity's name (claudentity's records hold its id; a rename shows at the next refresh); '': none, and `problem` says
   * why there is a line at all. */
  identity: string
  today: number
  /** What this session's own learning cost, in dollars. */
  cost: number
  /** Of today's facts, those that went to the identity's team (0 without a team). */
  shared?: number
  notice: string
  /** What stands in the line for as long as it is so (the learning fails, the team's sync does); '': nothing. */
  problem?: string
  /** `problem` in full, for the open line. */
  detail?: string
  /** `team`: a line of the team's wiki, which a forget takes from every teammate. */
  lines: { text: string; forget: string; removed: boolean; team?: boolean }[]
  memory?: Memory | null
}

declare module 'claude-code' {
  interface PluginState {
    claudentity: {
      /** What this session's identity learned (`claudentity learned --session <id> --json`); null: not bound, and no problem to tell. */
      learned: Shaped<Learned | null>
      /** Whether the learned line's list is open. */
      learnedOpen: Shaped<boolean>
    }
  }
}
