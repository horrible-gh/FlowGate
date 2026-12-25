// Parts of the history answer that the Git station specs share, as the server sends them, and the lines of a graph made of them.
import type { StationGraph } from '@/features/git/stationGraph'

export type Raw = Record<string, unknown>

export const commit = (sha: string, parents: string[], more: Raw = {}): Raw =>
  ({ sha, parents, subject: `do ${sha}`, author: 'Kim', committed_at: '2026-12-24T10:00:00+09:00', kind: 'commit', landed_by: null, group_id: null, ...more })
export const ref = (name: string, kind = 'local', group: string | null = null, tip = 'c1', more: Raw = {}): Raw => ({ name, kind, tip, group_id: group, ...more })
export const flow = (no: number, state: string, more: Raw = {}): Raw => ({ group_id: `g${no}`, flow_no: no, title: `Flow ${no}`, branch: `fg/flow/v1/${no}`, state, archived: false, ...more })

/** A base whose last commit merged Flow 9. */
export const MERGED = [
  commit('b2', ['b1', 'f1'], { kind: 'flow_merge', group_id: 'g9' }),
  commit('f1', ['b1'], { landed_by: 'b2', group_id: 'g9' }),
  commit('b1', []),
]

/** Follow every line down from the dot it leaves to the dot it reaches; `broken` when it stops between two rows. */
export function links(graph: StationGraph): string[] {
  return graph.rows.flatMap((row, at) => row.lines.filter((line) => line.part === 'out').map((line) => {
    for (const below of graph.rows.slice(at + 1)) {
      if (below.lines.some((item) => item.part === 'in' && item.from === line.to)) return `${row.commit.sha}>${below.commit.sha}`
      if (!below.lines.some((item) => item.part === 'pass' && item.from === line.to)) return `${row.commit.sha}>broken`
    }
    return `${row.commit.sha}>below`
  }))
}
