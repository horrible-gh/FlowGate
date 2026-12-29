import { describe, expect, it } from 'vitest'
import { elementSize } from '@testkit/browser/elementSize'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import {
  DOCUMENT_ROUTE,
  FLOW,
  ROOT_B,
  ROOT_R,
  kindSwitchServer,
} from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchServer'
import {
  SWITCHED,
  SWITCH_ID,
  TARGET_B,
  TARGET_R,
  confirmButtons,
  confirmText,
  menuItem,
  mountSwitch,
} from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchScreen'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

describe('the kind badge and its menu', () => {
  it('closes an open kind menu when another R document becomes the target', async () => {
    const server = kindSwitchServer()
    const otherId = 'flowgate.v02.9999.0001-R'
    server.docs.set(otherId, { typeCode: 'R', disposed: false })
    const screen = await mountSwitch()
    await screen.openButton().trigger('click')
    await settle(2)
    expect(menuItem('B')).not.toBeNull()

    await screen.wrapper.setProps({ target: { ...TARGET_R, flowId: 'flowgate.v02.9999', nodeId: `doc:${otherId}`, docId: otherId } })
    await settle(2)

    // A menu opened for the previous document must not offer a mutation of this one.
    expect(menuItem('B')).toBeNull()
    expect(screen.openButton().attributes('aria-expanded')).toBe('false')
    expect(server.converts()).toEqual([])
    expect(server.docs.get(otherId)?.typeCode).toBe('R')
    // A fresh, explicit choice on the new document still switches at once.
    await screen.pickOther()
    expect(server.converts()).toEqual([{ docId: otherId, newType: 'B', clientId: SWITCH_ID }])
  })

  it('closes an open menu when its target becomes read-only', async () => {
    const server = kindSwitchServer()
    const screen = await mountSwitch()
    await screen.openButton().trigger('click')
    await settle(2)
    expect(menuItem('B')).not.toBeNull()

    await screen.wrapper.setProps({ target: { ...TARGET_R, viewMode: 'revision', readOnly: 'revision', viewsLatest: false } })
    await settle(2)

    expect(menuItem('B')).toBeNull()
    expect(screen.openButton().attributes('disabled')).toBeDefined()
    expect(server.converts()).toEqual([])
  })

  it('shows the requirement badge of an unassigned R root, offers the bug kind in its menu and reads its guards', async () => {
    const server = kindSwitchServer()
    const screen = await mountSwitch()
    expect(screen.openButton().text()).toBe('요구사항 ▾')
    expect(screen.openButton().attributes('data-to')).toBe('B')
    expect(screen.openButton().attributes('disabled')).toBeUndefined()
    expect(screen.openButton().attributes('title')).toBe('종류 전환')

    await screen.openButton().trigger('click')
    await settle(2)
    expect(document.body.querySelector('[data-test="kind-switch-menu"] p')?.textContent).toBe('종류')
    expect(menuItem('R')?.getAttribute('aria-checked')).toBe('true')
    expect(menuItem('B')?.textContent?.trim()).toBe('🐞버그')
    // Picking the kind it already has asks nothing.
    menuItem('R')!.click()
    await settle(2)

    expect(confirmButtons()).toEqual([])
    expect(server.converts()).toEqual([])
    expect(server.documentReads(ROOT_R)[0]?.query).toEqual({ include: 'root_conversion' })
    expect(server.activityReads()[0]?.query).toEqual({ group_id: FLOW })
    expect(screen.line().exists()).toBe(false)
  })

  it('opens the menu from the left edge of the badge, away from the project list', async () => {
    kindSwitchServer()
    const screen = await mountSwitch()
    elementSize(screen.openButton().element, { left: 300, top: 60, width: 80, height: 22 })

    await screen.openButton().trigger('click')
    await settle(2)

    const menu = menuItem('B')!.closest<HTMLElement>('[role="menu"]')!
    expect(menu.style.left).toBe('300px')
    expect(menu.style.transform).toBe('')
  })

  it('offers the way back on a B root', async () => {
    const server = kindSwitchServer()
    server.docs.set(ROOT_B, { typeCode: 'B', disposed: false })
    const screen = await mountSwitch(TARGET_B)
    expect(screen.openButton().text()).toBe('버그 ▾')
    expect(screen.openButton().attributes('data-to')).toBe('R')
  })

  it('switches at once when the other kind is picked: no confirmation', async () => {
    const server = kindSwitchServer()
    const screen = await mountSwitch()
    await screen.pickOther()

    expect(confirmButtons()).toEqual([])
    expect(confirmText()).toBe('')
    expect(document.body.textContent).not.toContain('문서 번호(0001-R → 0001-B)가 바뀌고')
    expect(server.converts()).toEqual([{ docId: ROOT_R, newType: 'B', clientId: SWITCH_ID }])
    expect(screen.intents).toEqual([SWITCHED])
  })

  it('does not wait for the state read that is still pending when the other kind is picked', async () => {
    const server = kindSwitchServer()
    const read = server.holdNextDocumentRead()
    const screen = await mountSwitch()
    await waitUntil(() => server.documentReads(ROOT_R).length > 0)

    await screen.pickOther()
    expect(server.converts()).toEqual([{ docId: ROOT_R, newType: 'B', clientId: SWITCH_ID }])
    expect(screen.intents).toEqual([SWITCHED])

    read.answer()
    await settle(2)
    expect(confirmButtons()).toEqual([])
    expect(server.converts()).toHaveLength(1)
    expect(screen.intents).toHaveLength(1)
  })

  it('lets the server judge when the state read failed: nothing is blocked', async () => {
    const server = kindSwitchServer()
    apiFake.on(DOCUMENT_ROUTE, serverError())
    const screen = await mountSwitch()
    await screen.pickOther()
    expect(confirmButtons()).toEqual([])
    expect(server.converts()).toEqual([{ docId: ROOT_R, newType: 'B', clientId: SWITCH_ID }])
  })

  it.each(['answer', 'fail'] as const)('starts nothing when the state read that is pending at unmount ends with %s', async (end) => {
    const server = kindSwitchServer()
    const read = server.holdNextDocumentRead()
    const screen = await mountSwitch()
    await waitUntil(() => server.documentReads(ROOT_R).length > 0)
    screen.wrapper.unmount()
    read[end]()
    await settle(2)
    expect(server.converts()).toEqual([])
    expect(screen.intents).toEqual([])
  })

  it('starts nothing on the Node left behind when its state read answers after a Node change', async () => {
    const server = kindSwitchServer()
    server.docs.set(ROOT_B, { typeCode: 'B', disposed: false })
    const read = server.holdNextDocumentRead()
    const screen = await mountSwitch()
    await waitUntil(() => server.documentReads(ROOT_R).length > 0)
    await screen.wrapper.setProps({ target: TARGET_B })
    read.answer()
    await settle(2)
    expect(server.converts()).toEqual([])
    expect(confirmButtons()).toEqual([])
  })

  it.each([
    ['en', 'Requirement ▾'],
    ['ja', '要件 ▾'],
  ] as const)('writes the badge of an R root in %s', async (locale, text) => {
    kindSwitchServer()
    const screen = await mountSwitch(TARGET_R, locale)
    expect(screen.openButton().text()).toBe(text)
  })
})
