// dsh-plugin-github-repo-scout — 浏览器半侧
// 左侧栏「GitHub 选型」入口 + 中央面板：输入需求 -> 调用 Host 运行 scout.py -> 展示评分卡片
window.__ModuleLoader__.load({
  id: 'dsh-plugin-github-repo-scout',
  factory: function (require) {
    var module = { exports: {} }
    var exports = module.exports
    Object.defineProperty(exports, Symbol.toStringTag, { value: 'Module' })

    var React = require('react')
    var h = React.createElement
    var useState = React.useState
    var useEffect = React.useEffect
    var useRef = React.useRef

    var ID = 'dsh-plugin-github-repo-scout'
    var API = '/dsh-github-repo-scout'
    var STORE_KEY = 'dsh-github-repo-scout:last'

    var CSS = [
      '.__grs_root{box-sizing:border-box;padding:18px 22px 32px;max-width:980px;margin:0 auto;color:var(--dsw-alias-label-primary,#e6e8ec);font-size:13px;line-height:1.6}',
      '.__grs_head{display:flex;align-items:flex-start;justify-content:space-between;gap:16px;margin-bottom:14px}',
      '.__grs_title{font-size:19px;font-weight:650;letter-spacing:.2px}',
      '.__grs_sub{margin-top:3px;font-size:12px;color:var(--dsw-alias-label-secondary,#9aa4b2)}',
      '.__grs_status{flex:none;display:flex;flex-wrap:wrap;justify-content:flex-end;gap:6px;max-width:340px}',
      '.__grs_chip{font-size:11px;padding:2px 8px;border-radius:999px;border:1px solid var(--dsw-alias-border-l2,rgba(255,255,255,.14));color:var(--dsw-alias-label-secondary,#9aa4b2);white-space:nowrap}',
      '.__grs_chip.ok{color:#3fb950;border-color:rgba(63,185,80,.4)}',
      '.__grs_chip.bad{color:#f85149;border-color:rgba(248,81,73,.45)}',
      '.__grs_form{border:1px solid var(--dsw-alias-border-l2,rgba(255,255,255,.14));background:var(--dsw-alias-bg-layer-2,rgba(255,255,255,.04));border-radius:12px;padding:12px 14px}',
      '.__grs_textarea{width:100%;box-sizing:border-box;min-height:72px;resize:vertical;border:none;outline:none;background:transparent;color:inherit;font:inherit;font-size:13.5px;line-height:1.6}',
      '.__grs_textarea::placeholder{color:var(--dsw-alias-label-tertiary,#7d8794)}',
      '.__grs_opts{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:8px;padding-top:10px;border-top:1px dashed var(--dsw-alias-border-l2,rgba(255,255,255,.12))}',
      '.__grs_opt{display:flex;align-items:center;gap:5px;font-size:12px;color:var(--dsw-alias-label-secondary,#9aa4b2)}',
      '.__grs_opt select{background:var(--dsw-alias-bg-layer-3,rgba(255,255,255,.06));color:inherit;border:1px solid var(--dsw-alias-border-l2,rgba(255,255,255,.14));border-radius:7px;padding:3px 6px;font-size:12px;outline:none}',
      '.__grs_check{display:flex;align-items:center;gap:4px;font-size:12px;color:var(--dsw-alias-label-secondary,#9aa4b2);cursor:pointer}',
      '.__grs_btn{margin-left:auto;padding:6px 16px;border-radius:8px;border:none;cursor:pointer;font-size:12.5px;font-weight:600;background:var(--dsw-alias-state-business-primary,#3b82f6);color:#fff}',
      '.__grs_btn:disabled{opacity:.55;cursor:default}',
      '.__grs_examples{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}',
      '.__grs_ex{padding:4px 10px;border-radius:999px;border:1px solid var(--dsw-alias-border-l2,rgba(255,255,255,.14));background:transparent;color:var(--dsw-alias-label-secondary,#9aa4b2);font-size:12px;cursor:pointer}',
      '.__grs_ex:hover{color:var(--dsw-alias-label-primary,#e6e8ec);border-color:var(--dsw-alias-state-business-primary,#3b82f6)}',
      '.__grs_err{margin-top:12px;padding:10px 12px;border-radius:10px;border:1px solid rgba(248,81,73,.45);background:rgba(248,81,73,.1);color:#f85149;font-size:12.5px;white-space:pre-wrap;word-break:break-word}',
      '.__grs_loading{margin-top:14px;padding:14px 16px;border-radius:10px;border:1px solid var(--dsw-alias-border-l2,rgba(255,255,255,.14));color:var(--dsw-alias-label-secondary,#9aa4b2);font-size:12.5px}',
      '.__grs_summary{margin-top:14px;padding:12px 14px;border-radius:12px;border:1px solid var(--dsw-alias-border-l2,rgba(255,255,255,.14));background:var(--dsw-alias-bg-layer-2,rgba(255,255,255,.04))}',
      '.__grs_summary b{color:var(--dsw-alias-label-primary,#e6e8ec)}',
      '.__grs_meta{margin-top:6px;font-size:11.5px;color:var(--dsw-alias-label-tertiary,#7d8794)}',
      '.__grs_warn{margin-top:8px;font-size:12px;color:#d29922}',
      '.__grs_cards{display:flex;flex-direction:column;gap:10px;margin-top:12px}',
      '.__grs_card{border:1px solid var(--dsw-alias-border-l2,rgba(255,255,255,.14));background:var(--dsw-alias-bg-layer-2,rgba(255,255,255,.04));border-radius:12px;padding:12px 14px}',
      '.__grs_card.rec{border-color:rgba(59,130,246,.6)}',
      '.__grs_card_head{display:flex;align-items:center;gap:8px;flex-wrap:wrap}',
      '.__grs_rank{flex:none;width:22px;height:22px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:11.5px;font-weight:700;background:var(--dsw-alias-bg-layer-3,rgba(255,255,255,.08));color:var(--dsw-alias-label-secondary,#9aa4b2)}',
      '.__grs_repo{font-size:13.5px;font-weight:650;color:var(--dsw-alias-label-primary,#e6e8ec);text-decoration:none}',
      '.__grs_repo:hover{text-decoration:underline}',
      '.__grs_rec_tag{font-size:10.5px;padding:1px 7px;border-radius:999px;background:rgba(59,130,246,.18);color:#6aa9ff;border:1px solid rgba(59,130,246,.45)}',
      '.__grs_total{margin-left:auto;font-size:16px;font-weight:700;color:var(--dsw-alias-label-primary,#e6e8ec)}',
      '.__grs_total small{font-size:11px;font-weight:400;color:var(--dsw-alias-label-tertiary,#7d8794)}',
      '.__grs_meta_row{margin-top:4px;font-size:11.5px;color:var(--dsw-alias-label-tertiary,#7d8794)}',
      '.__grs_scores{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:6px 14px;margin-top:9px}',
      '.__grs_score{display:flex;flex-direction:column;gap:2px}',
      '.__grs_score_t{display:flex;justify-content:space-between;font-size:11px;color:var(--dsw-alias-label-secondary,#9aa4b2)}',
      '.__grs_bar{height:4px;border-radius:2px;background:var(--dsw-alias-bg-layer-3,rgba(255,255,255,.08));overflow:hidden}',
      '.__grs_bar i{display:block;height:100%;border-radius:2px;background:var(--dsw-alias-state-business-primary,#3b82f6)}',
      '.__grs_reason{margin-top:9px;font-size:12.5px}',
      '.__grs_list{margin:5px 0 0;padding-left:17px;font-size:12px;color:var(--dsw-alias-label-secondary,#9aa4b2)}',
      '.__grs_list li{margin:1px 0}',
      '.__grs_list.risk li{color:#e6a23c}',
      '.__grs_for{margin-top:6px;font-size:12px;color:var(--dsw-alias-label-secondary,#9aa4b2)}',
      '.__grs_run{margin-top:8px;padding:7px 9px;border-radius:8px;background:var(--dsw-alias-bg-layer-3,rgba(255,255,255,.05));font-size:11.5px;color:var(--dsw-alias-label-secondary,#9aa4b2)}',
      '.__grs_eff{font-weight:650}',
      '.__grs_eff.low{color:#3fb950}',
      '.__grs_eff.medium{color:#d29922}',
      '.__grs_eff.high{color:#f85149}',
      '.__grs_foot{margin-top:14px;font-size:11px;color:var(--dsw-alias-label-tertiary,#7d8794)}',
      '@media (max-width:720px){.__grs_root{padding:12px 12px 24px}.__grs_head{flex-direction:column}.__grs_status{justify-content:flex-start;max-width:none}.__grs_btn{margin-left:0;width:100%}}',
    ].join('\n')

    var EFFORT = { low: '低', medium: '中', high: '高', unknown: '未知' }
    var DEP = { light: '轻', medium: '中', heavy: '重', unknown: '未知' }
    var SCORE_DIMS = [
      ['fit', '需求匹配', 30],
      ['popularity', '热度口碑', 20],
      ['activity', '维护活跃', 20],
      ['learnability', '易读价值', 15],
      ['usability', '易上手', 15],
    ]
    var EXAMPLES = [
      '用 Python 写一个 MCP 服务器，帮我找参考项目',
      '想做一个本地知识库问答 RAG 系统',
      '前端想要一个好看的拖拽式看板组件',
      '需要一个轻量的 Python 定时任务调度框架',
    ]

    function Icon(props) {
      var size = (props && props.size) || 20
      return h('svg', {
        width: size, height: size, viewBox: '0 0 24 24', fill: 'none',
        stroke: 'currentColor', strokeWidth: 1.8, strokeLinecap: 'round', strokeLinejoin: 'round',
        'aria-hidden': true,
      },
        h('circle', { cx: 11, cy: 11, r: 6.5 }),
        h('path', { d: 'M20 20l-4.2-4.2' }),
        h('path', { d: 'M11 8.2l.9 1.8 2 .3-1.45 1.4.35 2-1.8-.95-1.8.95.35-2L8.1 10.3l2-.3z' })
      )
    }

    function chip(text, cls) {
      return h('span', { className: '__grs_chip ' + (cls || '') }, text)
    }

    function ScoreRow(props) {
      var c = props.candidate
      var scores = c.scores || {}
      return h('div', { className: '__grs_scores' }, SCORE_DIMS.map(function (d) {
        var key = d[0], label = d[1], max = d[2]
        var v = Number(scores[key] || 0)
        var pct = Math.max(0, Math.min(100, Math.round((v / max) * 100)))
        return h('div', { className: '__grs_score', key: key },
          h('div', { className: '__grs_score_t' }, h('span', null, label), h('span', null, v + '/' + max)),
          h('div', { className: '__grs_bar' }, h('i', { style: { width: pct + '%' } }))
        )
      }))
    }

    function RunBox(props) {
      var run = props.run || {}
      var effort = String(run.effort || '')
      if (!effort && !(run.reasons || []).length) return null
      var reasons = (run.reasons || []).slice(0, 3).join('；')
      var extra = []
      if (run.dep_weight) extra.push('依赖 ' + (DEP[run.dep_weight] || run.dep_weight) + (run.deps_count ? '（' + run.deps_count + ' 个）' : ''))
      if (run.has_examples === true) extra.push('有示例')
      if (run.has_examples === false) extra.push('未见示例')
      if (run.requires_gpu) extra.push('需要 GPU')
      if (run.requires_api_key) extra.push('需要 API Key' + ((run.api_key_hints || []).length ? '（' + run.api_key_hints.slice(0, 2).join('、') + '）' : ''))
      if ((run.external_services || []).length) extra.push('外部服务：' + run.external_services.join('、'))
      return h('div', { className: '__grs_run' },
        '上手门槛：',
        h('span', { className: '__grs_eff ' + (effort || 'unknown') }, EFFORT[effort] || effort || '未知'),
        reasons ? ' · ' + reasons : '',
        extra.length ? h('div', { style: { marginTop: '3px' } }, extra.join(' · ')) : null
      )
    }

    function Card(props) {
      var c = props.candidate
      var days = c.days_since_update
      var meta = []
      if (c.language) meta.push(c.language)
      if (c.stars) meta.push('★ ' + c.stars)
      if (days !== null && days !== undefined) meta.push(days + ' 天前更新')
      if (c.readme_flagged) meta.push('⚠ README 含可疑指令，已清洗')
      return h('div', { className: '__grs_card' + (c.recommended ? ' rec' : '') },
        h('div', { className: '__grs_card_head' },
          h('span', { className: '__grs_rank' }, String(c.rank || '')),
          h('a', { className: '__grs_repo', href: c.url || ('https://github.com/' + c.repo), target: '_blank', rel: 'noreferrer' }, c.repo),
          c.recommended ? h('span', { className: '__grs_rec_tag' }, '推荐') : null,
          h('span', { className: '__grs_total' }, String(c.total || 0), h('small', null, ' / 100'))
        ),
        meta.length ? h('div', { className: '__grs_meta_row' }, meta.join(' · ')) : null,
        h(ScoreRow, { candidate: c }),
        c.reason ? h('div', { className: '__grs_reason' }, c.reason) : null,
        (c.pros || []).length ? h('ul', { className: '__grs_list' }, c.pros.map(function (p, i) { return h('li', { key: i }, p) })) : null,
        (c.risks || []).length ? h('ul', { className: '__grs_list risk' }, c.risks.map(function (p, i) { return h('li', { key: i }, p) })) : null,
        c.best_for ? h('div', { className: '__grs_for' }, '适合：' + c.best_for) : null,
        h(RunBox, { run: c.runnability || {} })
      )
    }

    function Result(props) {
      var r = props.result
      var usage = r.usage || {}
      var st = r.stability || {}
      var warnings = r.warnings || []
      var meta = []
      if (r.cached) meta.push('命中缓存')
      if (r.elapsed_ms) meta.push((r.elapsed_ms / 1000).toFixed(1) + ' 秒')
      if (usage.total_tokens) meta.push('token ' + usage.total_tokens)
      if (st.runs && st.runs > 1) meta.push(st.runs + ' 次打分取均值，第一名一致 ' + (st.top1_agreement || '-'))
      return h('div', null,
        h('div', { className: '__grs_summary' },
          h('div', null, h('b', null, '结论：'), r.summary || ''),
          meta.length ? h('div', { className: '__grs_meta' }, meta.join(' · ')) : null,
          warnings.length ? h('div', { className: '__grs_warn' }, warnings.map(function (w, i) { return h('div', { key: i }, '· ' + w) })) : null
        ),
        h('div', { className: '__grs_cards' }, (r.candidates || []).map(function (c) { return h(Card, { candidate: c, key: c.repo }) })),
        h('div', { className: '__grs_foot' }, '由 github-repo-scout 生成：检索 → README 摘要 → 五维打分 → 上手门槛探测。评分仅基于仓库公开信息，建议点开链接人工复核。')
      )
    }

    function loadLast() {
      try {
        var raw = window.localStorage.getItem(STORE_KEY)
        if (!raw) return null
        var d = JSON.parse(raw)
        return d && d.candidates ? d : null
      } catch (e) { return null }
    }

    function saveLast(r) {
      try {
        if (r) window.localStorage.setItem(STORE_KEY, JSON.stringify(r))
        else window.localStorage.removeItem(STORE_KEY)
      } catch (e) {}
    }

    function Panel() {
      var sQuery = useState(''); var query = sQuery[0], setQuery = sQuery[1]
      var sLang = useState(''); var lang = sLang[0], setLang = sLang[1]
      var sTop = useState('4'); var top = sTop[0], setTop = sTop[1]
      var sRuns = useState('1'); var runs = sRuns[0], setRuns = sRuns[1]
      var sRecent = useState('0'); var recent = sRecent[0], setRecent = sRecent[1]
      var sNoCache = useState(false); var noCache = sNoCache[0], setNoCache = sNoCache[1]
      var sLoading = useState(false); var loading = sLoading[0], setLoading = sLoading[1]
      var sError = useState(''); var error = sError[0], setError = sError[1]
      var sResult = useState(loadLast); var result = sResult[0], setResult = sResult[1]
      var sStatus = useState(null); var status = sStatus[0], setStatus = sStatus[1]
      var sElapsed = useState(0); var elapsed = sElapsed[0], setElapsed = sElapsed[1]
      var startRef = useRef(0)

      useEffect(function () {
        var alive = true
        fetch(API + '/status')
          .then(function (r) { return r.json() })
          .then(function (d) { if (alive) setStatus(d) })
          .catch(function (e) { if (alive) setStatus({ ok: false, error: String(e) }) })
        return function () { alive = false }
      }, [])

      useEffect(function () {
        if (!loading) return undefined
        var t = setInterval(function () { setElapsed(Math.round((Date.now() - startRef.current) / 1000)) }, 500)
        return function () { clearInterval(t) }
      }, [loading])

      function run() {
        var q = String(query || '').trim()
        if (!q) { setError('请先输入需求描述'); return }
        setError('')
        setLoading(true)
        setElapsed(0)
        startRef.current = Date.now()
        fetch(API + '/run', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ query: q, lang: lang, top: Number(top), runs: Number(runs), recent: Number(recent), noCache: !!noCache }),
        })
          .then(function (r) { return r.json() })
          .then(function (d) {
            if (d && d.ok) { setResult(d); saveLast(d) }
            else { setError((d && d.error) || '检索失败，请稍后重试') }
          })
          .catch(function (e) { setError('请求失败：' + String(e)) })
          .then(function () { setLoading(false) })
      }

      var statusChips = []
      if (status) {
        if (status.ok === false) {
          statusChips.push(chip('Host 未就绪', 'bad'))
        } else {
          statusChips.push(chip(status.python ? 'Python ' + status.python : '未检测到 Python', status.python ? 'ok' : 'bad'))
          statusChips.push(chip(status.deepseekKey ? 'DeepSeek ✓' : '缺少 DEEPSEEK_API_KEY', status.deepseekKey ? 'ok' : 'bad'))
          statusChips.push(chip(status.githubToken ? 'GitHub Token ✓' : '无 GITHUB_TOKEN（易限速）', status.githubToken ? 'ok' : 'bad'))
        }
      }

      return h('div', { className: '__grs_root' },
        h('div', { className: '__grs_head' },
          h('div', null,
            h('div', { className: '__grs_title' }, 'GitHub 选型'),
            h('div', { className: '__grs_sub' }, '先搜参考项目并打分，再由你决定让 AI 参考哪个写代码，省 token')
          ),
          h('div', { className: '__grs_status' }, statusChips)
        ),
        h('div', { className: '__grs_form' },
          h('textarea', {
            className: '__grs_textarea',
            placeholder: '描述你要做的功能或想参考的项目，例如：用 Python 写一个 MCP 服务器，帮我找参考项目并打分推荐',
            value: query,
            onChange: function (e) { setQuery(e.target.value) },
            onKeyDown: function (e) { if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') run() },
          }),
          h('div', { className: '__grs_opts' },
            h('label', { className: '__grs_opt' }, '语言',
              h('select', { value: lang, onChange: function (e) { setLang(e.target.value) } },
                h('option', { value: '' }, '不限'),
                h('option', { value: 'python' }, 'Python'),
                h('option', { value: 'typescript' }, 'TypeScript'),
                h('option', { value: 'javascript' }, 'JavaScript'),
                h('option', { value: 'go' }, 'Go'),
                h('option', { value: 'rust' }, 'Rust'),
                h('option', { value: 'java' }, 'Java')
              )
            ),
            h('label', { className: '__grs_opt' }, '候选数',
              h('select', { value: top, onChange: function (e) { setTop(e.target.value) } },
                h('option', { value: '3' }, '3 个'),
                h('option', { value: '4' }, '4 个'),
                h('option', { value: '5' }, '5 个')
              )
            ),
            h('label', { className: '__grs_opt' }, '打分',
              h('select', { value: runs, onChange: function (e) { setRuns(e.target.value) } },
                h('option', { value: '1' }, '1 次（快）'),
                h('option', { value: '2' }, '2 次取均值（稳）')
              )
            ),
            h('label', { className: '__grs_opt' }, '更新',
              h('select', { value: recent, onChange: function (e) { setRecent(e.target.value) } },
                h('option', { value: '0' }, '不限'),
                h('option', { value: '180' }, '半年内'),
                h('option', { value: '365' }, '一年内'),
                h('option', { value: '730' }, '两年内')
              )
            ),
            h('label', { className: '__grs_check' },
              h('input', { type: 'checkbox', checked: noCache, onChange: function (e) { setNoCache(e.target.checked) } }),
              '忽略缓存'
            ),
            h('button', { className: '__grs_btn', type: 'button', disabled: loading, onClick: run }, loading ? '检索打分中…' : '开始检索打分')
          )
        ),
        (result && !loading) ? null : h('div', { className: '__grs_examples' }, EXAMPLES.map(function (ex, i) {
          return h('button', { key: i, type: 'button', className: '__grs_ex', onClick: function () { setQuery(ex) } }, ex)
        })),
        error ? h('div', { className: '__grs_err' }, error) : null,
        loading ? h('div', { className: '__grs_loading' }, '正在检索 GitHub 并让模型打分… 已用 ' + elapsed + ' 秒（通常 15–60 秒，可切到别的会话等待）') : null,
        (result && !loading) ? h(Result, { result: result }) : null
      )
    }

    function apply(ctx) {
      if (ctx.slots && typeof ctx.slots.inject === 'function') {
        ctx.slots.inject('sidebar.panellist', function () {
          return ctx.slots.register({ name: 'sidebar.panellist', id: ID, order: 20, label: 'GitHub 选型' }, Icon)
        })
        ctx.slots.inject('main', function () {
          return ctx.slots.register({ name: 'main', key: ID }, Panel)
        })
      }
      if (typeof ctx.effect === 'function') {
        ctx.effect(function () {
          var el = document.createElement('style')
          el.setAttribute('data-dsh-plugin', ID)
          el.textContent = CSS
          document.head.appendChild(el)
          return function () { if (el.parentNode) el.parentNode.removeChild(el) }
        }, 'github-repo-scout: styles')
      }
    }

    exports.apply = apply
    exports.inject = ['slots']
    return module.exports
  },
})
