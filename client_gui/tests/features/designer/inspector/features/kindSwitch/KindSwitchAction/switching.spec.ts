import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import {
  CONVERT_ROUTE,
  FLOW,
  ROOT_B,
  ROOT_R,
  kindSwitchServer,
} from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchServer'
import {
  SWITCHED,
  SWITCH_ID,
  TARGET_B,
  confirmButtons,
  mountSwitch,
} from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchScreen'
import { settle } from '@testkit/time/settle'

describe('a switch', () => {
  it('R -> B: one converter call, refresh-flow once, no done line, and no second switch on the old id', async () => {
    const server = kindSwitchServer()
    const screen = await mountSwitch()
    const readsBefore = { document: server.documentReads().length, activity: server.activityReads().length }
    await screen.switchKind()

    expect(server.converts()).toEqual([{ docId: ROOT_R, newType: 'B', clientId: SWITCH_ID }])
    expect(screen.intents).toEqual([SWITCHED])
    expect(server.docs.has(ROOT_R)).toBe(false)
    expect(server.docs.get(ROOT_B)?.typeCode).toBe('B')
    // The old id is gone on the server: it is not read again.
    expect(server.documentReads()).toHaveLength(readsBefore.document)
    expect(server.activityReads()).toHaveLength(readsBefore.activity)
    // A finished switch shows no line beside the badge.
    expect(screen.line().exists()).toBe(false)
    // Until the Canvas moves the selection, the target still names the old id.
    expect(screen.openButton().attributes('disabled')).toBeDefined()
    // The badge already shows the kind the server switched to (it does not wait for the Canvas read).
    expect(screen.openButton().attributes('data-kind')).toBe('B')
    expect(screen.openButton().text()).toContain('버그')
    await screen.openButton().trigger('click')
    await settle(2)
    expect(confirmButtons()).toEqual([])
    expect(server.converts()).toHaveLength(1)
  })

  it('follows the new identity the Canvas gives and offers the way back', async () => {
    const server = kindSwitchServer()
    const screen = await mountSwitch()
    await screen.switchKind()
    await screen.wrapper.setProps({ target: TARGET_B })
    await settle(2)
    expect(screen.line().exists()).toBe(false)
    expect(screen.openButton().text()).toBe('버그 ▾')
    expect(screen.openButton().attributes('disabled')).toBeUndefined()
    expect(server.documentReads(ROOT_B).at(-1)?.query).toEqual({ include: 'root_conversion' })

    await screen.switchKind()
    expect(server.converts()).toEqual([
      { docId: ROOT_R, newType: 'B', clientId: SWITCH_ID },
      { docId: ROOT_B, newType: 'R', clientId: SWITCH_ID },
    ])
    expect(server.docs.get(ROOT_R)?.typeCode).toBe('R')
    expect(screen.intents).toEqual([SWITCHED, SWITCHED])
  })

  it('is busy while waiting for the answer, and a second click sends nothing', async () => {
    const server = kindSwitchServer()
    const held = apiFake.hold()
    apiFake.on(CONVERT_ROUTE, held.reply)
    const screen = await mountSwitch()
    await screen.switchKind()
    expect(screen.find('inspector-kind-switch').attributes('data-busy')).toBe('true')
    expect(screen.openButton().attributes('disabled')).toBeDefined()
    await screen.openButton().trigger('click')
    expect(server.converts()).toHaveLength(1)

    held.release(apiFake.ok({ data: { doc_id: ROOT_B, type_code: 'B', group_id: FLOW } }))
    await settle(2)
    expect(screen.find('inspector-kind-switch').attributes('data-busy')).toBe('false')
    expect(screen.intents).toEqual([SWITCHED])
  })
})
