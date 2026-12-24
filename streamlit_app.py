"""GitHub AI 搜索 - Streamlit 可视化面板。

复用 app.py 里的 Agent 主循环（run_agent），把 SSE 事件流实时渲染成
「流式回答 + 来源卡片 + Agent 调用轨迹」三块，适合课程演示与实验报告截图。

运行：
    streamlit run streamlit_app.py
"""
from __future__ import annotations

import asyncio
import html
import json
import time
from pathlib import Path
from typing import Any, Iterator

import streamlit as st

import config
import app as backend
import lessons
from github_tools import TOOL_SCHEMAS

st.set_page_config(page_title="GitHub AI 搜索", page_icon="🔍", layout="wide")

# 历史问答持久化：保存在项目 data/history.json，重启面板后仍可回看
HISTORY_FILE = Path(config.BASE_DIR) / "data" / "history.json"
HISTORY_LIMIT = 30


def load_history() -> list[dict[str, Any]]:
    try:
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def save_history(items: list[dict[str, Any]]) -> None:
    try:
        HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        HISTORY_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


if "history" not in st.session_state:
    st.session_state["history"] = load_history()

EXAMPLES = [
    "找几个高星的 LangGraph 多智能体项目",
    "MCP 协议的 Python 实现有哪些",
    "RAG 知识库问答的开源项目推荐",
    "最近活跃的 Agent 框架",
    "我不懂怎么用 LangGraph 做多智能体，教我怎么实现",
    "我想用 Python 写一个 MCP 服务器，该从哪学起",
    "我想用 Python 写一个 MCP 服务器，帮我找参考项目并打分推荐",
    "我想做一个 RAG 知识库问答系统，选哪个开源项目参考最靠谱",
]

LANG_COLORS = {
    "Python": "#3572A5", "TypeScript": "#3178c6", "JavaScript": "#f1e05a", "Go": "#00ADD8",
    "Rust": "#dea584", "Java": "#b07219", "C++": "#f34b7d", "C": "#555555",
    "Jupyter Notebook": "#DA5B0B", "HTML": "#e34c26", "Shell": "#89e051", "Vue": "#41b883",
}

