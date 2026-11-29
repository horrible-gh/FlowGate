// The Flow work base of the Group worktree session (gitWorktreeSession.ts).
import type { WorkBaseRequest, WorktreeCore } from './gitWorktreeModel'

export function createWorktreeWorkBase(core: WorktreeCore) {
  const { state, marks, wsrc, projectId, groupId, gateOpen } = core
  // the work-base generation — bumped synchronously on every project / Flow /
  // gate change and on dispose, apart from `gen` (whose context watcher runs batched and may see
  // A → B → A as no change) — the latest read, the one running (shared in its generation), the
  // generation a read was already sent for and a gate-opening read waiting for the turn to end.
  let wbGen = 0
  let wbSeq = 0
  let wbRequest: WorkBaseRequest | null = null
  let wbReadGen = -1
  let wbQueued = false

  // ── Flow work base ─────────────────────────────
  // A read is tied to its project, Flow, work-base generation and number: only the latest read of
  // the current context applies, so an answer from before a switch (A → B → A too), a closed gate
  // or dispose changes no value, failure or loading state. The answer applies only while the
  // project, Flow and open gate it was asked for are still the current ones, and must name that
  // project and Flow; a mismatch, a malformed answer and every failure (403 / 404 / network)
  // empty the value — never the last one, never the project base. Its `gitEnabled` decides
  // nothing here (the gate keeps the git/status judgment). Nothing retries on its own, and no
  // E1 / E8 sequence, target or confirm ticket is touched.

  // A context / gate change or dispose: the value, its state and the running read go at once.
  function voidWorkBase(): void {
    wbGen += 1
    wbRequest = null
    state.workBase = null
    state.workBaseLoad = 'idle'
  }

  // The gate opened for a context: one read at the end of the turn, unless one was already sent
  // in this generation (a refreshWorkBase() right after the switch) — A → B → A in one turn reads
  // only the last A, and a switch followed by a refresh reads the new Flow once.
  function queueWorkBaseRead(): void {
    if (wbQueued) return
    wbQueued = true
    void Promise.resolve().then(() => {
      wbQueued = false
      if (wbReadGen !== wbGen) void readWorkBase()
    })
  }

  function readWorkBase(): Promise<void> {
    const wt = wsrc()
    const pid = projectId()
    const gid = groupId()
    if (!wt || !pid || !gid || marks.disposed || !gateOpen.value) return Promise.resolve()
    const running = wbRequest
    if (running && running.generation === wbGen && running.projectId === pid && running.groupId === gid) {
      return running.promise
    }
    const request: WorkBaseRequest = { projectId: pid, groupId: gid, generation: wbGen, seq: ++wbSeq, promise: Promise.resolve() }
    const current = () =>
      request.generation === wbGen &&
      request.seq === wbSeq &&
      !marks.disposed &&
      gateOpen.value &&
      projectId() === pid &&
      groupId() === gid
    wbRequest = request
    wbReadGen = wbGen
    state.workBase = null
    state.workBaseLoad = 'loading'
    request.promise = (async () => {
      try {
        const answer = await wt.loadWorkBase(gid)
        if (!current()) return
        const ref = answer?.effectiveWorkBaseRef
        if (answer?.projectId !== pid || answer.groupId !== gid || !(ref === null || typeof ref === 'string')) {
          state.workBase = null
          state.workBaseLoad = 'error'
          return
        }
        state.workBase = ref?.trim() ? ref : null
        state.workBaseLoad = 'ready'
      } catch {
        if (!current()) return
        state.workBase = null
        state.workBaseLoad = 'error'
      } finally {
        if (wbRequest === request) wbRequest = null
      }
    })()
    return request.promise
  }

  return { voidWorkBase, queueWorkBaseRead, readWorkBase }
}
