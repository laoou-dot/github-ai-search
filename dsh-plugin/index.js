// dsh-plugin-github-repo-scout — Host 半侧
// 为左侧栏「GitHub 选型」面板提供本机接口：检查环境 + 调用 scout.py 检索打分
import { spawn } from 'node:child_process'
import { existsSync, readFileSync } from 'node:fs'
import path from 'node:path'
import os from 'node:os'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const SCRIPT = path.join(HERE, 'scripts', 'scout.py')
const BASE = '/dsh-github-repo-scout'
const RUN_TIMEOUT_MS = 300000

export const name = 'dsh-plugin-github-repo-scout'
export const inject = []

function pythonCandidates() {
  const out = []
  if (process.env.DSH_SCOUT_PYTHON) out.push(process.env.DSH_SCOUT_PYTHON)
  out.push('python', 'python3', 'py')
  return [...new Set(out)]
}

function runProcess(bin, args, timeoutMs) {
  return new Promise((resolve, reject) => {
    let child
    try {
      child = spawn(bin, args, {
        cwd: os.homedir(),
        windowsHide: true,
        env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
      })
    } catch (err) {
      reject(err)
      return
    }
    let stdout = ''
    let stderr = ''
    let done = false
    const timer = setTimeout(() => {
      if (done) return
      done = true
      try { child.kill() } catch {}
      reject(new Error('运行超时（超过 ' + Math.round(timeoutMs / 1000) + ' 秒）'))
    }, timeoutMs)
    child.stdout.on('data', (d) => { stdout += d.toString('utf8') })
    child.stderr.on('data', (d) => { stderr += d.toString('utf8') })
    child.on('error', (err) => {
      if (done) return
      done = true
      clearTimeout(timer)
      reject(err)
    })
    child.on('close', (code) => {
      if (done) return
      done = true
      clearTimeout(timer)
      resolve({ code, stdout, stderr })
    })
  })
}

async function runWithAnyPython(args, timeoutMs) {
  let lastErr = null
  for (const bin of pythonCandidates()) {
    try {
      return await runProcess(bin, args, timeoutMs)
    } catch (err) {
      if (err && err.code === 'ENOENT') {
        lastErr = err
        continue
      }
      throw err
    }
  }
  throw lastErr || new Error('未找到 Python（python / python3 / py），请先安装 Python 3')
}

function envFileKeys() {
  const names = new Set()
  const files = [path.join(os.homedir(), '.github-scout.env')]
  for (const f of files) {
    if (!existsSync(f)) continue
    try {
      for (const line of readFileSync(f, 'utf8').split(/\r?\n/)) {
        const m = /^([A-Z][A-Z0-9_]*)\s*=\s*(.+)$/.exec(line.trim())
        if (m && m[2].trim() && !/^(your|xxx|<)/i.test(m[2].trim())) names.add(m[1])
      }
    } catch {}
  }
  return names
}

function envFlags() {
  const extra = envFileKeys()
  const has = (k) => Boolean(process.env[k]) || extra.has(k)
  return {
    deepseekKey: has('DEEPSEEK_API_KEY'),
    githubToken: has('GITHUB_TOKEN'),
  }
}

async function detectPython() {
  for (const bin of pythonCandidates()) {
    try {
      const r = await runProcess(bin, ['-c', 'import sys;print(sys.version.split()[0])'], 8000)
      if (r.code === 0 && r.stdout.trim()) {
        return { bin, version: r.stdout.trim().split(/\r?\n/).pop() }
      }
    } catch {}
  }
  return null
}

function sendJson(res, status, payload) {
  const body = JSON.stringify(payload)
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
  })
  res.end(body)
}

