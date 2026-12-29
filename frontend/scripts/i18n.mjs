#!/usr/bin/env node
/**
 * 多语言词条生成与一致性校验脚本（简中 zh-CN / English en-US / Tiếng Việt vi-VN）。
 *
 * 用法：
 *   node scripts/i18n.mjs --generate   从 scripts/messages.source.json 生成语言包和 index.html 默认标题
 *   node scripts/i18n.mjs --check      校验词条完整度、占位符一致性和目标文件是否最新（CI 调用）
 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const ROOT = path.resolve(__dirname, '..')
const SOURCE_FILE = path.join(__dirname, 'messages.source.json')
const LOCALES_DIR = path.join(ROOT, 'src', 'i18n', 'locales')
const LOCALES = ['zh-CN', 'en-US', 'vi-VN']

function placeholdersOf(text) {
  return [...String(text).matchAll(/\{([a-zA-Z0-9_]+)\}/g)].map(m => m[1]).sort().join(',')
}

function buildExpected(source) {
  const keys = Object.keys(source).sort()
  const errors = []
  const byLocale = Object.fromEntries(LOCALES.map(l => [l, {}]))

  for (const key of keys) {
    const entry = source[key]
    if (!entry || typeof entry !== 'object') {
      errors.push(`词条 ${key} 必须是对象`)
      continue
    }
    const basePh = placeholdersOf(entry['zh-CN'] ?? '')
    for (const loc of LOCALES) {
      const val = entry[loc]
      if (typeof val !== 'string' || !val.trim()) {
        errors.push(`词条 ${key} 缺少 ${loc} 翻译或为空`)
      } else {
        const ph = placeholdersOf(val)
        if (ph !== basePh) {
          errors.push(`词条 ${key} 在 ${loc} 的占位符 (${ph}) 与 zh-CN (${basePh}) 不一致`)
        }
        byLocale[loc][key] = val
      }
    }
  }
  return { byLocale, errors, keyCount: keys.length }
}

const mode = process.argv.includes('--generate') ? 'generate' : 'check'
const source = JSON.parse(fs.readFileSync(SOURCE_FILE, 'utf8'))
const { byLocale, errors, keyCount } = buildExpected(source)

if (errors.length) {
  console.error('[FAIL] 多语言词条源表校验失败：')
  for (const e of errors) console.error('  -', e)
  process.exit(1)
}

fs.mkdirSync(LOCALES_DIR, { recursive: true })

// Vue 启动前，浏览器先显示默认语言的应用名。
const entryPath = path.join(ROOT, 'index.html')
const entry = fs.readFileSync(entryPath, 'utf8')
const title = byLocale['zh-CN']['app.brand'].replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
const titleTag = `<title>${title}</title>`

if (mode === 'generate') {
  if (!entry.includes(titleTag)) {
    if (!/<title>[^<]*<\/title>/.test(entry)) throw new Error('index.html 缺少 <title> 标签')
    fs.writeFileSync(entryPath, entry.replace(/<title>[^<]*<\/title>/, () => titleTag), 'utf8')
  }
  for (const loc of LOCALES) {
    const outPath = path.join(LOCALES_DIR, `${loc}.json`)
    fs.writeFileSync(outPath, JSON.stringify(byLocale[loc], null, 2) + '\n', 'utf8')
  }
  console.log(`[OK] 已生成 ${LOCALES.length} 份语言包（每份 ${keyCount} 条词条）：${LOCALES.join(', ')}`)
  process.exit(0)
}

const diffs = []
if (!entry.includes(titleTag)) diffs.push('index.html 标题与 app.brand 不一致，请运行 npm run i18n:gen')
for (const loc of LOCALES) {
  const outPath = path.join(LOCALES_DIR, `${loc}.json`)
  const expected = JSON.stringify(byLocale[loc], null, 2) + '\n'
  if (!fs.existsSync(outPath)) {
    diffs.push(`缺少生成的语言包文件：${path.relative(ROOT, outPath)}`)
    continue
  }
  const actual = fs.readFileSync(outPath, 'utf8').replace(/\r\n/g, '\n')
  if (actual !== expected) {
    diffs.push(`语言包与源表不一致：${path.relative(ROOT, outPath)}（请运行 npm run i18n:gen 重新生成）`)
  }
}

if (diffs.length) {
  console.error('[FAIL] 前端多语言一致性检查失败：')
  for (const d of diffs) console.error('  -', d)
  process.exit(1)
}

console.log(`[OK] 前端多语言检查通过：${LOCALES.join(' / ')} 共 ${keyCount} 条词条完全一致`)
