// Parts of the history answer that the Git station specs share, as the server sends them.
export type Raw = Record<string, unknown>

export const commit = (sha: string, parents: string[], more: Raw = {}): Raw =>
  ({ sha, parents, subject: `do ${sha}`, author: 'Kim', committed_at: '2026-12-24T10:00:00+09:00', kind: 'commit', landed_by: null, group_id: null, ...more })
export const ref = (name: string, kind = 'local', group: string | null = null, tip = 'c1'): Raw => ({ name, kind, tip, group_id: group })
export const flow = (no: number, state: string): Raw => ({ group_id: `g${no}`, flow_no: no, title: `Flow ${no}`, branch: `fg/flow/v1/${no}`, state, archived: false })

/** A base whose last commit merged Flow 9. */
export const MERGED = [
  commit('b2', ['b1', 'f1'], { kind: 'flow_merge', group_id: 'g9' }),
  commit('f1', ['b1'], { landed_by: 'b2', group_id: 'g9' }),
  commit('b1', []),
]
