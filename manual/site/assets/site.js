// What the help site does in the browser: the contents menu on a small screen, the place in the page and the search.
(() => {
  const SMALL_SCREEN = 760

  const contents = document.querySelector('.nav')
  const showCurrentPage = () => {
    const current = contents?.querySelector('[aria-current]')
    if (current) contents.scrollTop = current.offsetTop - contents.clientHeight / 2
  }
  showCurrentPage()

  const menuButton = document.querySelector('.mb')
  if (menuButton) {
    const toggleMenu = (open) => {
      document.body.classList.toggle('open', open)
      menuButton.setAttribute('aria-expanded', String(open))
      if (open) showCurrentPage()
    }
    menuButton.addEventListener('click', () => toggleMenu(!document.body.classList.contains('open')))
    addEventListener('keydown', (event) => { if (event.key === 'Escape') toggleMenu(false) })
  }

  // The language menu opens and closes by itself; it also closes on a click anywhere else, on Escape and when the focus leaves.
  const languageMenu = document.querySelector('.lg')
  if (languageMenu) {
    addEventListener('click', (event) => { if (!event.target.closest('.lg summary')) languageMenu.open = false })
    addEventListener('keydown', (event) => {
      if (event.key !== 'Escape' || !languageMenu.open) return
      languageMenu.open = false
      languageMenu.querySelector('summary').focus()
    })
    languageMenu.addEventListener('focusout', ({ relatedTarget }) => {
      if (relatedTarget && !languageMenu.contains(relatedTarget)) languageMenu.open = false
    })
  }

  // On a small screen the search box of the header is only an icon; it opens the search page.
  const headerSearch = document.querySelector('.hs')
  headerSearch?.addEventListener('click', () => {
    if (innerWidth <= SMALL_SCREEN) location.href = headerSearch.action
  })

  const headings = [...document.querySelectorAll('article h2')]
  const headingLinks = [...document.querySelectorAll('.toc a')]
  if (headingLinks.length) {
    const markHeading = () => {
      const passed = headings.filter((heading) => heading.getBoundingClientRect().top < 140).length
      headingLinks.forEach((link, index) => link.classList.toggle('on', index === Math.max(passed - 1, 0)))
    }
    addEventListener('scroll', markHeading, { passive: true })
    markHeading()
  }

  const data = window.MANUAL_SEARCH
  if (!data) return

  const input = document.getElementById('q')
  const results = document.getElementById('results')
  const ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }
  const escapeHtml = (text) => text.replace(/[&<>"]/g, (char) => ESCAPES[char])
  const entries = data.entries.map(([title, place, url, lines]) => ({
    title, place, url, lines,
    lower: { title: title.toLowerCase(), place: place.toLowerCase(), lines: lines.map((line) => line.toLowerCase()) },
  }))
  const countWords = (text, words) => words.filter((word) => text.includes(word)).length

  /** Highlights the words; the marks are put in before escaping, as characters no text contains. */
  const highlight = (text, words) => {
    if (!words.length) return escapeHtml(text)
    const pattern = new RegExp(words.map((word) => word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|'), 'gi')
    return escapeHtml(text.replace(pattern, (found) => `\u0001${found}\u0002`))
      .replace(/\u0001/g, '<mark>').replace(/\u0002/g, '</mark>')
  }

  /** The line with the most words, cut to the part around the first of them. */
  const excerpt = ({ lines, lower }, words) => {
    if (!lines.length) return ''
    const counts = lower.lines.map((line) => countWords(line, words))
    const best = counts.indexOf(Math.max(...counts))
    const places = words.map((word) => lower.lines[best].indexOf(word)).filter((place) => place >= 0)
    const first = places.length ? Math.min(...places) : 0
    const from = first < 60 ? 0 : first - 40
    const line = lines[best]
    return `${from ? '…' : ''}${line.slice(from, from + 160)}${line.length > from + 160 ? '…' : ''}`
  }

  /** 0: every word is in the title, 1: in the title or its place, 2: anywhere, -1: some word is missing. */
  const rank = ({ lower }, words) => {
    const texts = [lower.title, `${lower.title}\n${lower.place}`, `${lower.title}\n${lower.place}\n${lower.lines.join('\n')}`]
    return texts.findIndex((text) => countWords(text, words) === words.length)
  }

  const search = () => {
    const query = input.value.trim()
    const words = query.toLowerCase().split(/\s+/).filter(Boolean)
    if (!words.length) {
      results.innerHTML = ''
      return
    }
    const found = entries.map((entry) => ({ entry, rank: rank(entry, words) })).filter((hit) => hit.rank >= 0)
      .sort((a, b) => a.rank - b.rank)
    results.innerHTML = found.length
      ? `<p class="cnt">${escapeHtml(data.text.resultCount.replace('{count}', () => found.length))}</p>${found.map(({ entry }) =>
        `<div class="rs"><small>${highlight(entry.place, words)}</small><a href="${escapeHtml(entry.url)}">${
          highlight(entry.title, words)}</a><p>${highlight(excerpt(entry, words), words)}</p></div>`).join('')}`
      : `<p class="none">${escapeHtml(data.text.noResults.replace('{query}', () => query))}</p>`
  }
  input.value = new URLSearchParams(location.search).get('q') ?? ''
  headerSearch.querySelector('input').value = input.value
  input.addEventListener('input', search)
  search()
})()