CUSTOM_CSS = """
<style>
  .block-container { padding-top: 1.6rem; padding-bottom: 2rem; max-width: 1250px; }
  .hero-title { font-size: 2.05rem; font-weight: 800; letter-spacing: -.5px; margin: 0 0 4px; }
  .hero-title .grad {
    background: linear-gradient(92deg, #79c0ff 0%, #a371f7 55%, #f778ba 100%);
    -webkit-background-clip: text; background-clip: text; color: transparent;
  }
  .hero-sub { color: #8b98a9; font-size: .95rem; margin-bottom: 14px; }
  .gh-card {
    display: block; height: 100%; box-sizing: border-box;
    border: 1px solid #243244; border-radius: 12px; padding: 13px 15px 12px;
    background: #0f151e; text-decoration: none !important; color: #e6edf3 !important;
    transition: border-color .15s, transform .15s;
  }
  .gh-card:hover { border-color: #58a6ff; transform: translateY(-1px); }
  .gh-card-top { display: flex; align-items: center; gap: 7px; margin-bottom: 6px; }
  .gh-ref {
    flex: none; min-width: 20px; height: 20px; padding: 0 5px; border-radius: 6px;
    display: inline-flex; align-items: center; justify-content: center;
    font-size: 11px; font-weight: 700; font-family: ui-monospace, Consolas, monospace;
    color: #9ecbff; background: rgba(88,166,255,.14); border: 1px solid rgba(88,166,255,.32);
  }
  .gh-name { font-weight: 650; font-size: .92rem; color: #e6edf3; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .gh-name .owner { color: #8b98a9; font-weight: 500; }
  .gh-desc { font-size: .82rem; color: #8b98a9; line-height: 1.55; min-height: 2.5em; margin-bottom: 8px; }
  .gh-meta { display: flex; flex-wrap: wrap; gap: 10px; font-size: .76rem; color: #8b98a9; }
  .gh-dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 4px; }
  .gh-topic {
    display: inline-block; font-size: .72rem; padding: 1px 8px; margin: 6px 5px 0 0; border-radius: 999px;
    color: #9ecbff; background: rgba(88,166,255,.1); border: 1px solid rgba(88,166,255,.22);
  }
  .gh-state { font-size: .7rem; padding: 1px 7px; border-radius: 999px; font-weight: 600; flex: none; }
  .gh-state.open { color: #3fb950; background: rgba(63,185,80,.14); }
  .gh-state.closed { color: #c9aefb; background: rgba(163,113,247,.16); }
  .trace-box {
    border: 1px solid #243244; border-radius: 12px; background: #0f151e;
    padding: 12px 13px; margin-bottom: 10px; font-size: .84rem; line-height: 1.6;
  }
  .trace-box.running { border-left: 3px solid #58a6ff; }
  .trace-box.done { border-left: 3px solid #3fb950; }
  .trace-box.fail { border-left: 3px solid #f85149; }
  .trace-title { font-weight: 650; color: #e6edf3; margin-bottom: 4px; }
  .trace-title .st { float: right; font-weight: 500; color: #8b98a9; font-size: .78rem; }
  .trace-box.done .st { color: #3fb950; } .trace-box.fail .st { color: #f85149; }
  .trace-arg {
    display: inline-block; font-family: ui-monospace, Consolas, monospace; font-size: .76rem;
    padding: 1px 7px; margin: 2px 4px 2px 0; border-radius: 5px;
    background: #0c1219; border: 1px solid #243244; color: #9ecbff; overflow-wrap: anywhere;
  }
  .trace-note { color: #8b98a9; font-size: .8rem; margin-top: 4px; }
  .trace-box.fail .trace-note { color: #ffb3ae; }
  /* 打分选型卡片 */
  .sc-card {
    height: 100%; box-sizing: border-box; border: 1px solid #243244; border-radius: 12px;
    padding: 14px 16px 14px; background: #0f151e; color: #e6edf3; margin-bottom: 4px;
  }
  .sc-card.rec { border-color: rgba(63,185,80,.5); }
  .sc-top { display: flex; align-items: flex-start; gap: 10px; }
  .sc-rank {
    flex: none; width: 26px; height: 26px; border-radius: 8px; display: grid; place-items: center;
    font: 700 12px ui-monospace, Consolas, monospace; color: #9ecbff;
    background: rgba(88,166,255,.14); border: 1px solid rgba(88,166,255,.32);
  }
  .sc-name { flex: 1; min-width: 0; }
  .sc-name a { color: #e6edf3 !important; font-weight: 650; font-size: .94rem; text-decoration: none !important; }
  .sc-name .owner { color: #8b98a9; font-weight: 500; }
  .sc-meta { color: #8b98a9; font-size: .76rem; margin-top: 2px; }
  .sc-total { text-align: right; font-family: ui-monospace, Consolas, monospace; line-height: 1.05; }
  .sc-total b { font-size: 1.5rem; font-weight: 800; }
  .sc-total span { color: #8b98a9; font-size: .7rem; }
  .sc-tags { margin: 7px 0 4px; }
  .sc-tag {
    display: inline-block; font-size: .7rem; padding: 1px 8px; margin-right: 5px; border-radius: 999px;
    border: 1px solid #243244; color: #8b98a9;
  }
  .sc-tag.rec { color: #3fb950; background: rgba(63,185,80,.14); border-color: rgba(63,185,80,.35); }
  .sc-tag.read { color: #9ecbff; background: rgba(88,166,255,.12); border-color: rgba(88,166,255,.25); }
  .sc-reason { font-size: .86rem; color: #b6c2d1; line-height: 1.6; margin: 4px 0 8px; }
  .sc-bar-row {
    display: grid; grid-template-columns: 96px 1fr 42px; gap: 8px; align-items: center;
    font-size: .72rem; color: #8b98a9; margin: 3px 0;
  }
  .sc-bar { height: 5px; border-radius: 999px; background: #182230; overflow: hidden; }
  .sc-bar i { display: block; height: 100%; border-radius: 999px; background: linear-gradient(90deg, #2f81f7, #a371f7); }
  .sc-bar-row .v { text-align: right; font-family: ui-monospace, Consolas, monospace; }
  .sc-lists { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-top: 8px; font-size: .78rem; color: #8b98a9; line-height: 1.55; }
  .sc-lists b { color: #b6c2d1; font-weight: 600; display: block; margin-bottom: 2px; }
  .sc-lists ul { margin: 0; padding-left: 16px; }
  .sc-for { margin-top: 7px; font-size: .78rem; color: #8b98a9; }
  .sc-for b { color: #b6c2d1; }
  .sc-diff { margin-top: 8px; padding: 7px 9px; border: 1px solid #1e2a38; border-radius: 8px; background: #141c27; font-size: .76rem; color: #b6c2d1; line-height: 1.55; }
  .sc-diff-sub { color: #8b98a9; margin-top: 2px; }
  .sc-diff-block { color: #f85149; margin-top: 2px; }
</style>
"""
st.markdown(CUSTOM_CSS, unsafe_allow_html=True)


def esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def fmt_num(n: Any) -> str:
    n = int(n or 0)
    return f"{n / 1000:.1f}".rstrip("0").rstrip(".") + "k" if n >= 10000 else str(n)


def fmt_tok(n: Any) -> str:
    n = int(n or 0)
    if n >= 1000000:
        return f"{n / 1000000:.2f}".rstrip("0").rstrip(".") + "M"
    if n >= 1000:
        return f"{n / 1000:.1f}".rstrip("0").rstrip(".") + "k"
    return str(n)


