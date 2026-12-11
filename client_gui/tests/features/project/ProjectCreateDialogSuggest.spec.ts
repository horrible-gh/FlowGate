import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import ProjectCreateDialog from '@/features/project/ProjectCreateDialog.vue'
import {
  SUGGEST_DEBOUNCE_MS,
  answerCreate,
  answerProjects,
  answerSuggest,
  clickOn,
  createdAs,
  listOf,
  projectModel,
  rawProject,
  suggestedAs,
  typeInto,
} from '@testkit/seed/features/project/projectDialogFixtures'

const PRIMARY = '.pcd-actions .ui-btn--primary'
const SUGGEST_BUTTON = '.pcd-id-row .ui-btn'
const idValue = (): string => (document.querySelector('#pcd-id') as HTMLInputElement).value

describe('features/project/ProjectCreateDialog id suggestion', () => {
  it('submits with the id that the auto-suggestion filled in', async () => {
    const clock = fakeClock()
    answerSuggest(suggestedAs('demo-suggested'))
    answerProjects(listOf())
    const create = answerCreate(createdAs(rawProject('demo-suggested', { project_name: 'New Project', description: '', color: '#2563eb' })))
    const { wrapper } = await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Demo')
    await settle()
    await clock.advance(SUGGEST_DEBOUNCE_MS)
    await settle()
    expect(idValue()).toBe('demo-suggested')

    clickOn(PRIMARY)
    await waitUntil(() => expect(wrapper.emitted('created')?.[0]).toEqual([projectModel('demo-suggested', 'New Project')]))
    expect(create.requests[0]?.body).toEqual({ project_name: 'Demo', project_id: 'demo-suggested', description: null, color: '#2563eb' })
  })

  it('auto-suggests an id from the name after the debounce while the id has not been touched', async () => {
    const clock = fakeClock()
    const suggest = answerSuggest(suggestedAs('demo-suggested'))
    await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Demo')
    await settle()
    await clock.advance(SUGGEST_DEBOUNCE_MS)
    await settle()
    expect(suggest.requests[0]?.body).toEqual({ text: 'Demo' })
    expect(idValue()).toBe('demo-suggested')
  })

  it('stops auto-suggesting once the id field has been edited by hand', async () => {
    const clock = fakeClock()
    answerSuggest(suggestedAs('should-not-apply'))
    await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-id', 'manual-id')
    typeInto('#pcd-name', 'Demo')
    await settle()
    await clock.advance(SUGGEST_DEBOUNCE_MS)
    await settle()
    expect(idValue()).toBe('manual-id')
  })

  it('fills the id from the suggest button again after a hand edit', async () => {
    fakeClock()
    answerSuggest(suggestedAs('re-suggested'))
    await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-id', 'manual-id')
    typeInto('#pcd-name', 'Demo')
    await settle()
    clickOn(SUGGEST_BUTTON)
    await waitUntil(() => expect(idValue()).toBe('re-suggested'))
  })

  it('never fires a debounce timer left from a closed session after the dialog reopens', async () => {
    const clock = fakeClock()
    const suggest = answerSuggest(suggestedAs('alpha-slug'))
    const { wrapper } = await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Alpha')
    await settle()
    // Close and reopen (a fresh create session) before the debounce ever fires.
    await wrapper.setProps({ open: false })
    await wrapper.setProps({ open: true })
    await settle()
    await clock.advance(SUGGEST_DEBOUNCE_MS * 2)
    await settle()
    expect(suggest.requests).toHaveLength(0)
    expect(idValue()).toBe('')
  })

  it('never fills the new session with an auto-suggest answer that arrives late from the closed one', async () => {
    const clock = fakeClock()
    const late = apiFake.hold()
    const suggest = answerSuggest(late.reply)
    const { wrapper } = await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Alpha')
    await settle()
    await clock.advance(SUGGEST_DEBOUNCE_MS)
    await settle()
    expect(suggest.requests).toHaveLength(1)

    await wrapper.setProps({ open: false })
    await wrapper.setProps({ open: true })
    typeInto('#pcd-name', 'Beta')
    await settle()
    late.release(suggestedAs('alpha-slug'))
    await settle()
    expect(idValue()).toBe('')
  })

  it('keeps the newer name\'s suggestion when an older, slower answer arrives after it', async () => {
    const clock = fakeClock()
    const alpha = apiFake.hold()
    answerSuggest(alpha.reply, suggestedAs('beta-slug'))
    await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Alpha')
    await settle()
    await clock.advance(SUGGEST_DEBOUNCE_MS)
    await settle()

    typeInto('#pcd-name', 'Beta')
    await settle()
    await clock.advance(SUGGEST_DEBOUNCE_MS)
    await settle()
    expect(idValue()).toBe('beta-slug')

    // Alpha's older, slower request answers after Beta's newer one already applied.
    alpha.release(suggestedAs('alpha-slug'))
    await settle()
    expect(idValue()).toBe('beta-slug')
  })

  it('the suggest button click supersedes a slower in-flight auto-suggest for an older name', async () => {
    const clock = fakeClock()
    const auto = apiFake.hold()
    answerSuggest(auto.reply, suggestedAs('manual-slug'))
    await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Alpha')
    await settle()
    await clock.advance(SUGGEST_DEBOUNCE_MS)
    await settle()

    clickOn(SUGGEST_BUTTON)
    await waitUntil(() => expect(idValue()).toBe('manual-slug'))

    auto.release(suggestedAs('auto-slug'))
    await settle()
    expect(idValue()).toBe('manual-slug')
  })

  it('releases the suggest button loading state when a name change supersedes an in-flight manual suggest', async () => {
    const clock = fakeClock()
    const manual = apiFake.hold()
    answerSuggest(manual.reply, suggestedAs('auto-slug'))
    await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Alpha')
    await settle()
    clickOn(SUGGEST_BUTTON)
    await settle()
    expect((document.querySelector(SUGGEST_BUTTON) as HTMLButtonElement).disabled).toBe(true)

    // Changing the name cancels the manual request, so the button must not stay stuck waiting for it.
    typeInto('#pcd-name', 'Beta')
    await settle()
    expect((document.querySelector(SUGGEST_BUTTON) as HTMLButtonElement).disabled).toBe(false)

    await clock.advance(SUGGEST_DEBOUNCE_MS)
    await settle()
    expect(idValue()).toBe('auto-slug')
    expect((document.querySelector(SUGGEST_BUTTON) as HTMLButtonElement).disabled).toBe(false)

    // The stale manual request answering later must not bring the loading state back.
    manual.release(suggestedAs('alpha-slug'))
    await settle()
    expect((document.querySelector(SUGGEST_BUTTON) as HTMLButtonElement).disabled).toBe(false)
  })

  it('a direct id edit cancels an in-flight manual suggest so its late answer never overwrites the id', async () => {
    fakeClock()
    const manual = apiFake.hold()
    answerSuggest(manual.reply)
    await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Alpha')
    await settle()
    clickOn(SUGGEST_BUTTON)
    await settle()

    typeInto('#pcd-id', 'manual-id')
    await settle()
    manual.release(suggestedAs('alpha-slug'))
    await settle()
    expect(idValue()).toBe('manual-id')
  })

  it('a name change cancels a pending manual suggest even when the id was already touched', async () => {
    fakeClock()
    const manual = apiFake.hold()
    answerSuggest(manual.reply)
    await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-id', 'manual-id')
    typeInto('#pcd-name', 'Alpha')
    await settle()

    clickOn(SUGGEST_BUTTON)
    await settle()
    expect((document.querySelector(SUGGEST_BUTTON) as HTMLButtonElement).disabled).toBe(true)

    // The stale slug must not land on the new name, and the button must be released.
    typeInto('#pcd-name', 'Beta')
    await settle()
    expect((document.querySelector(SUGGEST_BUTTON) as HTMLButtonElement).disabled).toBe(false)

    manual.release(suggestedAs('alpha-slug'))
    await settle()
    expect(idValue()).toBe('manual-id')
  })
})
