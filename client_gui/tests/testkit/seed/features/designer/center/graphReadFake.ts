// A Flow graph source whose reads wait until the spec answers each one, for the Designer Center session specs.
import { vi } from 'vitest'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowGraphSource } from '@/features/designer/center/graph/flowGraphSource'

/** One Graph read the session started and the spec has not answered yet. */
export interface PendingGraphRead {
  projectId: string
  flowId: string
  resolve: (graph: FlowGraph) => void
  reject: (error: Error) => void
}

export interface GraphReadFake {
  /** The source to hand to `createDesignerCenterSession`; `loadGraph` is a `vi.fn` the spec can count. */
  source: FlowGraphSource
  /** Every read in the order the session started it. */
  reads: PendingGraphRead[]
}

/** Answer the i-th read with `reads[i].resolve(graph)` or `reads[i].reject(error)`. */
export function graphReadFake(isSample = false): GraphReadFake {
  const reads: PendingGraphRead[] = []
  const source: FlowGraphSource = {
    isSample,
    loadGraph: vi.fn(
      (projectId: string, flowId: string) =>
        new Promise<FlowGraph>((resolve, reject) => reads.push({ projectId, flowId, resolve, reject })),
    ),
  }
  return { source, reads }
}