# ---------------- 事件流：把后端异步生成器转成同步迭代器 ----------------

def iter_events(
    query: str,
    history: list[dict[str, Any]] | None = None,
    mode: str = "search",
    refs: list[dict[str, Any]] | None = None,
) -> Iterator[dict[str, Any]]:
    """驱动 backend 的 Agent 生成器，逐条解析 SSE 事件（data: {...}）。history 为之前几轮的问答。"""
    backend.client = None  # 每次提问用全新的异步客户端，避免跨事件循环复用
    loop = asyncio.new_event_loop()
    if mode == "score":
        gen = backend.run_score(query, history)
    else:
        gen = backend.run_agent(query, history, mode, refs)
    try:
        while True:
            try:
                chunk = loop.run_until_complete(gen.__anext__())
            except StopAsyncIteration:
                break
            for line in chunk.splitlines():
                if line.startswith("data:"):
                    try:
                        yield json.loads(line[5:].strip())
                    except json.JSONDecodeError:
                        pass
    finally:
        try:
            loop.run_until_complete(gen.aclose())
        except Exception:
            pass
        loop.close()


# ---------------- HTML 片段 ----------------

def card_html(it: dict[str, Any]) -> str:
    ref = esc(it.get("ref"))
    url = esc(it.get("url"))
    if it.get("kind") == "issue":
        state = "closed" if it.get("state") == "closed" else "open"
        kind = "PR" if it.get("is_pr") else "Issue"
        labels = "".join(f'<span class="gh-topic">{esc(lb)}</span>' for lb in (it.get("labels") or []))
        return (
            f'<a class="gh-card" href="{url}" target="_blank" rel="noopener">'
            f'<div class="gh-card-top"><span class="gh-ref">{ref}</span>'
            f'<span class="gh-state {state}">{kind} · {state}</span></div>'
            f'<div class="gh-name">{esc(it.get("title"))}</div>'
            f'<div class="gh-desc">{esc(it.get("description") or "（无正文摘要）")}</div>'
            f'<div class="gh-meta"><span>{esc(it.get("repo"))}</span>'
            f'<span>💬 {fmt_num(it.get("comments"))}</span><span>{esc(it.get("created_at"))}</span></div>'
            f"{labels}</a>"
        )
    if it.get("kind") == "code":
        return (
            f'<a class="gh-card" href="{url}" target="_blank" rel="noopener">'
            f'<div class="gh-card-top"><span class="gh-ref">{ref}</span>'
            f'<span class="gh-name">{esc(it.get("title"))}</span></div>'
            f'<div class="gh-desc">{esc(it.get("path"))}</div>'
            f'<div class="gh-meta"><span>{esc(it.get("repo"))}</span></div></a>'
        )

    full = str(it.get("title") or "")
    owner, _, name = full.partition("/")
    owner_html = f'<span class="owner">{esc(owner)} / </span>' if name else ""
    color = LANG_COLORS.get(it.get("language") or "", "#8b949e")
    lang = (
        f'<span><i class="gh-dot" style="background:{color}"></i>{esc(it.get("language"))}</span>'
        if it.get("language")
        else ""
    )
    topics = "".join(f'<span class="gh-topic">{esc(t)}</span>' for t in (it.get("topics") or []))
    return (
        f'<a class="gh-card" href="{url}" target="_blank" rel="noopener">'
        f'<div class="gh-card-top"><span class="gh-ref">{ref}</span>'
        f'<span class="gh-name">{owner_html}{esc(name or full)}</span></div>'
        f'<div class="gh-desc">{esc(it.get("description") or "（作者没有填写简介）")}</div>'
        f'<div class="gh-meta">{lang}<span>★ {fmt_num(it.get("stars"))}</span>'
        f'<span>⑂ {fmt_num(it.get("forks"))}</span>'
        f'<span>更新于 {esc(it.get("updated_at"))}</span></div>'
        f"{topics}</a>"
    )


def trace_html(trace: list[dict[str, Any]]) -> str:
    if not trace:
        return '<div class="trace-box running"><div class="trace-title">思考中…</div></div>'
    parts = []
    for t in trace:
        cls = t.get("status") if t.get("status") in ("running", "done", "fail") else "running"
        st_text = "调用中…" if cls == "running" else ("失败" if cls == "fail" else "完成")
        if cls == "done" and t.get("count"):
            st_text += f" · {t['count']} 条"
        args = "".join(
            f'<span class="trace-arg">{esc(k)}: {esc(json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)}</span>'
            for k, v in (t.get("args") or {}).items()
        )
        note = f'<div class="trace-note">{esc(t.get("note"))}</div>' if t.get("note") else ""
        parts.append(
            f'<div class="trace-box {cls}"><div class="trace-title">{t.get("step", "")}. {esc(t.get("label"))}'
            f'<span class="st">{st_text}</span></div>{args}{note}</div>'
        )
    return "".join(parts)


