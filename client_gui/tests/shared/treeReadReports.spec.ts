import { describe, expect, it, vi } from 'vitest'
import { flushTreeReports, readTreeReports, reportTreeFailure, type TreeReport } from '@shared/treeReadReports'

const sender = () => vi.fn(async (_report: TreeReport) => ({}))
const row = (status: TreeReport['status'], id = 'tree-12345678'): TreeReport => ({
  id, status, project_id: 'project', screen: 'full_tree', elapsed_ms: 10, occurred_at: new Date().toISOString(), request_id: 'request-123',
})

describe('tree failure reports', () => {
  it.each(['no_response', 504] as const)('keeps %s until success then removes it', async (status) => {
    const send = sender()
    await reportTreeFailure('alice', row(status), send)
    expect(send).not.toHaveBeenCalled()
    expect(readTreeReports('bob')).toEqual([])
    await flushTreeReports('alice', send)
    expect(send).toHaveBeenCalledTimes(1)
    expect(readTreeReports('alice')).toEqual([])
  })

  it('sends 500 immediately', async () => {
    const send = sender()
    const report = row(500)
    await reportTreeFailure('alice', report, send)
    expect(send).toHaveBeenCalledWith(report)
    expect(readTreeReports('alice')).toEqual([])
  })

  it('bounds storage and stores only the schema', async () => {
    const send = sender()
    for (let i = 0; i < 55; i++) {
      const leaky = { ...row(504, `tree-12345678:${i}`), url: '?token=secret', headers: { Authorization: 'Bearer secret' } } as TreeReport
      await reportTreeFailure('alice', leaky, send)
    }
    expect(readTreeReports('alice')).toHaveLength(50)
    expect(JSON.stringify(readTreeReports('alice'))).not.toContain('secret')
    expect(readTreeReports('alice')[0]?.id).toBe('tree-12345678:5')
  })

  it('failed delivery stays queued without recursion', async () => {
    const send = vi.fn(async (_report: TreeReport) => { throw new Error('offline') })
    await reportTreeFailure('alice', row(504), send)
    await flushTreeReports('alice', send)
    expect(send).toHaveBeenCalledTimes(1)
    expect(readTreeReports('alice')).toHaveLength(1)
  })
})
