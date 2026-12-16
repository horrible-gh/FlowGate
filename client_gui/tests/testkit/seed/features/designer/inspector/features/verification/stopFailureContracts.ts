// Server envelopes of the self-check verification row: the stop-failed reasons, a stopped run and a hidden row, as the server sends them.
const RUN = {
  self_check_run_id: 'scr_1',
  status: 'running',
  started_at: '2026-11-19T11:56:00+00:00',
  enqueued_at: '2026-11-19T12:00:00+00:00',
  finished_at: null,
  show_at: '2026-11-19T12:00:00+00:00',
  elapsed_seconds: 240,
}

const stopFailed = (stopReason: string) => ({
  ok: true,
  verification: {
    flow_id: 'flow_verify_stop',
    node_key: 'gn_4',
    visible: true,
    state: 'stop_failed',
    run: RUN,
    blocker: null,
    actions: ['force_stop', 'mark_ended'],
    stop_reason: stopReason,
  },
})

/** The stop-failed answers by reason, a stopped run and a hidden row. */
export const stopFailureContract = {
  host_changed: stopFailed('host_changed'),
  processes_remain: stopFailed('processes_remain'),
  owner_alive: stopFailed('owner_alive'),
  ownership_unknown: stopFailed('ownership_unknown'),
  stopped: {
    ok: true,
    verification: {
      flow_id: 'flow_verify_stop',
      node_key: 'gn_4',
      visible: true,
      state: 'stopped',
      run: { ...RUN, status: 'cancelled', finished_at: '2026-11-19T12:00:00+00:00' },
      blocker: null,
      actions: [],
      stop_reason: null,
    },
  },
  hidden: {
    ok: true,
    verification: {
      flow_id: 'flow_verify_stop',
      node_key: 'gn_4',
      visible: false,
      state: 'hidden',
      run: null,
      blocker: null,
      actions: [],
      stop_reason: null,
    },
  },
}
