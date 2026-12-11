import { describe, expect, it } from 'vitest'
import {
  ALL_MENU_TARGETS,
  createDesignerTopState,
  isMenuCommandEnabled,
  nextRunPhase,
  zoomPercent,
} from '@/features/designer/top/designerTop'

describe('designerTop model', () => {
  it('moves the run phase on start, pause, resume and stop, and refuses a second start', () => {
    expect(nextRunPhase('idle', 'run.next')).toBe('running')
    expect(nextRunPhase('idle', 'run.all')).toBe('running')
    expect(nextRunPhase('running', 'run.all')).toBe('running')
    expect(nextRunPhase('running', 'run.pause')).toBe('paused')
    expect(nextRunPhase('paused', 'run.resume')).toBe('running')
    expect(nextRunPhase('running', 'run.stop')).toBe('idle')
    expect(nextRunPhase('idle', 'edit.undo')).toBe('idle')
    expect(createDesignerTopState()).toEqual({ runPhase: 'idle', density: 'normal' })
  })

  it('enables a menu command by the run phase, the busy flag and whether the run is known', () => {
    expect(isMenuCommandEnabled('run.stop', 'idle')).toBe(false)
    expect(isMenuCommandEnabled('run.stop', 'running')).toBe(true)
    expect(isMenuCommandEnabled('run.stop', 'paused')).toBe(true)
    expect(isMenuCommandEnabled('run.stop', 'stopping')).toBe(false)
    expect(isMenuCommandEnabled('run.rerun', 'idle')).toBe(false)
    expect(isMenuCommandEnabled('run.validate', 'running')).toBe(false)
    expect(isMenuCommandEnabled('run.validate', 'idle')).toBe(true)
    expect(isMenuCommandEnabled('project.new', 'idle')).toBe(true)
    expect(isMenuCommandEnabled('run.all', 'idle', { ...ALL_MENU_TARGETS, runBusy: true })).toBe(false)
    expect(isMenuCommandEnabled('run.all', 'idle', { ...ALL_MENU_TARGETS, runUnknown: true })).toBe(false)
  })

  it('rounds the Canvas zoom to a whole percent and reads 100 without one', () => {
    expect(zoomPercent(undefined)).toBe(100)
    expect(zoomPercent(null)).toBe(100)
    expect(zoomPercent(0.756)).toBe(76)
    expect(zoomPercent(2)).toBe(200)
  })

  it('locks the commands that change an archived Flow and keeps navigation and selection', () => {
    const targets = { project: true, group: true, flow: true, readOnly: true, selectedCount: 3 }
    for (const command of ['edit.undo', 'edit.redo', 'edit.delete', 'edit.align-left', 'edit.auto-layout-horizontal',
      'run.next', 'run.all', 'run.pause', 'run.resume', 'run.stop', 'run.validate'] as const) {
      expect(isMenuCommandEnabled(command, 'idle', targets), command).toBe(false)
    }
    for (const command of ['view.fit', 'view.zoom-in', 'view.zoom-out', 'edit.select-mode', 'edit.select-all', 'edit.copy', 'flow.close'] as const) {
      expect(isMenuCommandEnabled(command, 'idle', targets), command).toBe(true)
    }
  })
})