def draw_cards(sources: list[dict[str, Any]]) -> None:
    for i in range(0, len(sources), 3):
        cols = st.columns(3, gap="small")
        for col, it in zip(cols, sources[i : i + 3]):
            with col:
                st.markdown(card_html(it), unsafe_allow_html=True)


def score_card_html(it: dict[str, Any], rank: int) -> str:
    """把单个候选的评分数据渲染成一张卡片（不含按钮，按钮用 Streamlit 原生组件另画）。"""
    title = str(it.get("title") or "")
    owner, _, name = title.partition("/")
    owner_html = f'<span class="owner">{esc(owner)} / </span>' if name else ""
    total = int(it.get("total") or 0)
    color = "#3fb950" if total >= 80 else "#58a6ff" if total >= 60 else "#d29922" if total >= 40 else "#f85149"
    picks = it.get("scores") or {}
    bars = []
    for dim in backend.SCORE_DIMENSIONS:
        v = int(picks.get(dim["key"]) or 0)
        pct = max(0, min(100, round(v / dim["max"] * 100)))
        bars.append(
            f'<div class="sc-bar-row"><span>{esc(dim["label"])}</span>'
            f'<div class="sc-bar"><i style="width:{pct}%"></i></div>'
            f'<span class="v">{v}/{dim["max"]}</span></div>'
        )
    tags = ""
    if it.get("recommended"):
        tags += '<span class="sc-tag rec">🎯 AI 推荐</span>'
    if it.get("readme_used"):
        tags += '<span class="sc-tag read">已读 README</span>'
    pros = "".join(f"<li>{esc(p)}</li>" for p in (it.get("pros") or []))
    risks = "".join(f"<li>{esc(p)}</li>" for p in (it.get("risks") or []))
    lists = ""
    if pros or risks:
        lists = (
            '<div class="sc-lists">'
            + (f"<div><b>优点</b><ul>{pros}</ul></div>" if pros else "")
            + (f"<div><b>注意</b><ul>{risks}</ul></div>" if risks else "")
            + "</div>"
        )
    days = it.get("days_ago")
    updated = esc(it.get("updated_at") or "-") + (f"（{days} 天前）" if days is not None else "")
    run = it.get("runnability") or {}
    fit = it.get("env_fit") or {}
    diff_html = ""
    if run.get("effort") or fit.get("verdict"):
        eff_key = str(run.get("effort") or "unknown")
        eff = {"low": "低", "medium": "中", "high": "高", "unknown": "未知"}.get(eff_key, "未知")
        eff_col = {"low": "#3fb950", "medium": "#d29922", "high": "#f85149"}.get(eff_key, "#8b98a9")
        reasons = "；".join((run.get("reasons") or [])[:3])
        blockers = "；".join((fit.get("blockers") or [])[:2])
        diff_html = (
            f'<div class="sc-diff"><b style="color:{eff_col}">上手难度：{eff}</b>'
            + (f' · {esc(fit.get("verdict"))}' if fit.get("verdict") else "")
            + (f'<div class="sc-diff-sub">{esc(reasons)}</div>' if reasons else "")
            + (f'<div class="sc-diff-block">需补齐：{esc(blockers)}</div>' if blockers else "")
            + "</div>"
        )
    return (
        f'<div class="sc-card{" rec" if it.get("recommended") else ""}">'
        f'<div class="sc-top"><span class="sc-rank">#{rank}</span>'
        f'<div class="sc-name"><a href="{esc(it.get("url"))}" target="_blank" rel="noopener">{owner_html}{esc(name or title)}</a>'
        f'<div class="sc-meta">{esc(it.get("language") or "-")} · ★ {fmt_num(it.get("stars"))} · 更新于 {updated}</div></div>'
        f'<div class="sc-total" style="color:{color}"><b>{total}</b><span>/100</span></div></div>'
        f'<div class="sc-tags">{tags}</div>'
        + (f'<div class="sc-reason">{esc(it.get("reason"))}</div>' if it.get("reason") else "")
        + "".join(bars)
        + diff_html
        + lists
        + (f'<div class="sc-for"><b>适合：</b>{esc(it.get("best_for"))}</div>' if it.get("best_for") else "")
        + "</div>"
    )


def draw_score_cards(items: list[dict[str, Any]]) -> None:
    for start in range(0, len(items), 2):
        chunk = items[start : start + 2]
        cols = st.columns(2, gap="small")
        for j, it in enumerate(chunk):
            with cols[j]:
                st.markdown(score_card_html(it, start + j + 1), unsafe_allow_html=True)


