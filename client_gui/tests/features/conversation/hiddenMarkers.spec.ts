import { describe, expect, it } from 'vitest'
import { stripHiddenMarkers } from '@/features/conversation/hiddenMarkers'
import TimelineMessage from '@/features/conversation/TimelineMessage.vue'
import { mountApp } from '@testkit/mount/mountApp'

const MARKER = '<!-- fg: card-placement-done -->'

describe('hidden comments of an AI answer', () => {
  it('takes a comment out on a line of its own, at the end of a line and still being written', () => {
    expect(stripHiddenMarkers(`Placed.\n\n${MARKER}`)).toBe('Placed.')
    expect(stripHiddenMarkers(`Placed. ${MARKER}`)).toBe('Placed.')
    expect(stripHiddenMarkers(`One\n${MARKER}\nTwo`)).toBe('One\nTwo')
    expect(stripHiddenMarkers(`Placed.\n${MARKER} <!-- done -->\n`)).toBe('Placed.')
    expect(stripHiddenMarkers('Placed.\n<!-- fg: card-pl')).toBe('Placed.')
  })

  it('keeps a comment the answer is about: quoted as code, in a code fence, in the middle of a line', () => {
    for (const body of [
      `The answer ended with \`${MARKER}\``,
      `\`\`\`html\n${MARKER}\n\`\`\``,
      `~~~~\n~~~\n${MARKER}\n~~~~`,
      `Before ${MARKER} after`,
      'No comment here  ',
    ]) expect(stripHiddenMarkers(body)).toBe(body)
  })

  it('takes a comment out again after a code fence closed', () => {
    expect(stripHiddenMarkers(`\`\`\`\n${MARKER}\n\`\`\`\nDone.\n${MARKER}`)).toBe(`\`\`\`\n${MARKER}\n\`\`\`\nDone.`)
  })

  it('is never shown in the message', async () => {
    const { wrapper } = await mountApp(TimelineMessage, {
      props: {
        turn: { seq: 2, speaker: 'ai', body: `Placed one card.\n\n${MARKER}`, createdAt: '2026-12-06T09:00:00Z', displayName: 'Claude' },
        pending: false,
        failed: false,
      },
    })
    expect(wrapper.text()).toContain('Placed one card.')
    expect(wrapper.text()).not.toContain('card-placement-done')
  })
})
