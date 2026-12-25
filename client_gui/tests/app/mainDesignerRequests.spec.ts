import { describe, expect, it } from 'vitest'
import {
  bootMainAt,
  ENTRY_ROLES,
  entryUsername,
  permissionReads,
  serveDesignerEntry,
} from '@testkit/seed/app/designerEntryReplies'
import { fakeClock } from '@testkit/time/fakeClock'
import { waitUntil } from '@testkit/time/waitUntil'

const $ = (selector: string) => document.querySelector(selector)

describe('entering /app/designer through the app entry point', () => {
  it.each(ENTRY_ROLES)('reads /auth/me, ui-settings, workspaces and the permission round only once or twice each in ten seconds as %s', async (role) => {
    const clock = fakeClock()
    serveDesignerEntry(role)

    await bootMainAt('/designer')
    const { default: router } = await import('@/app/router/index')
    const { useCurrentUser } = await import('@/core/auth/currentUser')
    const { systemCan, newProjectDecision } = await import('@shared/permissions/capabilities')
    const { modelessStyle } = await import('@/core/overlay/modelessRegistry')

    // The ten seconds are watched from the moment the Designer is on screen; every read since the entry counts.
    await waitUntil(() => $('[data-test="designer-shell"]') !== null)
    await clock.advance(10_000)
    const atTen = permissionReads()

    // The screen is the Designer for every role.
    expect(router.currentRoute.value.name).toBe('designer')
    expect(window.location.pathname).toBe('/app/designer')
    expect($('.gui-app-shell [data-test="designer-shell"]')).not.toBeNull()
    expect($('[data-test="designer-taskbar"]')).not.toBeNull()
    expect(modelessStyle.value).toBe('modern')

    // Who is signed in and what they may do, unchanged per role.
    expect(useCurrentUser().user.value?.username).toBe(entryUsername(role))
    expect(useCurrentUser().user.value?.isAdmin).toBe(role === 'system_admin')
    expect(systemCan('system.settings.manage')).toBe(role === 'system_admin')
    expect(systemCan('system.user.read')).toBe(role === 'system_admin')
    expect(newProjectDecision().allowed).toBe(role === 'system_admin')

    for (const value of Object.values(atTen)) {
      expect(value).toBeGreaterThanOrEqual(1)
      expect(value).toBeLessThanOrEqual(2)
    }
  })
})
