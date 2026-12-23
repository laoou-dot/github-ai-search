"""经验卡片（教学记忆）：把一次教学回答压缩成短卡片，下次同类问题直接复用。

目的：用户问到相似主题时，AI 不必重新搜索、反复读 README/源码，直接基于卡片作答，
既省 token 也省时间。卡片只保存提炼后的要点（思路、步骤、参考仓库），不保存整篇回答。
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

import config

LESSONS_FILE = Path(config.BASE_DIR) / "data" / "lessons.json"
LESSON_LIMIT = 80

_CN_STOP = {
    "怎么", "如何", "实现", "项目", "一个", "可以", "这个", "那个", "需要", "什么",
    "哪些", "使用", "我们", "自己", "然后", "以及", "或者", "就是", "如果", "我想",
    "想要", "帮我", "教我", "请问", "有没有", "应该", "为什么", "能不", "不能",
    "的话", "一下", "关于", "通过", "进行", "代码", "参考",
}
_EN_STOP = {
    "the", "and", "for", "with", "how", "to", "of", "in", "on", "a", "an", "is",
    "are", "can", "do", "does", "my", "me", "i", "you", "it", "this", "that",
}
# 教学回答里的固定章节名，不当作「步骤」存进卡片
_GENERIC_HEADINGS = {
    "一句话思路", "可参考的开源项目", "实现步骤", "最小代码骨架", "常见坑", "下一步",
    "常见坑 & 下一步", "常见坑&下一步", "总结", "参考项目", "推荐项目", "前置知识",
}


def _plain(text: str) -> str:
    """去掉 Markdown 标记，得到干净的纯文本。"""
    text = re.sub(r"```[\s\S]*?```", " ", text or "")
    text = re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)", r"\1", text)
    text = re.sub(r"\[\d{1,3}\]", "", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = text.replace("**", "").replace("__", "")
    return re.sub(r"\s+", " ", text).strip()


def _tokens(text: str) -> list[str]:
    """极简关键词提取：中文取二元组，英文取 2 字母以上的单词。"""
    text = (text or "").lower()
    out: list[str] = []
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        for i in range(len(run) - 1):
            gram = run[i : i + 2]
            if gram not in _CN_STOP:
                out.append(gram)
    for word in re.findall(r"[a-z0-9][a-z0-9_.+-]{1,}", text):
        if word not in _EN_STOP:
            out.append(word)
    seen: set[str] = set()
    result = []
    for t in out:
        if t not in seen:
            seen.add(t)
            result.append(t)
    return result[:24]


def load() -> list[dict[str, Any]]:
    try:
        data = json.loads(LESSONS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def save(cards: list[dict[str, Any]]) -> None:
    try:
        LESSONS_FILE.parent.mkdir(parents=True, exist_ok=True)
        LESSONS_FILE.write_text(json.dumps(cards, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def _extract_summary(answer: str) -> str:
    lines = (answer or "").splitlines()
    para: list[str] = []
    started = False
    for raw in lines:
        line = raw.strip()
        if not line:
            if started:
                break
            continue
        if line.startswith(("#", "-", "*", "```", "|", ">")) or re.match(r"^\d+[.、)]", line):
            if started:
                break
            continue
        started = True
        para.append(_plain(line))
    summary = " ".join(para).strip()
    if not summary:
        summary = _plain(" ".join(l for l in lines if l.strip()))[:200]
    return summary[:220]


def _extract_outline(answer: str) -> list[str]:
    headings: list[str] = []
    numbered: list[str] = []
    bullets: list[str] = []
    for raw in (answer or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("```"):
            continue
        m = re.match(r"^#{2,4}\s+(.+)$", line)
        if m:
            headings.append(_plain(m.group(1))[:80])
            continue
        m = re.match(r"^\d+[.、)]\s+(.+)$", line)
        if m:
            numbered.append(_plain(m.group(1))[:120])
            continue
        m = re.match(r"^[-*]\s+(.+)$", line)
        if m:
            bullets.append(_plain(m.group(1))[:120])
    outline = numbered[:6] + [h for h in headings if h not in _GENERIC_HEADINGS][:4]
    if len(outline) < 4:
        outline += bullets[: 6 - len(outline)]
    # 去重保序
    seen: set[str] = set()
    result = []
    for item in outline:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result[:8]


def _normalize_topic(text: str) -> str:
    return re.sub(r"\s+", "", (text or "").lower())


def add_card(query: str, answer: str, sources: list[dict[str, Any]] | None = None) -> str | None:
    """把一次成功的教学回答保存成卡片；内容太少或重复时返回 None。"""
    answer = (answer or "").strip()
    if len(answer) < 200:
        return None
    topic = query.strip()[:90]
    if not topic:
        return None
    summary = _extract_summary(answer)
    outline = _extract_outline(answer)
    if not summary and not outline:
        return None
    repos = [
        {"name": it.get("title", ""), "url": it.get("url", "")}
        for it in (sources or [])
        if it.get("kind") == "repo" and it.get("title") and it.get("url")
    ][:3]
    keywords = _tokens(topic)
    for line in outline[:4]:
        keywords += _tokens(line)
    keywords = list(dict.fromkeys(keywords))[:20]

    now = time.strftime("%Y-%m-%d %H:%M")
    card = {
        "id": int(time.time() * 1000),
        "topic": topic,
        "summary": summary,
        "outline": outline,
        "repos": repos,
        "keywords": keywords,
        "updated": now,
        "uses": 0,
    }

    cards = [c for c in load() if isinstance(c, dict)]
    norm = _normalize_topic(topic)
    kept: list[dict[str, Any]] = []
    for c in cards:
        if _normalize_topic(str(c.get("topic", ""))) == norm:
            card["id"] = c.get("id", card["id"])
            continue
        # 关键词高度重合视为同一主题，保留更新的卡片
        old_kw = set(c.get("keywords") or [])
        new_kw = set(keywords)
        if old_kw and new_kw and len(old_kw & new_kw) / max(1, min(len(old_kw), len(new_kw))) >= 0.75:
            continue
        kept.append(c)
    kept.insert(0, card)
    save(kept[:LESSON_LIMIT])
    return topic


def find_relevant(query: str, top_k: int = 2) -> list[dict[str, Any]]:
    """按关键词重合度找最相关的已有卡片，最多返回 top_k 张。"""
    cards = [c for c in load() if isinstance(c, dict)]
    if not cards:
        return []
    q_tokens = set(_tokens(query))
    q_norm = _normalize_topic(query)
    scored: list[tuple[float, str, dict[str, Any]]] = []
    for c in cards:
        c_tokens = set(c.get("keywords") or [])
        shared = len(q_tokens & c_tokens)
        score = float(shared)
        topic_norm = _normalize_topic(str(c.get("topic", "")))
        if topic_norm and (topic_norm in q_norm or q_norm in topic_norm):
            score += 5
        if score >= 3:
            scored.append((score, str(c.get("updated", "")), c))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [c for _, _, c in scored[:top_k]]


def render_for_prompt(cards: list[dict[str, Any]], max_chars: int = 1200) -> str:
    """把卡片压成一段给模型看的参考文本，限制总长度省 token。"""
    parts: list[str] = []
    used = 0
    for c in cards:
        lines = [f"【经验卡片】主题：{c.get('topic', '')}"]
        if c.get("summary"):
            lines.append(f"要点：{c['summary']}")
        if c.get("outline"):
            lines.append("步骤：" + " / ".join(c["outline"][:6]))
        if c.get("repos"):
            lines.append("参考仓库：" + "、".join(r.get("name", "") for r in c["repos"]))
        lines.append(f"（记录于 {c.get('updated', '')}，可能已过时，涉及版本/star 等事实请谨慎）")
        block = "\n".join(lines)
        if used + len(block) > max_chars:
            break
        parts.append(block)
        used += len(block)
    return "\n\n".join(parts)


def clear() -> None:
    save([])
