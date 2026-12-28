import { describe, expect, it } from 'vitest'
import { createMarkdownRenderer } from '@/core/markdown/markdownRenderer'

const render = createMarkdownRenderer({ copyLabel: () => 'copy', safe: true })
const line = (source: string): string => render(source).trim()

describe('bold text beside Korean, Chinese and Japanese letters', () => {
  it('is bold when it ends with a mark and a letter follows directly', () => {
    expect(line('아래의 **[이번만 허용]**을 눌러 주세요.')).toBe('<p>아래의 <strong>[이번만 허용]</strong>을 눌러 주세요.</p>')
    expect(line('**「강」**은 막고 **「중」**은 묻습니다.')).toBe('<p><strong>「강」</strong>은 막고 <strong>「중」</strong>은 묻습니다.</p>')
    expect(line('**重要：**次の手順')).toBe('<p><strong>重要：</strong>次の手順</p>')
  })

  it('is bold when it starts with a mark right after a letter', () => {
    expect(line('설정은**「강」** 입니다')).toBe('<p>설정은<strong>「강」</strong> 입니다</p>')
    expect(line('설정은**「강」**입니다')).toBe('<p>설정은<strong>「강」</strong>입니다</p>')
  })

  it('keeps the code and the link inside it', () => {
    expect(line('**`a**b`**를')).toBe('<p><strong><code>a**b</code></strong>를</p>')
    expect(line('**[문서](https://e.x/)**를')).toBe(
      '<p><strong><a href="https://e.x/" target="_blank" rel="noopener noreferrer">문서</a></strong>를</p>',
    )
  })

  it('leaves every other use of asterisks to the usual rule', () => {
    expect(line('**이번만 허용**을')).toBe('<p><strong>이번만 허용</strong>을</p>')
    expect(line('**[Save]**s')).toBe('<p>**[Save]**s</p>')
    expect(line('** 「강」**은')).toBe('<p>** 「강」**은</p>')
    expect(line('\\*\\*「강」\\*\\*은')).toBe('<p>**「강」**은</p>')
    expect(line('`**「강」**은`')).toBe('<p><code>**「강」**은</code></p>')
  })
})