def render_score_buttons(res: dict[str, Any]) -> None:
    """打分结果下方的「让用户决定是否参考」按钮区。"""
    score = res.get("score") or {}
    items = score.get("items") or []
    if not items:
        return
    st.markdown("##### 🧑‍⚖️ 要参考哪一个写代码？")
    st.caption("点选一个项目：AI 只读取该仓库（目录 + 2-3 个关键文件）后写代码，不再重复搜索；或者不参考任何仓库直接写。")
    for i, it in enumerate(items):
        is_rec = bool(it.get("recommended"))
        label = ("🎯 推荐 · " if is_rec else "") + f"✅ 参考 {it.get('title')} 写代码"
        if st.button(label, key=f"pick_{res.get('id')}_{i}", use_container_width=True, type="primary" if is_rec else "secondary"):
            st.session_state["pending_code"] = {
                "query": res.get("scoreQuery") or res.get("query") or "",
                "refs": [
                    {
                        "title": it.get("title"),
                        "url": it.get("url"),
                        "stars": it.get("stars"),
                        "language": it.get("language"),
                        "updated_at": it.get("updated_at"),
                        "description": it.get("description"),
                    }
                ],
                "score": score,
                "label": it.get("title"),
            }
            st.rerun()
    if st.button("✍️ 都不参考，直接写代码", key=f"selfwrite_{res.get('id')}", use_container_width=True):
        st.session_state["pending_code"] = {
            "query": res.get("scoreQuery") or res.get("query") or "",
            "refs": [],
            "score": score,
            "label": "",
        }
        st.rerun()


# ---------------- 页面 ----------------

with st.sidebar:
    st.markdown("### ⚙️ 运行状态")
    llm_ok = bool(config.DEEPSEEK_API_KEY)
    st.markdown(f"{'🟢' if llm_ok else '🟠'} 模型：`{config.DEEPSEEK_MODEL}`")
    st.markdown(f"{'🟢' if config.GITHUB_TOKEN else '🟠'} GitHub Token：{'已配置' if config.GITHUB_TOKEN else '未配置（搜索限速 10 次/分钟）'}")
    st.markdown("🛠️ 可用工具：" + "、".join(f"`{t['function']['name']}`" for t in TOOL_SCHEMAS))

    st.divider()
    st.markdown("### 🧵 当前对话")
    conv_now = st.session_state.get("conversation", [])
    if conv_now:
        st.caption(f"已带上下文：{len(conv_now)} 轮，继续提问会自动带上上文。")
        if st.button("🆕 新对话", key="new_conversation"):
            st.session_state["conversation"] = []
            st.session_state["code_mode_active"] = False
            st.session_state["code_refs"] = []
            st.session_state["code_score"] = None
            st.session_state.pop("last", None)
            st.session_state.pop("selected_history", None)
            st.session_state["query_input"] = ""
            st.rerun()
    else:
        st.caption("新对话：追问时会自动带上上下文。")

    st.divider()
    st.markdown("### 💡 示例问题")
    for idx, q in enumerate(EXAMPLES):
        if st.button(q, key=f"example_{idx}"):
            st.session_state["conversation"] = []  # 示例问题视为开启新对话
            st.session_state["code_mode_active"] = False
            st.session_state["query_input"] = q
            st.session_state["auto_run"] = True
            if "打分" in q or "选哪个" in q:
                st.session_state["mode_choice"] = "🎯 打分选型"
            elif "教我怎么实现" in q or "从哪学起" in q:
                st.session_state["mode_choice"] = "🎓 教我实现"
            else:
                st.session_state["mode_choice"] = "🔍 找项目"
            st.rerun()

    st.divider()
    st.markdown("### 🕘 历史问答")
    history = st.session_state.get("history", [])
    if not history:
        st.caption("还没有历史记录，提问后会自动保存在这里。")
    else:
        if st.button("🗑️ 清空历史", key="clear_history"):
            st.session_state["history"] = []
            save_history([])
            st.session_state.pop("last", None)
            st.session_state.pop("selected_history", None)
            st.rerun()
        for item in history[:HISTORY_LIMIT]:
            q = str(item.get("query", ""))
            label = q if len(q) <= 16 else q[:16] + "…"
            icon = "🎓 " if item.get("mode") == "teach" else "🎯 " if item.get("mode") == "score" else "🤖 " if item.get("mode") == "code" else "💬 "
            if st.button(f"{icon}{label} · {item.get('time', '')}", key=f"hist_{item.get('id')}", help=q):
                st.session_state["selected_history"] = item.get("id")
                st.session_state.pop("last", None)
                st.rerun()

    st.divider()
    st.markdown("### 🎓 教学记忆")
    lesson_cards = lessons.load()
    if lesson_cards:
        st.caption(f"已积累 {len(lesson_cards)} 张经验卡片；下次问相似主题时优先复用，省去重复检索。")
        if st.button("🧹 清空经验卡片", key="clear_lessons"):
            lessons.clear()
            st.rerun()
    else:
        st.caption("还没有经验卡片：在「教我实现」模式下提问后会自动积累。")

    st.divider()
    st.caption("回答由 DeepSeek 基于 GitHub 实时搜索结果生成，Star 数等数据以 GitHub 页面为准。")