function readJson(req, limit = 64 * 1024) {
  return new Promise((resolve, reject) => {
    const chunks = []
    let size = 0
    req.on('data', (c) => {
      size += c.length
      if (size > limit) {
        reject(new Error('请求体过大'))
        try { req.destroy() } catch {}
        return
      }
      chunks.push(c)
    })
    req.on('end', () => {
      if (!chunks.length) return resolve({})
      try {
        resolve(JSON.parse(Buffer.concat(chunks).toString('utf8')))
      } catch {
        reject(new Error('请求体不是合法 JSON'))
      }
    })
    req.on('error', reject)
  })
}

function parseResult(stdout) {
  const text = String(stdout || '').trim()
  if (!text) return null
  try {
    return JSON.parse(text)
  } catch {}
  const start = text.indexOf('{')
  const end = text.lastIndexOf('}')
  if (start >= 0 && end > start) {
    try {
      return JSON.parse(text.slice(start, end + 1))
    } catch {}
  }
  return null
}

async function onStatus(_req, res) {
  try {
    const py = await detectPython()
    const flags = envFlags()
    const skillPath = path.join(os.homedir(), '.dsh', 'skills', 'github-repo-scout', 'SKILL.md')
    sendJson(res, 200, {
      ok: true,
      plugin: 'dsh-plugin-github-repo-scout',
      version: '0.1.0',
      scriptReady: existsSync(SCRIPT),
      python: py ? py.version : null,
      pythonBin: py ? py.bin : null,
      deepseekKey: flags.deepseekKey,
      githubToken: flags.githubToken,
      skillInstalled: existsSync(skillPath),
    })
  } catch (err) {
    sendJson(res, 200, { ok: false, error: String((err && err.message) || err) })
  }
}

async function onRun(req, res) {
  if (req.method !== 'POST') {
    sendJson(res, 405, { ok: false, error: '只支持 POST' })
    return
  }
  try {
    if (!existsSync(SCRIPT)) {
      sendJson(res, 500, { ok: false, error: '插件缺少 scripts/scout.py，请重新安装插件' })
      return
    }
    const body = await readJson(req)
    const query = String(body.query || '').trim().slice(0, 500)
    if (!query) {
      sendJson(res, 400, { ok: false, error: '请先输入需求描述' })
      return
    }
    const lang = String(body.lang || '').trim().slice(0, 30)
    const top = Math.max(1, Math.min(6, Number(body.top) || 4))
    const runs = Math.max(1, Math.min(3, Number(body.runs) || 1))
    const recent = Math.max(0, Math.min(3650, Number(body.recent) || 0))

    const args = [SCRIPT, query, '--top', String(top), '--runs', String(runs)]
    if (lang) args.push('--lang', lang)
    if (recent > 0) args.push('--recent', String(recent))
    if (body.noCache) args.push('--no-cache')

    const started = Date.now()
    const r = await runWithAnyPython(args, RUN_TIMEOUT_MS)
    const data = parseResult(r.stdout)
    if (data) {
      sendJson(res, 200, { ...data, elapsed_ms: Date.now() - started })
      return
    }
    const tail = (r.stderr || r.stdout || '').trim().slice(-800)
    sendJson(res, 500, {
      ok: false,
      error: 'scout.py 没有返回可解析的结果（退出码 ' + r.code + '）' + (tail ? '：' + tail : ''),
    })
  } catch (err) {
    sendJson(res, 500, { ok: false, error: String((err && err.message) || err) })
  }
}

export function apply(ctx) {
  const webServer = (typeof ctx.get === 'function' && ctx.get('webServer')) || ctx.webServer
  if (!webServer || typeof webServer.register !== 'function') {
    return
  }
  const register = (pathName, handler, label) => {
    const options = { kind: 'exact', path: pathName, handler }
    if (typeof ctx.effect === 'function') {
      ctx.effect(() => webServer.register(options), label)
    } else {
      webServer.register(options)
    }
  }
  register(`${BASE}/status`, onStatus, 'github-repo-scout: status route')
  register(`${BASE}/run`, onRun, 'github-repo-scout: run route')
}
