// R↔B switch delay: a write that named itself (its `x-canvas-client-id`, e.g. useKindSwitch's id per switch) is followed
// by two signals of one commit — this tab's refresh after the answer and the Canvas event carrying that id. Both
// come after the commit, so the read the first one starts already shows it, and the second one reads nothing. An id
// pairs an answer with an event only (never two events: another tab's events all carry that tab's id), once, per
// Flow; the latest PAIRED_SIGNALS_KEPT are kept. A failed read forgets the Flow's ids, so the second one reads.
const PAIRED_SIGNALS_KEPT = 16

export function createPairedSignals() {
  const pairedSignals = new Map<string, Map<string, 'answer' | 'event'>>()
  function pairedAlready(flowId: string, id: string, side: 'answer' | 'event'): boolean {
    let seen = pairedSignals.get(flowId)
    const other = seen?.get(id)
    if (seen && other !== undefined && other !== side) {
      seen.delete(id)
      return true
    }
    if (!seen) pairedSignals.set(flowId, (seen = new Map()))
    seen.delete(id)
    seen.set(id, side)
    for (const oldest of seen.keys()) {
      if (seen.size <= PAIRED_SIGNALS_KEPT) break
      seen.delete(oldest)
    }
    return false
  }
  return {
    pairedAlready,
    forget: (flowId: string) => { pairedSignals.delete(flowId) },
    clear: () => { pairedSignals.clear() },
  }
}