st.markdown('<div class="hero-title">🔍 用一句话，<span class="grad">搜遍 GitHub</span></div>', unsafe_allow_html=True)
st.markdown(
    '<div class="hero-sub">AI 自动调用 GitHub 搜索工具，从海量仓库里挑出值得看的项目，并给出带引用编号的推荐理由。</div>',
    unsafe_allow_html=True,
)

mode_label = st.radio(
    "模式",
    ["🔍 找项目", "🎓 教我实现", "🎯 打分选型"],
    horizontal=True,
    label_visibility="collapsed",
    key="mode_choice",
    help=(
        "找项目：搜索并点评仓库；教我实现：搜参考项目与源码，分步骤教学并积累经验卡片；"
        "打分选型：AI 自动检索并给候选项目打分，由你决定参考哪一个再写代码（省 token）。"
    ),
)
if "教" in mode_label:
    mode = "teach"
elif "打分" in mode_label:
    mode = "score"
else:
    mode = "search"

with st.form("search_form", clear_on_submit=False):
    col_input, col_btn = st.columns([5.2, 1], vertical_alignment="bottom")
    query = col_input.text_input(
        "搜索问题",
        key="query_input",
        placeholder=(
            "例如：我不懂怎么用 LangGraph 做多智能体，教我怎么实现"
            if mode == "teach"
            else "例如：我想用 Python 写一个 MCP 服务器，帮我找项目打分推荐"
            if mode == "score"
            else "例如：帮我找几个高星的 LangGraph 多智能体项目"
        ),
        label_visibility="collapsed",
    )
    submitted = col_btn.form_submit_button(
        "🎓 开始教学" if mode == "teach" else "🎯 开始评估" if mode == "score" else "✨ AI 搜索",
        type="primary",
    )


