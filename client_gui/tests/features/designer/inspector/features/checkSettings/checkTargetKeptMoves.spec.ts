import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { checkTargetErrorKey } from '@/features/designer/inspector/features/checkSettings/checkSettingsModel'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'
import {
  CHECK_TARGET_LIST,
  checkTargetServer,
  control,
  expectNothingKept,
  optionNames,
  refresh,
  refusalReply,
  selected,
  switchableCheck,
  type CheckTargetServer,
} from '@testkit/seed/features/designer/inspector/features/checkSettings/checkTargetServer'

let server: CheckTargetServer
beforeEach(() => {
  server = checkTargetServer()
})
const LIST = CHECK_TARGET_LIST

describe('kept merge targets across moves of the Inspector', () => {
  it.each((['nodeId', 'flowId'] as const).flatMap((key) => (['arrives-away', 'arrives-back'] as const).map((order) => ({ key, order }))))(
    'a GET sent before moving to another $key keeps no list when its ok answer arrives late ($order)',
    async ({ key, order }) => {
      const { w, kept, away, back } = await switchableCheck(server, key)
      expect(kept.targetCache.value?.options).toEqual(LIST)
      const release = server.holdNextRead()
      const late = kept.reload()
      await settle()
      away()
      await settle()
      expect(kept.targetCache.value).toBeNull()
      if (order === 'arrives-away') {
        release()
        await late
        await settle()
        // The old ok answer arrived while away: it may set the values, never the kept list.
        expect(kept.settings.value?.mergeTargetState?.status).toBe('ok')
        expect(kept.targetCache.value).toBeNull()
        server.lookupFails('timeout')
        back()
        await settle()
      } else {
        back()
        await settle()
        release()
        await late
        await settle()
        // Back on the card the old answer is a live ok answer (shown as live), but it keeps nothing.
        expect(optionNames(w)).toEqual(LIST)
        expect(kept.targetCache.value).toBeNull()
        server.lookupFails('timeout')
        await kept.reload()
        await settle()
      }
      expect(kept.settings.value?.mergeTargetState?.status).toBe('timeout')
      expect(kept.cachedTargets()).toBeNull()
      expectNothingKept(server, w, 'feature/v0.2.0')
      expect(server.writes()).toEqual([])
      // A read sent after the return keeps candidates again.
      server.lookupSucceeds()
      await kept.reload()
      await settle()
      expect(kept.targetCache.value?.options).toEqual(LIST)
    },
  )

  it('a PATCH answered after the Inspector moved away keeps its saved value but no list', async () => {
    const { w, kept, away, back } = await switchableCheck(server, 'nodeId')
    const release = server.holdNextWrite()
    const saving = kept.change('merge_target_branch', 'main')
    await settle()
    away()
    await settle()
    expect(kept.targetCache.value).toBeNull()
    release()
    expect(await saving).toBe(true)
    await settle()
    // The saved answer is authoritative for the value and the version, not for keeping candidates.
    expect(kept.settings.value?.settingsVersion).toBe(7)
    expect(kept.targetCache.value).toBeNull()
    server.lookupFails('timeout')
    back()
    await settle()
    expect(kept.cachedTargets()).toBeNull()
    expectNothingKept(server, w, 'main')
  })

  it.each(['merge_target_not_found', 'merge_target_busy'] as const)(
    'a PATCH refused (%s) after the Inspector moved to another check card keeps no list through its follow-up read',
    async (code) => {
      const { w, kept, away, back } = await switchableCheck(server, 'nodeId')
      expect(kept.targetCache.value?.options).toEqual(LIST)
      const answer = apiFake.hold()
      server.queueWrite(() => answer.reply)
      const saving = kept.change('merge_target_branch', 'main')
      await settle()
      away()
      await settle()
      expect(kept.targetCache.value).toBeNull()
      const reads = server.reads().length
      answer.release(refusalReply(code))
      expect(await saving).toBe(false)
      await settle()
      // The refusal is read again and the follow-up GET answers ok with the live list, but keeps nothing for the card left.
      expect(server.reads()).toHaveLength(reads + 1)
      expect(kept.settings.value?.mergeTargetState?.status).toBe('ok')
      expect(kept.settings.value?.settingsVersion).toBe(6)
      expect(kept.targetCache.value).toBeNull()
      expect(kept.cachedTargets()).toBeNull()
      server.lookupFails('timeout')
      back()
      await settle()
      expect(kept.settings.value?.mergeTargetState?.status).toBe('timeout')
      expect(kept.cachedTargets()).toBeNull()
      // No list from before the move: only the saved name, unverified; the refusal stays as the control error.
      expect(optionNames(w)).toEqual(['feature/v0.2.0 (미검증)'])
      expect(control(w).attributes('disabled')).toBeUndefined()
      expect(selected(w)).toBe('feature/v0.2.0')
      expect(w.get('[data-test="check-settings-target-error"]').text()).toBe(i18n.global.t(`gui.inspector.checkSettings.${checkTargetErrorKey(code)}`))
      expect(refresh(w).attributes('disabled')).toBeUndefined()
      expect(server.writes()).toHaveLength(1)
    },
  )
})
