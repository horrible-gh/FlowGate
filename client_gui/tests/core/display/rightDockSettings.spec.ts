import { beforeEach, describe, expect, it } from 'vitest'
import { loadRightDockSettings, resetRightDockSettingsForTest } from '@/core/display/rightDockSettings'
import { moveTool, resetRightDockToolsForTest, rightDockTools, setFloating } from '@/features/designer/shell/rightDockTools'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const saves = () => apiFake.requests
  .filter((request) => request.method === 'PATCH' && request.path === '/api/v1/me/ui-settings')
  .map((request) => request.body)

beforeEach(() => {
  resetRightDockSettingsForTest()
  resetRightDockToolsForTest()
  apiFake.on('PATCH /api/v1/me/ui-settings', (request) => apiFake.ok({ ok: true, settings: request.body }))
})

describe('the right Dock settings connected to the Designer right tools', () => {
  it('puts the saved order and floating tools on the right tools without saving them again', async () => {
    apiFake.on('GET /api/v1/me/ui-settings', apiFake.ok({
      settings: { designer_right_tab_order: 'git,file,palette,conversation', designer_right_tab_floating: '' },
    }))
    await loadRightDockSettings()
    await settle(3)
    expect(rightDockTools.order).toEqual(['git', 'file', 'palette', 'conversation'])
    expect(rightDockTools.floating).toEqual([])
    expect(saves()).toEqual([])
  })

  it('saves a change of the right tools in the stored form', async () => {
    moveTool('git', 0)
    setFloating('palette', true)
    await waitUntil(() => saves().length === 2)
    expect(saves()).toEqual([
      { designer_right_tab_order: 'git,conversation,palette,file' },
      { designer_right_tab_floating: 'palette,file' },
    ])
    expect(rightDockTools.order).toEqual(['git', 'conversation', 'palette', 'file'])
    expect(rightDockTools.floating).toEqual(['palette', 'file'])
  })
})