def run_query(
    q: str,
    mode: str = "search",
    refs: list[dict[str, Any]] | None = None,
    score_payload: dict[str, Any] | None = None,
    code_label: str = "",
) -> None:
    started = time.time()
    if mode == "score":
        st.session_state["conversation"] = []
        history: list[dict[str, Any]] = []
        st.session_state["code_mode_active"] = False
        st.session_state["code_refs"] = []
        st.session_state["code_score"] = None
    else:
        history = st.session_state.get("conversation", [])[:]
        if mode == "code":
            st.session_state["code_mode_active"] = True
            st.session_state["code_refs"] = refs or []
            st.session_state["code_score"] = score_payload
    state: dict[str, Any] = {
        "answer": "", "sources": [], "trace": [], "seen": set(), "error": "",
        "notes": [], "notes_saved": "", "score": score_payload, "usage": None,
    }

    if history:
        draw_previous_turns(history + [{"query": q, "answer": ""}])

    col_main, col_side = st.columns([2.55, 1], gap="large")
    with col_main:
        status_ph = st.empty()
        answer_ph = st.empty()
        sources_head_ph = st.empty()
        cards_ph = st.empty()
    with col_side:
        st.markdown("##### 🧭 Agent 调用轨迹")
        trace_ph = st.empty()

    status_ph.markdown("⏳ 正在检索候选项目并打分…" if mode == "score" else "⏳ 正在理解问题…")
    trace_ph.markdown(trace_html([]), unsafe_allow_html=True)
    answer_ph.markdown(
        "_AI 正在检索候选并打分，请稍候…_" if mode == "score" else "_AI 正在思考，请稍候…_"
    )

    for ev in iter_events(q, history, mode, refs):
        etype = ev.get("type")
        if etype == "delta":
            state["answer"] += ev.get("text", "")
            answer_ph.markdown(state["answer"] + "▌")
        elif etype == "discard":
            text = ev.get("text", "")
            if text and state["answer"].endswith(text):
                state["answer"] = state["answer"][: -len(text)]
                answer_ph.markdown(state["answer"] + "▌")
        elif etype == "tool_call":
            state["trace"].append(
                {
                    "step": ev.get("step"),
                    "label": ev.get("label") or ev.get("name"),
                    "args": ev.get("args") or {},
                    "status": "running",
                    "note": "",
                    "count": 0,
                }
            )
            trace_ph.markdown(trace_html(state["trace"]), unsafe_allow_html=True)
            status_ph.markdown(f"🔧 正在调用：**{ev.get('label') or ev.get('name')}**")
        elif etype == "tool_result":
            item = next((t for t in state["trace"] if t.get("step") == ev.get("step")), None)
            if item is not None:
                ok = bool(ev.get("ok"))
                item["status"] = "done" if ok else "fail"
                item["note"] = ev.get("note", "") if ok else ev.get("error", "")
                item["count"] = len(ev.get("items") or [])
                if ok and ev.get("readme"):
                    path_hint = ev["readme"].get("path")
                    item["note"] += f" 已读取 {(path_hint + ' · ') if path_hint else ''}{ev['readme'].get('chars', 0)} 字，用于深度分析。"
            if ev.get("ok") and mode != "score":
                for it in ev.get("items") or []:
                    if it.get("ref") not in state["seen"]:
                        state["seen"].add(it.get("ref"))
                        state["sources"].append(it)
                if state["sources"]:
                    sources_head_ph.markdown(f"#### 🔗 引用来源 · {len(state['sources'])}")
                    with cards_ph.container():
                        draw_cards(state["sources"])
            trace_ph.markdown(trace_html(state["trace"]), unsafe_allow_html=True)
        elif etype == "score_result":
            state["score"] = ev
            state["answer"] = ev.get("summary") or ""
            answer_ph.markdown(state["answer"] or "_评分完成_")
            status_ph.markdown("🎯 评分完成，正在整理候选…")
        elif etype == "notes":
            state["notes"] = ev.get("titles") or []
            if state["notes"]:
                status_ph.markdown(
                    f"🎓 命中 {len(state['notes'])} 张经验卡片，正在复用已有要点组织回答…"
                )
        elif etype == "notes_saved":
            state["notes_saved"] = ev.get("topic") or ""
        elif etype == "usage":
            state["usage"] = {
                "prompt_tokens": ev.get("prompt_tokens", 0),
                "completion_tokens": ev.get("completion_tokens", 0),
                "total_tokens": ev.get("total_tokens", 0),
            }
        elif etype == "error":
            state["error"] = ev.get("message") or "未知错误"
        elif etype == "done":
            pass

    elapsed = round(time.time() - started, 1)
    # 追问直接沿用上文、本轮没有调用工具时，沿用上一轮的来源卡片，保证 [n] 引用仍能对应
    if mode != "score" and not state["sources"] and history:
        prev_sources = history[-1].get("sources") or []
        if prev_sources:
            state["sources"] = list(prev_sources)
            sources_head_ph.markdown(f"#### 🔗 引用来源 · {len(state['sources'])}（沿用上一轮）")
            with cards_ph.container():
                draw_cards(state["sources"])
    usage = state["usage"] or {}
    if state["error"]:
        status_ph.markdown(f"❌ 请求失败（{elapsed}s）")
        if state["answer"]:
            answer_ph.markdown(state["answer"])
        st.error(state["error"])
    else:
        badges = ""
        if mode == "score":
            badges += " · 🎯 请选择是否参考"
        if state["notes"]:
            badges += f" · 🎓 参考经验 {len(state['notes'])} 张"
        if state["notes_saved"]:
            badges += " · 已存为经验卡片"
        if usage.get("total_tokens"):
            badges += f" · ⚡ {fmt_tok(usage['total_tokens'])} tokens"
        status_ph.markdown(f"✅ 已完成 · 用时 {elapsed}s{badges}")
        answer_ph.markdown(state["answer"] or "_本次没有生成回答内容，请换个问法再试。_")
        if not state["trace"]:
            trace_ph.markdown('<div class="trace-box"><div class="trace-title">本轮没有调用工具</div></div>', unsafe_allow_html=True)

    if mode == "score":
        conversation: list[dict[str, Any]] = []
    else:
        conversation = history + (
            [{"query": q, "answer": state["answer"], "sources": state["sources"]}] if not state["error"] else []
        )
        if not state["error"]:
            st.session_state["conversation"] = conversation

    record = {
        "id": int(time.time() * 1000),
        "query": q,
        "mode": mode,
        "code_label": code_label,
        "notes": state["notes"],
        "notes_saved": state["notes_saved"],
        "answer": state["answer"],
        "sources": state["sources"],
        "trace": state["trace"],
        "error": state["error"],
        "elapsed": elapsed,
        "time": time.strftime("%m-%d %H:%M"),
        "conversation": conversation,
        "score": state["score"],
        "scoreQuery": q if (mode == "score" or (mode == "code" and score_payload)) else "",
        "refs": refs or [],
        "usage": state["usage"],
    }
    st.session_state["last"] = record
    if not state["error"]:
        history_list = st.session_state.get("history", [])
        history_list.insert(0, record)
        st.session_state["history"] = history_list[:HISTORY_LIMIT]
        save_history(st.session_state["history"])
    st.rerun()  # 刷新侧边栏历史列表，并统一用 render_last 展示


def draw_previous_turns(conv: list[dict[str, Any]]) -> None:
    """把当前对话里之前的轮次折叠展示，最新一轮留给主区域。"""
    prev = conv[:-1]
    if not prev:
        return
    st.markdown(f"##### 🧵 对话上下文 · 共 {len(conv)} 轮")
    for i, turn in enumerate(prev):
        with st.expander(f"第 {i + 1} 轮 · {turn.get('query', '')}", expanded=False):
            st.markdown(turn.get("answer", "") or "_（无内容）_")
    st.markdown(f"##### 第 {len(conv)} 轮 · 当前回答")


