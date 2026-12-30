// Builds the help site: every language folder of manual/ (a folder with a toc.json) into manual/dist.
//
// The site is written next to dist and takes its place at the end, so a failed build leaves the previous one.
// Every address inside the site is relative: it works at the root of a web server and below any path.
// It also works without a web server, opened as files: a link to a page names its index.html.
import { copyFileSync, existsSync, mkdirSync, readdirSync, readFileSync, renameSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { dirname, join, posix } from 'node:path'
import { fileURLToPath } from 'node:url'
import { readPage } from './markdown.mjs'
import { createPages, relativeUrl } from './pages.mjs'

const SITE = dirname(fileURLToPath(import.meta.url))
const ROOT = dirname(SITE)
const DIST = join(ROOT, 'dist')
const NEXT = join(ROOT, '.dist-next')
const PREVIOUS = join(ROOT, '.dist-previous')
const FIRST_LANGUAGE = 'ko'
/** The names in the language menu, in its order. A new language folder needs its name here. */
const LANGUAGE_NAMES = { ko: '한국어', en: 'English', ja: '日本語' }

const readJson = (path) => JSON.parse(readFileSync(path, 'utf8'))

function write(path, content) {
  const file = join(NEXT, path)
  mkdirSync(dirname(file), { recursive: true })
  writeFileSync(file, content)
}

const writePage = (url, html) => write(`${url}index.html`, html)

/** The contents and the addresses of one language; the pages of every language link to those of the others. */
function readLanguage(language) {
  const source = join(ROOT, language)
  const toc = readJson(join(source, 'toc.json'))
  const ui = readJson(join(source, 'ui.json'))
  if (toc.language !== language) throw new Error(`${language}/toc.json is of the language "${toc.language}"`)

  const searchUrl = `${language}/search/`
  const pages = toc.sections.flatMap((section) => section.pages.map((page) => Object.assign(page, { section })))
  const urls = [searchUrl, toc.home.url, ...pages.map(({ url }) => url)]
  for (const url of urls) {
    if (!/^[a-z0-9-]+\/([a-z0-9-]+\/)*$/.test(url) || !url.startsWith(`${language}/`)) throw new Error(`unusable address: ${url}`)
  }
  if (new Set(urls).size !== urls.length) throw new Error(`${language}/toc.json gives one address to two pages`)
  return { language, name: LANGUAGE_NAMES[language], homeUrl: toc.home.url, source, toc, ui, searchUrl, pages, urls }
}

function buildLanguage({ language, source, toc, ui, searchUrl, pages, urls }, languages, version) {
  const counts = { pictures: 0, missing: 0 }
  const urlOfFile = new Map([toc.home, ...pages].map(({ file, url }) => [file, url]))

  const read = ({ file, url }) => {
    const resolvePage = (href) => {
      const target = posix.join(posix.dirname(file), href)
      if (!urlOfFile.has(target)) throw new Error(`link to a page that is not in toc.json: ${href}`)
      return urlOfFile.get(target)
    }
    const resolveLink = (href) => {
      if (/^(https?:|mailto:|#)/.test(href)) return href
      const [path, anchor] = href.split('#')
      return relativeUrl(url, resolvePage(path)) + (anchor ? `#${anchor}` : '')
    }
    const placeFigure = (name) => {
      const picture = `${language}/images/${name}.png`
      counts.pictures += 1
      if (!existsSync(join(ROOT, picture))) {
        counts.missing += 1
        return null
      }
      mkdirSync(join(NEXT, language, 'images'), { recursive: true })
      copyFileSync(join(ROOT, picture), join(NEXT, picture))
      return relativeUrl(url, picture)
    }
    try {
      const content = readPage(readFileSync(join(source, file), 'utf8'), { words: ui.manuscript, resolveLink, placeFigure })
      return Object.assign(content, { resolvePage })
    } catch (error) {
      throw new Error(`${language}/${file}: ${error.message}`)
    }
  }

  const { manuscriptPage, homePage, searchPage } = createPages({ toc, ui, version, searchUrl, languages })
  const entries = []
  const steps = new Map()
  for (const page of pages) {
    const content = read(page)
    try {
      writePage(page.url, manuscriptPage(page, content))
    } catch (error) {
      throw new Error(`${language}/${page.file}: ${error.message}`)
    }
    steps.set(page.url, content.sections.flatMap(({ step }) => (step ? [step.name] : [])))

    const url = relativeUrl(searchUrl, page.url)
    const place = page.section.pages.length > 1 ? `${page.section.title} › ${page.title}` : page.title
    entries.push([page.title, page.section.title, url, content.searchLines(content.intro)])
    for (const { id, title, tokens } of content.sections) entries.push([title, place, `${url}#${id}`, content.searchLines(tokens)])
  }
  writePage(toc.home.url, homePage(read(toc.home), (url) => steps.get(url) ?? []))

  const dataUrl = `${searchUrl}data.js`
  const text = { resultCount: ui.resultCount, noResults: ui.noResults }
  write(dataUrl, `window.MANUAL_SEARCH = ${JSON.stringify({ text, entries })}\n`)
  writePage(searchUrl, searchPage(dataUrl))
  console.log(`Help site (${language}): ${urls.length} pages, ${entries.length} search entries, ${
    counts.pictures} pictures (${counts.missing} still to take)`)
}

/** Every address in the pages leads to a file of the site, and to a heading that is there; nothing is loaded from elsewhere. */
function checkSite() {
  const files = readdirSync(NEXT, { recursive: true }).map((file) => file.replaceAll('\\', '/'))
    .filter((file) => statSync(join(NEXT, file)).isFile())
  const htmlOf = new Map(files.filter((file) => file.endsWith('.html')).map((file) => [file, readFileSync(join(NEXT, file), 'utf8')]))
  const errors = []
  for (const [file, html] of htmlOf) {
    for (const [, tag, address] of html.matchAll(/<([a-z]+)\b[^>]*? (?:href|src|action)="([^"]*)"/g)) {
      if (/^(https?|mailto):/.test(address) && tag === 'a') continue
      const [path, anchor] = address.split('#')
      const target = path ? posix.join(posix.dirname(file), path) : file
      if (/^[a-z]+:|^\//.test(address) || !files.includes(target)) errors.push(`${file}: ${address}`)
      else if (anchor && !htmlOf.get(target)?.includes(` id="${anchor}"`)) errors.push(`${file}: no heading ${address}`)
    }
  }
  for (const file of files.filter((name) => name.endsWith('.css'))) {
    if (/url\(|@import/.test(readFileSync(join(NEXT, file), 'utf8'))) errors.push(`${file}: loads another file`)
  }
  if (errors.length) throw new Error(`broken addresses:\n  ${errors.join('\n  ')}`)
}

function replaceDist() {
  rmSync(PREVIOUS, { recursive: true, force: true })
  if (existsSync(DIST)) renameSync(DIST, PREVIOUS)
  try {
    renameSync(NEXT, DIST)
  } catch (error) {
    if (existsSync(PREVIOUS)) renameSync(PREVIOUS, DIST)
    throw error
  }
  rmSync(PREVIOUS, { recursive: true, force: true })
}

function build() {
  // A build that was stopped between the two renames left the site under its other name.
  if (!existsSync(DIST) && existsSync(PREVIOUS)) renameSync(PREVIOUS, DIST)
  rmSync(NEXT, { recursive: true, force: true })

  const { version } = readJson(join(ROOT, 'package.json'))
  const folders = readdirSync(ROOT).filter((name) => existsSync(join(ROOT, name, 'toc.json')))
  if (!folders.includes(FIRST_LANGUAGE)) throw new Error(`the folder ${FIRST_LANGUAGE}/ with its toc.json is missing`)

  const unnamed = folders.filter((name) => !Object.hasOwn(LANGUAGE_NAMES, name))
  if (unnamed.length) throw new Error(`no name for the language menu: ${unnamed.join(', ')}`)

  const languages = Object.keys(LANGUAGE_NAMES).filter((name) => folders.includes(name)).map(readLanguage)
  for (const language of languages) buildLanguage(language, languages, version)
  for (const name of ['site.css', 'site.js']) write(`assets/${name}`, readFileSync(join(SITE, 'assets', name)))
  write('index.html', `<!doctype html>
<html lang="${FIRST_LANGUAGE}">
<head>
<meta charset="utf-8">
<meta http-equiv="refresh" content="0; url=${FIRST_LANGUAGE}/index.html">
<title>FlowGate</title>
</head>
<body><a href="${FIRST_LANGUAGE}/index.html">FlowGate</a></body>
</html>
`)
  checkSite()
  replaceDist()
  console.log('Help site built into manual/dist')
}

try {
  build()
} catch (error) {
  rmSync(NEXT, { recursive: true, force: true })
  console.error(`Help site build failed: ${error.message}`)
  process.exitCode = 1
}
