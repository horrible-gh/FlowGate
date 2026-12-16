import { describe, expect, it } from 'vitest'
import { terminalButtonState } from '@/features/designer/flowTerminal/state'
import { openFailureOf, terminalSocketUrl } from '@/features/designer/flowTerminal/api'
import { inputFrame, parseServerMessage, resizeFrame } from '@/features/designer/flowTerminal/protocol'
import { NOT_ADMIN, status } from '@testkit/seed/features/designer/flowTerminal/terminalFixtures'

/** The error an axios call rejects with when the server answers 409 and a contract code. */
const conflict = (code: string) => Object.assign(new Error(code), { isAxiosError: true, response: { status: 409, data: { detail: { code } } } })

describe('terminal state and contract helpers', () => {
  it('hides for a non-admin or an unknown status, lights an open one; `enabled` is not read', () => {
    expect(terminalButtonState(null, false)).toBe('hidden')
    expect(terminalButtonState(NOT_ADMIN, false)).toBe('hidden')
    expect(terminalButtonState(status({ enabled: false }), false)).toBe('ready')
    expect(terminalButtonState(status({ enabled: undefined }), true)).toBe('on')
    expect(terminalButtonState(status(), false)).toBe('ready')
    expect(terminalButtonState(status(), true)).toBe('on')
  })

  it('maps the POST /sessions refusals', () => {
    expect(openFailureOf(conflict('terminal_session_limit'))).toBe('limit')
    expect(openFailureOf(conflict('terminal_flow_session_exists'))).toBe('exists')
    expect(openFailureOf(conflict('terminal_not_admin'))).toBe('not_admin')
    expect(openFailureOf(conflict('terminal_disabled'))).toBe('failed')
    expect(openFailureOf(conflict('terminal_cwd_unavailable'))).toBe('no_cwd')
    expect(openFailureOf(new Error('boom'))).toBe('failed')
  })

  it('puts only the one-time ticket in the WebSocket address, ws/wss after the API base', () => {
    expect(terminalSocketUrl('a b', 'http://127.0.0.1:8088/flowgate', 'http://127.0.0.1:3001/app/'))
      .toBe('ws://127.0.0.1:8088/flowgate/api/v1/terminal/ws?ticket=a%20b')
    expect(terminalSocketUrl('t', 'https://fg.example/flowgate/', 'https://fg.example/app/'))
      .toBe('wss://fg.example/flowgate/api/v1/terminal/ws?ticket=t')
    expect(terminalSocketUrl('t', '/flowgate', 'https://fg.example/app/')).toBe('wss://fg.example/flowgate/api/v1/terminal/ws?ticket=t')
  })

  it('reads the server frames and writes the screen frames', () => {
    expect(parseServerMessage('{"type":"output","data":"안녕\\r\\n"}')).toEqual({ type: 'output', data: '안녕\r\n' })
    expect(parseServerMessage('{"type":"busy","value":true}')).toEqual({ type: 'busy', value: true })
    expect(parseServerMessage('{"type":"card_running","value":false}')).toEqual({ type: 'card_running', value: false })
    expect(parseServerMessage('{"type":"exit","reason":"idle_timeout","code":null}')).toEqual({ type: 'exit', reason: 'idle_timeout', code: null })
    expect(parseServerMessage('{"type":"exit","reason":"weird","code":1}')).toEqual({ type: 'exit', reason: 'error', code: 1 })
    expect(parseServerMessage('{"type":"exit","reason":"error","code":null,"message":"Run `pip install -r server/requirements.txt`"}'))
      .toEqual({ type: 'exit', reason: 'error', code: null, message: 'Run `pip install -r server/requirements.txt`' })
    expect(parseServerMessage('not json')).toBeNull()
    expect(parseServerMessage('{"type":"busy","value":"yes"}')).toBeNull()
    expect(JSON.parse(inputFrame('ㅎ'))).toEqual({ type: 'input', data: 'ㅎ' })
    expect(JSON.parse(resizeFrame(120.7, 0))).toEqual({ type: 'resize', cols: 120, rows: 1 })
  })
})
