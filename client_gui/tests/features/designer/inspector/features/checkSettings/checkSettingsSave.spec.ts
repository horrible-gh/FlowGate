import { describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import CheckSettings from '@/features/designer/inspector/features/checkSettings/CheckSettings.vue'
import { apiFake } from '@testkit/network/apiFake'
import { forbidden, httpError, serverError } from '@testkit/network/httpErrors'
import {
  checkField,
  gateReceipt,
  gateServer,
  GateView,
  mountGate,
  RUN_READ_ROUTE,
  SETTINGS_READ_ROUTE,
  SETTINGS_WRITE_ROUTE,
} from '@testkit/seed/features/designer/inspector/features/gateCard/gateServer'
import { settle } from '@testkit/time/settle'

const TOGGLE = '[data-test="check-settings-auto-approve-value"]'
const CONFIRM = '[data-test="gate-confirm"]'

// The settings form and the decision bar of one gate; `settings: false` takes the form away, as leaving its tab does.
const FormAndBar = defineComponent({
  props: { target: { type: Object, required: true }, settings: { type: Boolean, default: true } },
  setup(props) {
    return () => h('div', [
      props.settings ? h(CheckSettings, { target: props.target as never }) : null,
      h(GateView, { target: props.target }),
    ])
  },
})

const refusal = (code: string, status = 409) => httpError(status, { ok: false, error: { code } })

describe('saving the settings of a gate', () => {
  it('draws only the card settings, saves the approval switch at once and restores the confirmed value after a refusal', async () => {
    const server = gateServer()
    const wrapper = await mountGate(server, CheckSettings)
    expect(wrapper.findAll('[data-test="check-settings-target"] option').map((option) => option.text())).toEqual(['main', 'release'])
    for (const text of ['자동 승인', 'Git 반영', '원격 반영']) expect(wrapper.text()).toContain(text)
    for (const name of ['usage', 'summary', 'hold-block']) expect(wrapper.find(`[data-test="check-settings-${name}"]`).exists()).toBe(false)

    await wrapper.get(TOGGLE).trigger('click')
    await settle(2)
    expect(server.requests.writes()).toHaveLength(1)
    expect(server.requests.writes()[0]!.body).toMatchObject({ field: 'auto_approve', value: true, expected_settings_version: 3 })
    expect(server.requests.writes()[0]!.query).toEqual({ keep_merge_targets: 'true' })
    expect(wrapper.get(TOGGLE).attributes('aria-checked')).toBe('true')

    apiFake.on(SETTINGS_WRITE_ROUTE, refusal('gate_settings_locked'), server.answerWrite)
    await wrapper.get(TOGGLE).trigger('click')
    await settle(2)
    expect(server.requests.writes()).toHaveLength(2)
    expect(wrapper.get(TOGGLE).attributes('aria-checked')).toBe('true')
    expect(wrapper.find('[data-field="auto_approve"]').exists()).toBe(true)
    expect(server.fieldValue('auto_approve')).toBe(true)
  })

  it('keeps the confirmed settings and the field failure when a save and both reads after it fail', async () => {
    const server = gateServer()
    const wrapper = await mountGate(server, FormAndBar)
    apiFake.on(SETTINGS_WRITE_ROUTE, serverError())
    apiFake.on(SETTINGS_READ_ROUTE, serverError())
    apiFake.on(RUN_READ_ROUTE, serverError())

    await wrapper.get(TOGGLE).trigger('click')
    await settle(2)
    expect(server.requests.writes()).toHaveLength(1)
    expect(server.requests.writes()[0]!.body).toMatchObject({ field: 'auto_approve', value: true, expected_settings_version: 3 })
    expect(wrapper.get(TOGGLE).attributes('aria-checked')).toBe('false')
    expect(wrapper.find('[data-test="check-settings-scope"]').exists()).toBe(true)
    expect(wrapper.find('[data-field="auto_approve"]').exists()).toBe(true)
    expect(wrapper.get(TOGGLE).attributes('disabled')).toBeDefined()
    expect(wrapper.get(CONFIRM).attributes('disabled')).toBeDefined()

    await wrapper.get(TOGGLE).trigger('click')
    await settle()
    expect(server.requests.writes()).toHaveLength(1)

    wrapper.unmount()
    const back = await mountGate(server, CheckSettings)
    expect(back.get(TOGGLE).attributes('aria-checked')).toBe('false')
    expect(back.find('[data-field="auto_approve"]').exists()).toBe(true)
    expect(back.get(TOGGLE).attributes('disabled')).toBeDefined()
  })

  it('keeps the independently read settings visible and locked when only the run read fails', async () => {
    const server = gateServer()
    apiFake.on(RUN_READ_ROUTE, serverError())
    const wrapper = await mountGate(server, CheckSettings)
    expect(wrapper.get(TOGGLE).attributes('aria-checked')).toBe('false')
    expect(wrapper.get(TOGGLE).attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-test="check-settings-scope"]').exists()).toBe(true)
    await wrapper.get(TOGGLE).trigger('click')
    await settle()
    expect(server.requests.writes()).toEqual([])
  })

  it('reports a stale settings write, reads the server values again and uses the new version on the retry', async () => {
    const server = gateServer()
    const wrapper = await mountGate(server, CheckSettings)
    const settingsBefore = server.requests.settingsReads().length
    const runsBefore = server.requests.runs().length
    apiFake.on(SETTINGS_WRITE_ROUTE, () => {
      server.settings = { ...server.settings, settings_version: 4, fields: { ...(server.settings.fields as Record<string, unknown>), push: checkField(true) } }
      return refusal('gate_context_changed')
    }, server.answerWrite)

    await wrapper.get(TOGGLE).trigger('click')
    await settle(2)
    expect(server.requests.writes()[0]!.body).toMatchObject({ field: 'auto_approve', value: true, expected_settings_version: 3 })
    expect(server.requests.settingsReads()).toHaveLength(settingsBefore + 1)
    expect(server.requests.runs()).toHaveLength(runsBefore + 1)
    expect(wrapper.get(TOGGLE).attributes('aria-checked')).toBe('false')
    expect(wrapper.get('[data-test="check-settings-push"]').attributes('aria-checked')).toBe('true')
    expect((wrapper.get('[data-test="check-settings-target"]').element as HTMLSelectElement).value).toBe('main')
    expect(wrapper.find('[data-field="auto_approve"]').exists()).toBe(true)

    await wrapper.get(TOGGLE).trigger('click')
    await settle(2)
    expect(server.requests.writes()).toHaveLength(2)
    expect(server.requests.writes()[1]!.body).toMatchObject({ field: 'auto_approve', value: true, expected_settings_version: 4 })
    expect(wrapper.get(TOGGLE).attributes('aria-checked')).toBe('true')
  })

  it('locks the confirmation during a settings write across tabs, then sends the returned settings version', async () => {
    const server = gateServer()
    const wrapper = await mountGate(server, FormAndBar)
    const slow = apiFake.hold()
    apiFake.on(SETTINGS_WRITE_ROUTE, slow.reply)
    await wrapper.get(TOGGLE).trigger('click')
    await settle()
    await wrapper.setProps({ settings: false })
    expect(wrapper.get(CONFIRM).attributes('disabled')).toBeDefined()

    server.settings = { ...server.settings, settings_version: 4, fields: { ...(server.settings.fields as Record<string, unknown>), auto_approve: checkField(true) } }
    slow.release(apiFake.ok(structuredClone(server.settings)))
    await settle(2)
    await wrapper.get(CONFIRM).trigger('click')
    await settle(2)
    expect(server.requests.decisions()).toHaveLength(1)
    expect(server.requests.decisions()[0]!.body).toMatchObject({ expected_settings_version: 4 })

    const back = await mountGate(server, CheckSettings)
    expect(back.get(TOGGLE).attributes('aria-checked')).toBe('true')
  })

  it('locks the settings on the gate settings_locked flag even if the settings read is not locked yet', async () => {
    const server = gateServer()
    server.setGate('done', 'idle', { settings_locked: true, decision: gateReceipt(server.ids.attemptId) })
    const wrapper = await mountGate(server, CheckSettings)
    expect(wrapper.get(TOGGLE).attributes('disabled')).toBeDefined()
    await wrapper.get(TOGGLE).trigger('click')
    await settle()
    expect(server.requests.writes()).toEqual([])
  })

  it('shows no guessed values after a failed settings read and reads both contexts again on retry', async () => {
    const server = gateServer()
    apiFake.on(SETTINGS_READ_ROUTE, forbidden(), server.answerSettings)
    const wrapper = await mountGate(server, CheckSettings)
    expect(wrapper.find('[data-test="check-settings-scope"]').exists()).toBe(false)
    const runsBefore = server.requests.runs().length

    await wrapper.get('[data-test="inspector-read-failure"] button').trigger('click')
    await settle(2)
    expect(wrapper.find('[data-test="check-settings-scope"]').exists()).toBe(true)
    expect(server.requests.runs()).toHaveLength(runsBefore + 1)
    expect(server.requests.settingsReads()).toHaveLength(2)
  })
})
