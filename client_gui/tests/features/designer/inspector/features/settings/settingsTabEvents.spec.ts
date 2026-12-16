import { describe, expect, it } from 'vitest'
import { SETTINGS_EVENTS } from '@/features/designer/inspector/features/settings/useSettings'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import {
  SEQUENCE_FLOW,
  SEQUENCE_NODES,
  SEQUENCE_ROOT,
  movedTarget,
  sequenceTarget,
  serveSequenceSettings,
} from '@testkit/seed/features/designer/inspector/features/settings/sequenceSettingsServer'
import {
  isDisabled,
  mountSettingsTab,
  refreshesOf,
  selectOf,
  valueOf,
} from '@testkit/seed/features/designer/inspector/features/settings/sequenceSettingsScreen'

const { pending: PENDING } = SEQUENCE_NODES

describe('settings tab on a sequence step: events and Node changes', () => {
  it.each(SETTINGS_EVENTS)('%s about the Flow reads the rows again; another Flow’s does not', async (event) => {
    const clock = fakeClock()
    const server = serveSequenceSettings()
    const { wrapper: w, frames } = await mountSettingsTab(sequenceTarget(PENDING))
    frames.open()
    expect(server.sequence.requests).toHaveLength(1)
    frames.emit(event, { groupId: 'flowgate.v02.0099', docId: null })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle(3)
    expect(server.sequence.requests).toHaveLength(1)
    server.state.rows[2] = { ...server.state.rows[2]!, review_count: 3 }
    frames.emit(event, { groupId: SEQUENCE_FLOW, docId: SEQUENCE_ROOT })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle(3)
    expect(server.sequence.requests).toHaveLength(2)
    expect(valueOf(w, 'reviewCount')).toBe('3')
  })

  it('a reconnect reads the rows again', async () => {
    const clock = fakeClock()
    const server = serveSequenceSettings()
    const { frames } = await mountSettingsTab(sequenceTarget(PENDING))
    frames.open()
    frames.reconnect()
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle(3)
    expect(server.sequence.requests).toHaveLength(2)
  })

  it('another save wrote the rows again (the slot id is gone from the read): the Canvas is read again once, the form waits without a line', async () => {
    const server = serveSequenceSettings()
    server.state.rows[2] = { ...server.state.rows[2]!, item_id: 999 }
    const { wrapper: w, intents } = await mountSettingsTab(sequenceTarget(PENDING))
    expect(refreshesOf(intents)).toBe(1)
    expect(w.find('[data-test="inspector-pane-state"]').exists()).toBe(false)
    expect(isDisabled(selectOf(w, 'provider'))).toBe(true)
    await w.setProps({ target: movedTarget(PENDING, 999) })
    await settle(3)
    expect(valueOf(w, 'provider')).toBe('aip_haiku')
    expect(isDisabled(selectOf(w, 'provider'))).toBe(false)
    expect(refreshesOf(intents)).toBe(1)
  })

  it('the step starts on the same Node (an event reads it again): the 🔒 line and the stored values, off', async () => {
    const clock = fakeClock()
    const server = serveSequenceSettings()
    const { wrapper: w, frames } = await mountSettingsTab(sequenceTarget(PENDING))
    frames.open()
    server.state.rows[2] = { ...server.state.rows[2]!, status: 'in_progress' }
    frames.emit('ai_invoke_started', { groupId: SEQUENCE_FLOW, docId: `${SEQUENCE_FLOW}.0006-T` })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle(3)
    expect(w.find('[data-test="inspector-lock-note"]').text()).toBe('🔒 실행 중')
    expect(valueOf(w, 'provider')).toBe('aip_haiku')
    for (const name of ['provider', 'reviewCount', 'reviewer'] as const) expect(isDisabled(selectOf(w, name))).toBe(true)
    expect(server.save.requests).toHaveLength(0)
  })
})