def render_last(res: dict[str, Any]) -> None:
    mode = res.get("mode") or "search"
    conv = res.get("conversation") or [{"query": res.get("query", ""), "answer": res.get("answer", "")}]
    if mode != "score":
        draw_previous_turns(conv)
    col_main, col_side = st.columns([2.55, 1], gap="large")
    usage = res.get("usage") or {}
    tok_note = f" · ⚡ {fmt_tok(usage.get('total_tokens'))} tokens" if usage.get("total_tokens") else ""
    with col_main:
        if mode == "score":
            st.caption(f"🎯 打分选型 · 需求：{res.get('query', '')} · 用时 {res.get('elapsed', '')}s{tok_note}")
            if res.get("error"):
                st.error(res["error"])
            st.markdown(res.get("answer") or "_评分完成_")
            score = res.get("score") or {}
            items = score.get("items") or []
            if items:
                draw_score_cards(items)
                st.divider()
                render_score_buttons(res)
        elif mode == "code":
            label = res.get("code_label") or ", ".join(r.get("title", "") for r in (res.get("refs") or []))
            head = f"🤖 参考 {label} 写代码" if label else "✍️ 不参考仓库，直接写代码"
            st.caption(f"{head} · 需求：{res.get('query', '')} · 用时 {res.get('elapsed', '')}s{tok_note}")
            if res.get("error"):
                st.error(res["error"])
            st.markdown(res.get("answer") or "_本次没有生成回答内容。_")
            if res.get("score") and (res.get("score") or {}).get("items"):
                with st.expander("🎯 候选评分与推荐（可换一个参考项目重新生成）", expanded=False):
                    st.markdown(res["score"].get("summary") or "")
                    draw_score_cards(res["score"]["items"])
                    render_score_buttons(res)
            if res.get("sources"):
                st.markdown(f"#### 🔗 引用来源 · {len(res['sources'])}")
                draw_cards(res["sources"])
        else:
            extra = ""
            if res.get("notes"):
                extra += f" · 🎓 参考经验 {len(res['notes'])} 张"
            if res.get("notes_saved"):
                extra += " · 已存为经验卡片"
            prefix = "🎓 教学 · " if mode == "teach" else ""
            st.caption(f"{prefix}问题：{res['query']} · 用时 {res['elapsed']}s{extra}{tok_note}")
            if res["error"]:
                st.error(res["error"])
            st.markdown(res["answer"] or "_本次没有生成回答内容。_")
            if res["sources"]:
                st.markdown(f"#### 🔗 引用来源 · {len(res['sources'])}")
                draw_cards(res["sources"])
    with col_side:
        st.markdown("##### 🧭 Agent 调用轨迹")
        st.markdown(trace_html(res["trace"]), unsafe_allow_html=True)


pending_code = st.session_state.pop("pending_code", None)
if pending_code:
    st.session_state.pop("selected_history", None)
    st.session_state.pop("last", None)
    run_query(
        pending_code.get("query") or "",
        "code",
        refs=pending_code.get("refs") or [],
        score_payload=pending_code.get("score"),
        code_label=pending_code.get("label") or "",
    )
elif submitted and query.strip():
    st.session_state.pop("selected_history", None)
    st.session_state.pop("last", None)
    if mode == "score" and st.session_state.get("code_mode_active") and st.session_state.get("conversation"):
        # 在「打分选型」页签下继续追问写代码的结果：沿用上次选定的参考仓库
        run_query(
            query.strip(),
            "code",
            refs=st.session_state.get("code_refs") or [],
            score_payload=st.session_state.get("code_score"),
        )
    else:
        run_query(query.strip(), mode)
elif st.session_state.pop("auto_run", False) and query.strip():
    st.session_state.pop("selected_history", None)
    st.session_state.pop("last", None)
    run_query(query.strip(), mode)
else:
    selected = st.session_state.get("selected_history")
    hist_item = next((h for h in st.session_state.get("history", []) if h.get("id") == selected), None)
    if hist_item is not None:
        # 回看历史记录时同时恢复当时的对话上下文，方便接着追问
        st.session_state["conversation"] = hist_item.get("conversation") or (
            []
            if hist_item.get("mode") == "score"
            else [{"query": hist_item.get("query", ""), "answer": hist_item.get("answer", "")}]
        )
        if hist_item.get("mode") == "code":
            st.session_state["code_mode_active"] = True
            st.session_state["code_refs"] = hist_item.get("refs") or []
            st.session_state["code_score"] = hist_item.get("score")
        render_last(hist_item)
    elif "last" in st.session_state:
        render_last(st.session_state["last"])
    else:
        st.info("在左侧选择一条历史问答，或在上方输入问题开始搜索。")
