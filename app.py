"""GitHub AI 搜索 - FastAPI 后端。

核心链路（与课程里的 ReAct Agent 思路一致）：
    用户问题 -> DeepSeek 思考 -> 决定调用哪个 GitHub 工具 -> 执行工具拿真实数据
    -> 把结果回填给模型 -> 模型边想边答（流式输出）-> 前端渲染回答 + 来源卡片 + 调用轨迹

接口：
    GET  /            前端页面
    GET  /api/health  健康检查
    POST /api/chat    SSE 流式问答，body: {"query": "..."}
"""
from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import re
import sys
import threading
import time
from typing import Any, AsyncIterator

import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from openai import (
    AsyncOpenAI,
    APIConnectionError,
    APITimeoutError,
    AuthenticationError,
    RateLimitError,
)

import config
import env_probe
import lessons
from github_tools import TOOL_IMPL, TOOL_LABELS, TOOL_SCHEMAS, GitHubError

# 复用 Skill 里的仓库静态探测（依赖清单 / 示例 / GPU / API Key / 外部服务）
_SCOUT_SCRIPTS = config.BASE_DIR / "skill" / "github-repo-scout" / "scripts"
if str(_SCOUT_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCOUT_SCRIPTS))
try:
    import probe as repo_probe  # type: ignore
except Exception:  # pragma: no cover - Skill 目录缺失时降级为不做静态探测
    repo_probe = None
    logging.getLogger(__name__).warning("probe.py 不可用，跳过仓库静态门槛探测")

logging.basicConfig(level=logging.WARNING)

app = FastAPI(title="GitHub AI 搜索", version="1.0.0")
app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")

SYSTEM_PROMPT = """你是「GitHub AI 搜索」助手，帮用户用自然语言发现 GitHub 上的开源仓库、项目和社区讨论。

工作规则：
1. 必须先调用工具获取真实数据，绝不允许凭记忆编造项目、star 数或链接。
2. 把用户的中文需求提炼成精准的英文检索关键词。通常调用 1 次 search_repositories（limit 取 8）就足够回答；只有当结果明显跑偏时才换关键词补搜一次，整个回答最多调用工具 2 次。
3. 只有当用户想了解社区讨论、踩坑或报错时才调用 search_issues；只有当用户点名了某个具体仓库并想深入了解时才调用 get_repo_readme。
4. 调用工具前不要输出任何过渡语或思考过程（例如“我来搜索一下”），直接发起工具调用。
5. 多轮对话：对话历史里是之前几轮的问答。当用户本轮是在追问（例如“第 2 个怎么部署”“哪个更适合新手”“还有类似的吗”），要结合历史理解他指的是哪些项目；能直接基于历史回答就直接回答，需要新信息（如 README 细节、补充搜索）时再调用工具。
6. 最终回答使用中文 Markdown，结构建议：
   - 先用 2-3 句话给出总体结论与推荐方向；
   - 再用无序列表点评最值得看的 4-6 个项目：**项目名**（可点击链接）、star 数、主要语言、亮点与适合人群；
   - 最后用一句话给出选择建议。
   - 如果是简短追问，不必套用完整结构，直接、简洁地回答即可。
7. 引用工具结果时在相应句子末尾标注来源编号，格式如 [1]、[2]，编号必须严格对应本轮工具返回结果中的 ref 字段；对话历史中上一轮回答里的 [n] 属于上一轮的结果，不要在本轮直接沿用，只引用真正提到的项目。
8. 如果确实没有找到合适结果，要坦诚说明，并给出更精确的检索方向。回答保持简洁、信息密度高。"""

TEACH_PROMPT = """你是「GitHub AI 教学助手」。用户经常不太懂某个项目或功能该怎么实现，你要把 GitHub 上的真实开源项目当作教材，用参考代码和参考项目给出能照着动手的实现教学。

可用工具：
- search_repositories：找回参考价值的开源项目（英文关键词，sort 可选 stars 或 best-match）。
- get_repo_readme：读 README，了解整体流程、依赖与安装方式。
- get_repo_tree：查看仓库目录结构，找出入口文件、核心模块与配置文件。
- get_file_content：读取关键源码文件（默认前 120 行），用真实写法讲解实现；path 必须来自 get_repo_tree 的结果。
- search_issues：遇到具体报错、踩坑时再查。

工作规则：
1. 你教的是「用户怎么把东西做出来」，不是罗列项目。先想清楚用户要做的功能由哪几块组成，再决定搜什么。
2. 如果系统消息里附带了【经验卡片】，先看卡片是否已经覆盖主要思路和步骤：能覆盖就直接基于卡片组织回答，必要时最多再调用 1 轮工具（1-2 个）核对或补充，然后直接作答；只有卡片明显与问题无关时才忽略它正常检索。不要在卡片内容足够时重复搜索，这正是节省 token 的方式。
3. 工具总调用次数控制在 5 次以内；同一轮可以并行调用多个工具（例如同时 get_repo_readme 和 get_repo_tree）。调用工具前不要输出任何过渡语。
4. 只根据工具真实返回的内容讲代码：引用片段必须来自 get_file_content 的读取结果，并注明「参考自 owner/repo: path」；不要编造不存在的文件路径、函数名或 API。代码片段保持简短（≤25 行），长文件只讲关键部分。
5. 最终回答使用中文 Markdown，固定使用下面的结构（没有内容的章节可省略）：
   ## 一句话思路
   ## 可参考的开源项目
   （2-3 个，列出仓库名（可点击链接）、star 数、语言、为什么适合当参考、可以从它身上学什么，句末标 [n] 引用）
   ## 实现步骤
   （3-6 步有序列表，每步写清：做什么 → 放在哪个文件/模块 → 可参考 owner/repo 的哪个路径）
   ## 最小代码骨架
   （30 行以内的简化代码块或伪代码，注释标明参考来源；语言与用户要做的项目一致）
   ## 常见坑 & 下一步
   （2-4 条，像老师提醒学生一样具体）
6. 引用编号 [n] 必须严格对应本轮工具返回的 ref 字段，只引用真正提到的项目；历史对话或经验卡片里的项目直接写名称/链接，不要使用 [n]，也不要沿用上一轮的编号。
7. 回答控制在 1000 字以内（代码块不计），语气像耐心的老师，先讲主线再讲细节，不要堆砌术语。用户追问细节时（例如“第 2 步具体怎么写”），结合历史直接讲那一部分，不必重讲全部。"""


SCORE_PROMPT = """你是「GitHub 选型评审助手」。用户想实现某个需求或学习某个功能，需要先从 GitHub 上找几个候选开源项目并打分，最终由用户决定参考哪一个来写代码。

当前日期：{today}

工作规则：
1. 把用户的中文需求提炼成精准的英文检索关键词，调用 search_repositories（limit 取 8，sort 优先 stars 或 best-match）。如果第一轮结果不贴合，可以换一组关键词再搜一次；最多调用 2 轮工具。
2. 从结果中挑出最相关的 3-4 个仓库，调用 get_repo_readme 读取 README（判断功能是否匹配、文档质量、上手难度）。同一轮可以并行调用多个工具。
3. 你不需要写用户看的回答，也不要输出正文或过渡语；收集完信息后直接停止调用工具即可，系统会自动为候选项目打分。
4. 只能依据工具返回的真实数据，不要编造仓库。"""

SCORE_JSON_PROMPT = """你是开源项目选型评审专家。根据候选仓库的元数据（含 README 摘要、runnability 静态探测结果）和用户本机环境（用户环境），针对用户需求为每个候选打分、点评并给出推荐。

评分维度（满分 100）：
- fit 需求匹配度（0-30）：功能是否正好覆盖用户要做的需求
- popularity 热度与口碑（0-20）：star / fork 量级
- activity 维护活跃度（0-20）：最近更新时间、是否仍在维护
- learnability 易读与教学价值（0-15）：文档清晰度、代码规模与结构是否适合当参考
- usability 易上手度（0-15）：依赖复杂度、是否容易跑起来（越容易得分越高）

runnability 字段（由脚本静态读取依赖清单/README 得到）的使用方法：
- effort=low、依赖少、有示例、安装命令明确 → usability 可给高分；
- requires_gpu=true、requires_api_key=true、external_services 非空、dep_weight=heavy、effort=high → usability 应明显扣分；
- 这些隐藏门槛（GPU / API Key / Docker 等外部服务 / 重依赖）必须写进对应候选的 risks，不要漏报。

用户环境（用户环境）的使用方法：
- usability 要结合用户本机环境判断：例如用户环境 gpu.available=false 而项目 requires_gpu=true，应扣分并在 risks 写「你本机没有 GPU，需要云端或换项目」；
- 用户没有 Docker 而项目依赖外部服务、缺少某个 API Key、重依赖未安装，都应在 risks 里明确写出缺什么；
- 如果用户环境已经具备（有 GPU / 有 Docker / 已配置对应 Key / 已装重依赖），不要误报为风险，可在 pros 里提一句。

输出必须是合法 JSON（不要 Markdown 代码块、不要额外文字）：
{"summary":"2-3 句总体结论：哪个最值得参考、还有什么需要注意","recommended":"owner/name","candidates":[{"repo":"owner/name","fit":24,"popularity":16,"activity":18,"learnability":12,"usability":10,"reason":"1-2 句：为什么推荐或不推荐","pros":["优点1","优点2"],"risks":["风险或注意点1"],"best_for":"适合什么人/场景"}]}

规则：
1. candidates 只能从给定候选中选择，按你给出的总分从高到低排列，取 3-5 个；不足 3 个就按实际数量返回。
2. 分数要有区分度，不要都给满分；每项分数不得超过对应维度上限。
3. recommended 必须是 candidates 里的 repo。
4. 点评要具体，结合用户需求说明能参考它做什么，不要空话。"""

CODE_PROMPT = """你是「GitHub AI 编程助手」。用户已经看过候选项目评分，选定了参考仓库，让你参考它来写代码。

用户需求：{query}
已选定的参考仓库：{refs}
当前日期：{today}

工作规则：
1. 只参考用户选定的仓库，不要再搜索其他项目（你也没有搜索工具）。
2. 第一轮并行调用 get_repo_tree 和 get_repo_readme；第二轮最多读取 2-3 个最关键的源码文件（get_file_content，max_lines 不超过 120），优先入口文件、核心逻辑和配置。整个回答最多调用 4 次工具。
3. 调用工具前不要输出任何过渡语。工具结果里如果已经有之前缓存的内容，直接使用，不要重复调用。
4. 最终回答使用中文 Markdown，结构如下：
   ## 参考要点
   列出读了哪些文件（repo: path），各学到了什么关键做法，2-4 条，不要大段贴源码
   ## 代码实现
   给出可直接运行的最小实现（完整代码块，控制在 120 行以内，语言与用户需求一致）；注释里用「参考 owner/repo: path」标明出处
   ## 怎么运行 / 验证
   3-5 步
   ## 注意事项 & 可以继续加什么
   2-3 条
5. 代码必须基于真实读到的内容，不编造不存在的文件或 API；如果参考仓库与需求不太匹配，要直说并给出更合适的做法。
6. 回答简洁（1000 字以内，代码块不计），不要重复用户已经知道的背景。"""

CODE_DIRECT_PROMPT = """你是「GitHub AI 编程助手」。用户选择不让 AI 参考任何仓库，希望你直接根据自身知识写出代码（不查询 GitHub，省 token）。

用户需求：{query}

工作规则：
1. 不要假装读过任何 GitHub 仓库，也不要引用具体项目的文件路径。
2. 直接用中文 Markdown 输出：
   ## 实现思路
   （2-4 条）
   ## 代码实现
   （完整可运行的最小实现，控制在 120 行以内）
   ## 怎么运行 / 验证
   ## 注意事项 & 可以扩展的方向
3. 回答简洁（1000 字以内，代码块不计）。"""

# 搜索模式与教学模式暴露给模型的工具不同：搜索模式保持轻量，教学/读源码工具只在教学模式出现
_SEARCH_TOOL_NAMES = {"search_repositories", "search_issues", "get_repo_readme", "search_code"}
_TEACH_TOOL_NAMES = {
    "search_repositories", "search_issues", "get_repo_readme",
    "get_repo_tree", "get_file_content", "search_code",
}
_SCORE_TOOL_NAMES = {"search_repositories", "get_repo_readme"}
_CODE_TOOL_NAMES = {"get_repo_readme", "get_repo_tree", "get_file_content"}
SEARCH_TOOL_SCHEMAS = [t for t in TOOL_SCHEMAS if t["function"]["name"] in _SEARCH_TOOL_NAMES]
TEACH_TOOL_SCHEMAS = [t for t in TOOL_SCHEMAS if t["function"]["name"] in _TEACH_TOOL_NAMES]
SCORE_TOOL_SCHEMAS = [t for t in TOOL_SCHEMAS if t["function"]["name"] in _SCORE_TOOL_NAMES]
CODE_TOOL_SCHEMAS = [t for t in TOOL_SCHEMAS if t["function"]["name"] in _CODE_TOOL_NAMES]

# 评分维度：key 与模型输出字段一致，max 为满分
SCORE_DIMENSIONS = [
    {"key": "fit", "label": "需求匹配", "max": 30},
    {"key": "popularity", "label": "热度口碑", "max": 20},
    {"key": "activity", "label": "维护活跃", "max": 20},
    {"key": "learnability", "label": "易读/教学价值", "max": 15},
    {"key": "usability", "label": "易上手", "max": 15},
]

# 工具结果进程内缓存：同一问题在 10 分钟内重复出现时不再请求 GitHub，直接复用结果
_TOOL_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_TOOL_CACHE_TTL = 600.0
_CACHEABLE_TOOLS = {"search_repositories", "search_issues", "get_repo_readme", "get_repo_tree", "get_file_content", "search_code"}


def _tool_cache_key(name: str, args: dict[str, Any]) -> str:
    return name + "|" + json.dumps(args, ensure_ascii=False, sort_keys=True)


# ---------- 检索偏好：前端可选的排序方式与时间范围 ----------
VALID_SORTS = ("stars", "updated", "best-match")
SORT_LABELS = {
    "stars": "按星标数从高到低",
    "updated": "按最近更新时间从新到旧",
    "best-match": "按 GitHub 相关度综合排序",
}
RECENT_CHOICES = {0: "不限", 180: "近半年", 365: "近一年", 730: "近两年"}


def _parse_search_opts(body: dict[str, Any]) -> dict[str, Any]:
    """校验前端传来的 sort / recent（天数），空值表示不干预（沿用模型自己的选择）。"""
    raw_sort = str(body.get("sort") or "").strip().lower()
    sort = raw_sort if raw_sort in VALID_SORTS else ""
    try:
        recent = int(body.get("recent") or 0)
    except (TypeError, ValueError):
        recent = 0
    recent = max(0, min(recent, 3650))
    pushed_since = ""
    if recent:
        pushed_since = time.strftime("%Y-%m-%d", time.localtime(time.time() - recent * 86400))
    return {"sort": sort, "recent": recent, "pushed_since": pushed_since}


def _apply_search_prefs(name: str, args: dict[str, Any], opts: dict[str, Any] | None) -> dict[str, Any]:
    """在工具层强制应用排序与时间偏好，避免模型自行改掉用户的选择。"""
    if name != "search_repositories" or not opts:
        return args
    sort = opts.get("sort") or ""
    since = opts.get("pushed_since") or ""
    if not sort and not since:
        return args
    out = dict(args)
    if sort:
        out["sort"] = sort
    if since:
        q = str(out.get("query") or "").strip()
        if "pushed:" not in q and "created:" not in q:
            out["query"] = (q + f" pushed:>{since}").strip()
    return out


def _search_pref_note(opts: dict[str, Any] | None) -> str:
    """把用户选择写进系统提示，让模型解释结果范围且不自行改动。"""
    if not opts:
        return ""
    parts: list[str] = []
    if opts.get("sort"):
        parts.append("排序=" + SORT_LABELS.get(opts["sort"], opts["sort"]))
    if opts.get("pushed_since"):
        parts.append(f"时间={opts.get('recent')} 天内有推送（pushed:>{opts['pushed_since']}）")
    if not parts:
        return ""
    return (
        "\n\n---\n【用户检索偏好】" + "；".join(parts) + "。"
        "工具层已按此偏好强制过滤 search_repositories 的结果（sort 与 pushed 条件自动生效），"
        "不要在 query 里重复添加时间限定，也不要更改排序；只在最终回答开头用一句话说明本次结果的排序方式与时间范围，中间轮次不要重复说明。"
    )


def _history_messages(history: Any) -> list[dict[str, str]]:
    """把前端传来的多轮历史整理成 OpenAI 消息格式（只取最近 6 轮，控制 token）。"""
    messages: list[dict[str, str]] = []
    if not isinstance(history, list):
        return messages
    for turn in history[-6:]:
        if not isinstance(turn, dict):
            continue
        q = str(turn.get("query") or "").strip()
        a = str(turn.get("answer") or "").strip()
        if not q or not a:
            continue
        messages.append({"role": "user", "content": q[:1000]})
        messages.append({"role": "assistant", "content": a[:2500]})
    return messages

client: AsyncOpenAI | None = None


def get_client() -> AsyncOpenAI:
    global client
    if client is None:
        client = AsyncOpenAI(
            api_key=config.DEEPSEEK_API_KEY,
            base_url=config.DEEPSEEK_BASE_URL,
            timeout=120.0,
            max_retries=2,
            # 部分环境里 brotli/brotlicffi 版本较旧，与 HTTP 客户端的 Brotli 解压不兼容
            # （报错：Decompressor.decompress() got an unexpected keyword argument 'output_buffer_limit'）。
            # 显式声明只接受 gzip/deflate，服务端就不会返回 br 压缩，从根上绕开该问题。
            default_headers={"Accept-Encoding": "gzip, deflate"},
        )
    return client


def sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def friendly_error(exc: Exception) -> str:
    """把底层网络/鉴权异常翻译成用户看得懂的提示（APITimeoutError 是 APIConnectionError 的子类，需先判断）。"""
    if isinstance(exc, APITimeoutError):
        return "服务出错：模型响应超时，请稍后重试，或把问题描述得更具体一些。"
    if isinstance(exc, APIConnectionError):
        return "服务出错：连接模型服务失败（网络抖动或代理异常）。已自动重试仍失败，请等几秒后再点一次搜索。"
    if isinstance(exc, RateLimitError):
        return "服务出错：模型接口限流（429），请等几十秒后再试。"
    if isinstance(exc, AuthenticationError):
        return "服务出错：模型 API Key 无效或已过期，请检查 .env 中的 DEEPSEEK_API_KEY。"
    return f"服务出错：{exc.__class__.__name__}: {exc}"


# 最后一轮（不再提供工具）时追加的提醒：有些模型会忍不住继续输出工具调用标记
FINAL_ROUND_HINT = (
    "现在必须直接输出最终的中文 Markdown 回答，只基于已经拿到的工具结果和上下文作答；"
    "不要再调用任何工具，也不要输出任何工具调用标记（如 DSML、invoke、parameter）或过渡语。"
)
FINAL_RETRY_HINT = (
    "你上一次的回复只输出了工具调用标记，没有正文。请立刻用中文 Markdown 直接回答问题，"
    "只基于已经拿到的工具结果，不要再输出任何工具调用标记。"
)

_MARKUP_MARKERS = (
    "<｜｜DSML｜｜",
    "<｜DSML｜｜",
    "<||DSML||",
    "<|DSML|",
    "<｜tool▁",
    "<|tool▁",
)


def _strip_tool_markup(text: str) -> str:
    """清理模型偶发泄漏到正文里的工具调用标记（如 DeepSeek 的 DSML 标记），保留标记之前的正常内容。"""
    raw = text or ""
    cut = -1
    for marker in _MARKUP_MARKERS:
        idx = raw.find(marker)
        if idx != -1 and (cut == -1 or idx < cut):
            cut = idx
    if cut == -1 and "invoke" in raw and "parameter" in raw and "｜" in raw:
        # 兜底：没有完整标记前缀，但明显是 DSML 片段
        for kw in ("invoke", "parameter"):
            idx = raw.find(kw)
            if idx != -1:
                line_start = raw.rfind("\n", 0, idx)
                pos = max(0, line_start + 1)
                if cut == -1 or pos < cut:
                    cut = pos
    if cut != -1:
        raw = raw[:cut]
    return raw.strip()


async def _force_text_answer(messages: list[dict[str, Any]]) -> str:
    """强制模型再输出一次纯文本回答（不带工具，用于清理后内容为空的兜底）。"""
    try:
        resp = await get_client().chat.completions.create(
            model=config.DEEPSEEK_MODEL,
            messages=[*messages, {"role": "system", "content": FINAL_RETRY_HINT}],
            temperature=config.TEMPERATURE,
        )
        text = (resp.choices[0].message.content or "").strip() if resp.choices else ""
        return _strip_tool_markup(text)
    except Exception:
        logging.exception("force text answer failed")
        return ""


def _tool_payload_for_model(result: dict[str, Any]) -> str:
    """压缩工具结果再交给模型，减少 token 并突出 ref 编号。"""
    if not result.get("ok"):
        return json.dumps({"ok": False, "error": result.get("error", "工具调用失败")}, ensure_ascii=False)
    if "content" in result:  # get_repo_readme / get_file_content
        payload: dict[str, Any] = {
            "ok": True,
            "repo": result.get("repo"),
            "url": result.get("url"),
            "note": result.get("note"),
            "content": result.get("content", ""),
        }
        if result.get("path"):
            payload["path"] = result["path"]
        if result.get("lines"):
            payload["lines"] = result["lines"]
        if result.get("truncated"):
            payload["truncated"] = True
        return json.dumps(payload, ensure_ascii=False)
    if "paths" in result:  # get_repo_tree
        return json.dumps(
            {
                "ok": True,
                "repo": result.get("repo"),
                "branch": result.get("branch"),
                "note": result.get("note"),
                "paths": result.get("paths", []),
                "truncated": bool(result.get("truncated")),
            },
            ensure_ascii=False,
        )
    items = []
    for it in result.get("items", []):
        slim = {k: v for k, v in it.items() if v not in ("", None, [], 0)}
        items.append(slim)
    return json.dumps(
        {"ok": True, "note": result.get("note"), "total_count": result.get("total_count"), "items": items},
        ensure_ascii=False,
    )


def _new_usage() -> dict[str, int]:
    return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}


def _add_stream_usage(usage_acc: dict[str, int], chunk: Any) -> None:
    """流式响应里最后一帧会带 usage（需 stream_options.include_usage=True），累加起来。"""
    u = getattr(chunk, "usage", None)
    if not u:
        return
    usage_acc["prompt_tokens"] += int(getattr(u, "prompt_tokens", 0) or 0)
    usage_acc["completion_tokens"] += int(getattr(u, "completion_tokens", 0) or 0)
    usage_acc["total_tokens"] += int(getattr(u, "total_tokens", 0) or 0)


def _usage_event(usage_acc: dict[str, int]) -> dict[str, Any]:
    return {"type": "usage", **usage_acc}


async def _execute_tool(http: httpx.AsyncClient, name: str, args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """执行一个工具（含进程内缓存），返回 (结果, 是否命中缓存)。"""
    impl = TOOL_IMPL.get(name)
    result: dict[str, Any] | None = None
    cache_key: str | None = None
    cache_hit = False
    if name in _CACHEABLE_TOOLS:
        cache_key = _tool_cache_key(name, args)
        hit = _TOOL_CACHE.get(cache_key)
        if hit and time.time() - hit[0] < _TOOL_CACHE_TTL:
            result = copy.deepcopy(hit[1])
            result["note"] = (result.get("note") or "") + "（本次命中缓存，未重复请求 GitHub）"
            cache_hit = True

    if result is None:
        if impl is None:
            result = {"ok": False, "error": f"未知工具：{name}"}
        else:
            try:
                result = await impl(http, **args)
            except GitHubError as exc:
                result = {"ok": False, "error": str(exc)}
            except httpx.HTTPError as exc:
                result = {"ok": False, "error": f"请求 GitHub 失败：{exc.__class__.__name__}"}
            except Exception as exc:  # 工具参数异常等
                result = {"ok": False, "error": f"工具执行出错：{exc}"}
            if result.get("ok") and cache_key is not None:
                _TOOL_CACHE[cache_key] = (time.time(), copy.deepcopy(result))
    return result, cache_hit


_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def _clean_refs(refs: Any) -> list[dict[str, Any]]:
    """校验前端传来的「用户选定的参考仓库」，最多保留 3 个。"""
    out: list[dict[str, Any]] = []
    if not isinstance(refs, list):
        return out
    for r in refs[:3]:
        if not isinstance(r, dict):
            continue
        title = str(r.get("title") or r.get("repo") or "").strip().strip("/")
        if not _REPO_RE.match(title):
            continue
        out.append(
            {
                "title": title,
                "url": str(r.get("url") or f"https://github.com/{title}"),
                "stars": int(r.get("stars") or 0),
                "language": str(r.get("language") or ""),
                "updated_at": str(r.get("updated_at") or ""),
                "description": str(r.get("description") or "")[:160],
            }
        )
    return out


async def run_agent(
    query: str,
    history: list[dict[str, Any]] | None = None,
    mode: str = "search",
    refs: list[dict[str, Any]] | None = None,
    search_opts: dict[str, Any] | None = None,
) -> AsyncIterator[str]:
    """Agent 主循环：思考 -> 调工具 -> 再思考 -> 流式作答。

    history 为之前几轮的 [{"query": ..., "answer": ...}, ...]，用于多轮追问。
    mode：
      - "search"：找项目
      - "teach"：教学（找参考项目与代码，讲实现步骤，并积累经验卡片）
      - "code"：参考用户选定的仓库写代码（refs 为空则不让 AI 参考任何仓库，直接写）
    """
    if not config.DEEPSEEK_API_KEY:
        yield sse({"type": "error", "message": "未检测到 DEEPSEEK_API_KEY，请在 .env 或环境变量中配置后再试。"})
        return

    is_teach = mode == "teach"
    is_code = mode == "code"
    selected = _clean_refs(refs) if is_code else []
    today = time.strftime("%Y-%m-%d")

    if is_code:
        if selected:
            system_content = CODE_PROMPT.format(
                query=query,
                refs="、".join(r["title"] for r in selected),
                today=today,
            ) + "\n\n选定参考仓库元数据（来自 GitHub 实时检索）：" + json.dumps(selected, ensure_ascii=False)
            tool_schemas = CODE_TOOL_SCHEMAS
            max_rounds = config.MAX_CODE_ROUNDS
        else:
            system_content = CODE_DIRECT_PROMPT.format(query=query)
            tool_schemas = []
            max_rounds = 0
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_content},
            *_history_messages(history),
            {"role": "user", "content": query},
        ]
    else:
        system_content = TEACH_PROMPT if is_teach else SYSTEM_PROMPT
        tool_schemas = TEACH_TOOL_SCHEMAS if is_teach else SEARCH_TOOL_SCHEMAS
        max_rounds = config.MAX_TEACH_ROUNDS if is_teach else config.MAX_AGENT_ROUNDS
        messages = [
            {"role": "system", "content": system_content + _search_pref_note(search_opts)},
            *_history_messages(history),
            {"role": "user", "content": query},
        ]

    # 教学模式：命中过往的经验卡片时注入上下文，让模型优先复用已有要点，少重复检索（省 token）
    if is_teach:
        cards = lessons.find_relevant(query)
        if cards:
            max_rounds = min(max_rounds, 1)  # 有卡片时最多只允许补 1 轮工具调用，然后直接作答
            messages[0]["content"] += (
                "\n\n---\n【经验卡片】以下是之前教学时提炼保存的要点（不是实时数据）：\n"
                + lessons.render_for_prompt(cards)
            )
            yield sse({"type": "notes", "used": len(cards), "titles": [c.get("topic", "") for c in cards]})

    next_ref = 1
    step_id = 0
    seen_refs: dict[str, int] = {}  # url -> ref，多轮搜索命中同一仓库时复用编号，避免卡片重复
    all_items: list[dict[str, Any]] = []
    answer_text = ""
    usage_acc = _new_usage()

    try:
        async with httpx.AsyncClient(timeout=config.GITHUB_TIMEOUT) as http:
            for round_idx in range(max_rounds + 1):
                allow_tools = round_idx < max_rounds
                kwargs: dict[str, Any] = {
                    "model": config.DEEPSEEK_MODEL,
                    "messages": messages,
                    "stream": True,
                    "stream_options": {"include_usage": True},
                    "temperature": config.TEMPERATURE,
                }
                if allow_tools:
                    kwargs["tools"] = tool_schemas
                    kwargs["tool_choice"] = "auto"
                else:
                    messages.append({"role": "system", "content": FINAL_ROUND_HINT})

                stream = await get_client().chat.completions.create(**kwargs)
                content_parts: list[str] = []
                tool_calls: dict[int, dict[str, str]] = {}

                async for chunk in stream:
                    _add_stream_usage(usage_acc, chunk)
                    if not chunk.choices:
                        continue
                    delta = chunk.choices[0].delta
                    if delta.content:
                        content_parts.append(delta.content)
                        yield sse({"type": "delta", "text": delta.content})
                    if delta.tool_calls:
                        for tc in delta.tool_calls:
                            slot = tool_calls.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
                            if tc.id:
                                slot["id"] = tc.id
                            if tc.function and tc.function.name:
                                slot["name"] = tc.function.name
                            if tc.function and tc.function.arguments:
                                slot["arguments"] += tc.function.arguments

                if not tool_calls:
                    raw_answer = "".join(content_parts)
                    cleaned = _strip_tool_markup(raw_answer)
                    if cleaned != raw_answer and raw_answer.strip():
                        # 已流式显示过带工具调用标记的文本，先撤回，再发送清理后的正文
                        yield sse({"type": "discard", "text": raw_answer})
                    answer_text = cleaned
                    if cleaned:
                        if cleaned != raw_answer:
                            yield sse({"type": "delta", "text": cleaned})
                    elif not allow_tools:
                        # 模型只输出工具调用标记、没有正文：再要求一次纯文本回答
                        retry_text = await _force_text_answer(messages)
                        if retry_text:
                            answer_text = retry_text
                            yield sse({"type": "delta", "text": retry_text})
                    break  # 模型给出了最终回答

                # 有的模型会先输出一句过渡语再调工具，这里通知前端把本轮过渡文字撤掉
                round_text = "".join(content_parts)
                if round_text.strip():
                    yield sse({"type": "discard", "text": round_text})

                # 1) 把「助手的工具调用意图」写回对话历史
                assistant_tool_calls = []
                ordered = [tool_calls[i] for i in sorted(tool_calls)]
                for slot in ordered:
                    assistant_tool_calls.append(
                        {
                            "id": slot["id"],
                            "type": "function",
                            "function": {"name": slot["name"], "arguments": slot["arguments"] or "{}"},
                        }
                    )
                messages.append(
                    {
                        "role": "assistant",
                        "content": round_text or None,
                        "tool_calls": assistant_tool_calls,
                    }
                )

                # 2) 依次执行工具，并把观察结果回填
                for slot in ordered:
                    step_id += 1
                    name = slot["name"]
                    try:
                        args = json.loads(slot["arguments"] or "{}")
                        if not isinstance(args, dict):
                            args = {}
                    except json.JSONDecodeError:
                        args = {}
                    args = _apply_search_prefs(name, args, search_opts)

                    yield sse(
                        {
                            "type": "tool_call",
                            "step": step_id,
                            "name": name,
                            "label": TOOL_LABELS.get(name, name),
                            "args": args,
                        }
                    )

                    result, _cache_hit = await _execute_tool(http, name, args)

                    # 3) 给每条检索结果分配引用编号 ref（同一 URL 复用旧编号），并通知前端渲染来源卡片
                    items = result.get("items") or []
                    if result.get("ok") and items:
                        for it in items:
                            key = it.get("url") or it.get("title") or ""
                            if key and key in seen_refs:
                                it["ref"] = seen_refs[key]
                            else:
                                it["ref"] = next_ref
                                if key:
                                    seen_refs[key] = next_ref
                                next_ref += 1
                        all_items.extend(items)

                    event: dict[str, Any] = {
                        "type": "tool_result",
                        "step": step_id,
                        "name": name,
                        "label": TOOL_LABELS.get(name, name),
                        "ok": bool(result.get("ok")),
                        "note": result.get("note", ""),
                        "error": result.get("error", ""),
                        "items": items,
                    }
                    if "content" in result:
                        event["readme"] = {
                            "repo": result.get("repo"),
                            "url": result.get("url"),
                            "path": result.get("path", ""),
                            "chars": len(result.get("content", "")),
                        }
                    yield sse(event)

                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": slot["id"],
                            "content": _tool_payload_for_model(result),
                        }
                    )

        # 教学模式：把本次回答提炼成经验卡片存下来，下一次相似问题可直接复用
        if is_teach and answer_text:
            saved_topic = lessons.add_card(query, answer_text, all_items)
            if saved_topic:
                yield sse({"type": "notes_saved", "topic": saved_topic})

        if usage_acc["total_tokens"]:
            yield sse(_usage_event(usage_acc))
        yield sse({"type": "done"})
    except Exception as exc:  # 模型/网络异常统一兜底
        logging.exception("agent error")
        yield sse({"type": "error", "message": friendly_error(exc)})


def _days_ago(date_text: str) -> int | None:
    try:
        d = time.strptime((date_text or "")[:10], "%Y-%m-%d")
        today = time.localtime()
        delta = (time.mktime((today.tm_year, today.tm_mon, today.tm_mday, 0, 0, 0, 0, 0, 0))
                 - time.mktime((d.tm_year, d.tm_mon, d.tm_mday, 0, 0, 0, 0, 0, 0)))
        return max(0, int(delta // 86400))
    except Exception:
        return None


def _parse_json_obj(text: str) -> Any:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"\{[\s\S]*\}", text)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                return None
    return None


def _fallback_candidates(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """模型评分 JSON 解析失败时的兜底：按 star 与最近更新做启发式排序。"""
    ranked = sorted(candidates, key=lambda x: (-(x.get("stars") or 0), x.get("updated_at") or ""))[:5]
    items: list[dict[str, Any]] = []
    for it in ranked:
        days = it.get("days_ago")
        popularity = max(4, min(20, 6 + int((it.get("stars") or 0) ** 0.5 / 14)))
        if days is None:
            activity = 10
        elif days <= 30:
            activity = 19
        elif days <= 180:
            activity = 15
        elif days <= 730:
            activity = 10
        else:
            activity = 5
        scores = {"fit": 20, "popularity": popularity, "activity": activity, "learnability": 10, "usability": 10}
        items.append(
            {
                **it,
                "scores": scores,
                "total": sum(scores.values()),
                "reason": "模型评分结果解析失败，这里按 star 数与最近更新时间给出参考排序。",
                "pros": ["star 数较高，社区验证充分"] if (it.get("stars") or 0) >= 1000 else ["可作为参考项目"],
                "risks": ["尚未结合 README 做深入评分，仅供参考"],
                "best_for": "",
            }
        )
    for idx, it in enumerate(items):
        it["recommended"] = idx == 0
    return items


def _normalize_scored(data: Any, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """校验模型给出的评分：仓库必须在候选池内、分数裁剪到维度上限、按总分排序。"""
    if not isinstance(data, dict):
        return []
    by_key = {c["title"].lower(): c for c in candidates}
    scored: dict[str, dict[str, Any]] = {}
    for rc in data.get("candidates") or []:
        if not isinstance(rc, dict):
            continue
        repo = str(rc.get("repo") or "").strip().strip("/")
        meta = by_key.get(repo.lower())
        if not meta or repo.lower() in scored:
            continue
        scores: dict[str, int] = {}
        for dim in SCORE_DIMENSIONS:
            try:
                v = int(round(float(rc.get(dim["key"], 0) or 0)))
            except Exception:
                v = 0
            scores[dim["key"]] = max(0, min(int(dim["max"]), v))
        pros = [str(x).strip()[:120] for x in (rc.get("pros") or []) if str(x).strip()][:3]
        risks = [str(x).strip()[:120] for x in (rc.get("risks") or []) if str(x).strip()][:3]
        scored[repo.lower()] = {
            **meta,
            "scores": scores,
            "total": sum(scores.values()),
            "reason": str(rc.get("reason") or "").strip()[:320],
            "pros": pros,
            "risks": risks,
            "best_for": str(rc.get("best_for") or "").strip()[:140],
        }
    items = sorted(scored.values(), key=lambda x: (-x["total"], -(x.get("stars") or 0)))[:5]
    if not items:
        return []
    rec = str(data.get("recommended") or "").strip().strip("/").lower()
    rec_key = rec if any(i["title"].lower() == rec for i in items) else items[0]["title"].lower()
    for it in items:
        it["recommended"] = it["title"].lower() == rec_key
    return items


async def run_score(
    query: str,
    history: list[dict[str, Any]] | None = None,
    search_opts: dict[str, Any] | None = None,
) -> AsyncIterator[str]:
    """打分选型模式。

    第一步（省 token 的关键）：只让模型做「搜仓库 + 读几个 README」的轻量检索，不让它写长回答；
    第二步：把候选的元数据 + README 摘要交给模型，用 JSON 模式按 5 个维度打分并点评；
    最后把结构化候选返回前端，由用户决定参考哪一个去写代码（或都不参考直接写）。
    """
    if not config.DEEPSEEK_API_KEY:
        yield sse({"type": "error", "message": "未检测到 DEEPSEEK_API_KEY，请在 .env 或环境变量中配置后再试。"})
        return

    today = time.strftime("%Y-%m-%d")
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SCORE_PROMPT.format(today=today) + _search_pref_note(search_opts)},
        *_history_messages(history),
        {"role": "user", "content": query},
    ]
    pool: dict[str, dict[str, Any]] = {}  # repo(lower) -> 候选元数据
    readmes: dict[str, str] = {}  # repo(lower) -> README 摘要（仅用于评分）
    refs_by_key: dict[str, int] = {}
    next_ref = 1
    step_id = 0
    usage_acc = _new_usage()

    try:
        async with httpx.AsyncClient(timeout=config.GITHUB_TIMEOUT) as http:
            # ---------- 第一步：轻量检索（最多 2 轮工具调用，不产出正文） ----------
            for _round in range(config.MAX_SCORE_TOOL_ROUNDS):
                stream = await get_client().chat.completions.create(
                    model=config.DEEPSEEK_MODEL,
                    messages=messages,
                    stream=True,
                    stream_options={"include_usage": True},
                    temperature=config.TEMPERATURE,
                    tools=SCORE_TOOL_SCHEMAS,
                    tool_choice="auto",
                )
                content_parts: list[str] = []
                tool_calls: dict[int, dict[str, str]] = {}
                async for chunk in stream:
                    _add_stream_usage(usage_acc, chunk)
                    if not chunk.choices:
                        continue
                    delta = chunk.choices[0].delta
                    if delta.content:
                        content_parts.append(delta.content)
                    if delta.tool_calls:
                        for tc in delta.tool_calls:
                            slot = tool_calls.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
                            if tc.id:
                                slot["id"] = tc.id
                            if tc.function and tc.function.name:
                                slot["name"] = tc.function.name
                            if tc.function and tc.function.arguments:
                                slot["arguments"] += tc.function.arguments

                if not tool_calls:
                    break  # 模型认为信息够了；这一步的正文直接丢弃，不展示给用户

                ordered = [tool_calls[i] for i in sorted(tool_calls)]
                messages.append(
                    {
                        "role": "assistant",
                        "content": "".join(content_parts) or None,
                        "tool_calls": [
                            {
                                "id": s["id"],
                                "type": "function",
                                "function": {"name": s["name"], "arguments": s["arguments"] or "{}"},
                            }
                            for s in ordered
                        ],
                    }
                )

                for slot in ordered:
                    step_id += 1
                    name = slot["name"]
                    try:
                        args = json.loads(slot["arguments"] or "{}")
                        if not isinstance(args, dict):
                            args = {}
                    except json.JSONDecodeError:
                        args = {}
                    args = _apply_search_prefs(name, args, search_opts)

                    yield sse(
                        {
                            "type": "tool_call",
                            "step": step_id,
                            "name": name,
                            "label": TOOL_LABELS.get(name, name),
                            "args": args,
                        }
                    )
                    result, _ = await _execute_tool(http, name, args)

                    if name == "search_repositories" and result.get("ok"):
                        for it in result.get("items") or []:
                            key = (it.get("title") or "").lower()
                            if not key:
                                continue
                            if key not in refs_by_key:
                                refs_by_key[key] = next_ref
                                next_ref += 1
                            it["ref"] = refs_by_key[key]
                            days = _days_ago(it.get("updated_at") or "")
                            entry = {
                                **it,
                                "days_ago": days,
                                "readme_used": False,
                            }
                            if key not in pool:
                                pool[key] = entry
                    if name == "get_repo_readme" and result.get("ok"):
                        repo_key = (result.get("repo") or "").lower()
                        if repo_key:
                            readmes[repo_key] = (result.get("content") or "")[:1000]
                            if repo_key in pool:
                                pool[repo_key]["readme_used"] = True

                    items = result.get("items") or []
                    event: dict[str, Any] = {
                        "type": "tool_result",
                        "step": step_id,
                        "name": name,
                        "label": TOOL_LABELS.get(name, name),
                        "ok": bool(result.get("ok")),
                        "note": result.get("note", ""),
                        "error": result.get("error", ""),
                        "items": items,
                    }
                    if "content" in result:
                        event["readme"] = {
                            "repo": result.get("repo"),
                            "url": result.get("url"),
                            "path": result.get("path", ""),
                            "chars": len(result.get("content", "")),
                        }
                    yield sse(event)
                    if "content" in result:
                        # 打分阶段只需要 README 要点，截短后再给模型，避免 4 个 README 占掉几千 token
                        tool_payload = json.dumps(
                            {
                                "ok": True,
                                "repo": result.get("repo"),
                                "content_excerpt": (result.get("content") or "")[:1200],
                                "note": result.get("note"),
                            },
                            ensure_ascii=False,
                        )
                    else:
                        tool_payload = _tool_payload_for_model(result)
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": slot["id"],
                            "content": tool_payload,
                        }
                    )

        if not pool:
            yield sse({"type": "error", "message": "没有检索到候选仓库，请换一种描述再试一次。"})
            return

        # ---------- 第二步：把候选项压成紧凑 JSON，让模型结构化打分 ----------
        candidates = list(pool.values())
        candidates.sort(key=lambda x: (0 if x.get("readme_used") else 1, -(x.get("stars") or 0)))
        candidates = candidates[:12]

        # ---------- 2.5 静态门槛探测 + 本机环境匹配 ----------
        # probe.py 只读仓库依赖清单/README（静态、不执行代码），给出依赖重量/示例/GPU/API Key/外部服务；
        # env_probe 只读本机环境（不返回任何密钥取值），两者对比得到「对你」的上手结论。
        env = await asyncio.to_thread(env_probe.collect)
        if repo_probe is not None:
            try:
                probes = await asyncio.to_thread(
                    repo_probe.probe_many,
                    [(c["title"], c.get("language") or "") for c in candidates],
                )
                for c in candidates:
                    run = repo_probe.compact(probes.get(c["title"].lower()))
                    c["runnability"] = run
                    c["env_fit"] = env_probe.match_run(run, env)
            except Exception:
                logging.exception("probe failed")
        for c in candidates:
            if not c.get("runnability"):
                c["runnability"] = {"effort": "unknown"}
                c["env_fit"] = env_probe.match_run(c["runnability"], env)

        scoring_input = []
        for c in candidates:
            entry = {
                "repo": c["title"],
                "stars": c.get("stars"),
                "forks": c.get("forks"),
                "language": c.get("language"),
                "updated_at": c.get("updated_at"),
                "days_since_update": c.get("days_ago"),
                "topics": c.get("topics"),
                "description": c.get("description"),
                "runnability": c.get("runnability") or {},
            }
            key = c["title"].lower()
            if key in readmes:
                entry["readme_excerpt"] = readmes[key]
            scoring_input.append(entry)

        data: Any = None
        score_messages: list[dict[str, Any]] = [
            {"role": "system", "content": SCORE_JSON_PROMPT},
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "用户需求": query,
                        "今天": today,
                        "用户环境": env_probe.compact(env),
                        "候选仓库": scoring_input,
                    },
                    ensure_ascii=False,
                ),
            },
        ]
        for attempt in range(2):
            resp = await get_client().chat.completions.create(
                model=config.DEEPSEEK_MODEL,
                messages=score_messages if attempt == 0 else [*score_messages, {"role": "user", "content": "上次输出不是合法 JSON，请只输出一个合法 JSON 对象。"}],
                response_format={"type": "json_object"},
                temperature=0.2,
                max_tokens=1800,
            )
            if getattr(resp, "usage", None):
                usage_acc["prompt_tokens"] += int(resp.usage.prompt_tokens or 0)
                usage_acc["completion_tokens"] += int(resp.usage.completion_tokens or 0)
                usage_acc["total_tokens"] += int(resp.usage.total_tokens or 0)
            data = _parse_json_obj(resp.choices[0].message.content if resp.choices else "")
            if isinstance(data, dict) and isinstance(data.get("candidates"), list):
                break

        items = _normalize_scored(data, candidates)
        if items:
            summary = str((data or {}).get("summary") or "").strip() or "已按综合评分从高到低列出候选项目，请选择要参考的一个。"
        else:
            items = _fallback_candidates(candidates)
            summary = "模型评分结果解析失败，已按 star 数与最近更新时间给出参考排序。"

        yield sse(
            {
                "type": "score_result",
                "summary": summary,
                "recommended": next((i["title"] for i in items if i.get("recommended")), ""),
                "dimensions": SCORE_DIMENSIONS,
                "items": items,
                "usage": usage_acc,
                "steps": step_id,
            }
        )
        if usage_acc["total_tokens"]:
            yield sse(_usage_event(usage_acc))
        yield sse({"type": "done"})
    except Exception as exc:
        logging.exception("score error")
        yield sse({"type": "error", "message": friendly_error(exc)})


@app.get("/")
async def index() -> FileResponse:
    # 禁止浏览器沿用旧版页面缓存（否则改版后仍看到旧布局/顶栏缺失）
    return FileResponse(
        config.STATIC_DIR / "index.html",
        headers={"Cache-Control": "no-cache, must-revalidate"},
    )


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {
        "ok": True,
        "model": config.DEEPSEEK_MODEL,
        "llm_ready": bool(config.DEEPSEEK_API_KEY),
        "github_token": bool(config.GITHUB_TOKEN),
        "tools": [t["function"]["name"] for t in TOOL_SCHEMAS],
        "modes": ["search", "teach", "score", "code"],
        "dimensions": SCORE_DIMENSIONS,
        "lessons": len(lessons.load()),
    }


# ---------- 网页端历史问答（服务端持久化到 data/web_history.json） ----------
_WEB_HISTORY_FILE = config.BASE_DIR / "data" / "web_history.json"
_WEB_HISTORY_LIMIT = 30
_WEB_HISTORY_LOCK = threading.RLock()


def _clip_text(value: Any, limit: int) -> str:
    return str(value or "")[:limit]


def _clean_history_record(rec: Any) -> dict[str, Any] | None:
    """只保留白名单字段并裁剪大小，避免把超大对象写进历史文件。"""
    if not isinstance(rec, dict):
        return None
    query = _clip_text(rec.get("query"), 500).strip()
    if not query:
        return None
    try:
        rid = int(rec.get("id") or 0)
    except (TypeError, ValueError):
        rid = 0
    if rid <= 0:
        rid = int(time.time() * 1000)
    mode = rec.get("mode") if rec.get("mode") in ("search", "teach", "score", "code") else "search"

    def clean_items(raw: Any, limit: int) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if not isinstance(raw, list):
            return out
        keep = ("kind", "title", "url", "repo", "state", "is_pr", "stars", "forks", "language", "updated_at", "description", "ref")
        for it in raw[:limit]:
            if isinstance(it, dict):
                out.append(
                    {k: (_clip_text(it.get(k), 600) if isinstance(it.get(k), str) else it.get(k)) for k in keep if k in it}
                )
        return out

    def clean_trace(raw: Any) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if not isinstance(raw, list):
            return out
        for t in raw[:30]:
            if not isinstance(t, dict):
                continue
            args = t.get("args") if isinstance(t.get("args"), dict) else {}
            try:
                args_txt = json.dumps(args, ensure_ascii=False)
            except Exception:
                args_txt = "{}"
            out.append(
                {
                    "step": t.get("step"),
                    "name": _clip_text(t.get("name"), 60),
                    "label": _clip_text(t.get("label"), 80),
                    "args": args if len(args_txt) <= 2000 else {"_truncated": args_txt[:2000]},
                    "status": _clip_text(t.get("status"), 20),
                    "count": t.get("count"),
                    "error": _clip_text(t.get("error"), 300),
                }
            )
        return out

    score = rec.get("score")
    if isinstance(score, dict):
        try:
            if len(json.dumps(score, ensure_ascii=False)) > 120000:
                score = None
        except Exception:
            score = None
    else:
        score = None

    try:
        elapsed = round(float(rec.get("elapsed") or 0), 1)
    except (TypeError, ValueError):
        elapsed = 0.0
    usage = rec.get("usage") if isinstance(rec.get("usage"), dict) else None
    if usage is not None:
        usage = {k: int(usage.get(k) or 0) for k in ("prompt_tokens", "completion_tokens", "total_tokens")}
    turns: list[dict[str, str]] = []
    if isinstance(rec.get("turns"), list):
        for t in rec["turns"][:6]:
            if isinstance(t, dict):
                turns.append({"query": _clip_text(t.get("query"), 500), "answer": _clip_text(t.get("answer"), 6000)})
    notes_raw = rec.get("notesUsed")
    notes_used = [_clip_text(x, 100) for x in notes_raw[:5]] if isinstance(notes_raw, list) else []
    try:
        recent = max(0, min(int(rec.get("recent") or 0), 3650))
    except (TypeError, ValueError):
        recent = 0

    return {
        "id": rid,
        "query": query,
        "mode": mode,
        "answer": _clip_text(rec.get("answer"), 30000),
        "sources": clean_items(rec.get("sources"), 20),
        "trace": clean_trace(rec.get("trace")),
        "score": score,
        "scoreQuery": _clip_text(rec.get("scoreQuery"), 500),
        "refs": clean_items(rec.get("refs"), 3),
        "notesUsed": notes_used,
        "usage": usage,
        "elapsed": elapsed,
        "time": _clip_text(rec.get("time"), 32),
        "turns": turns,
        "sort": _clip_text(rec.get("sort"), 20),
        "recent": recent,
    }


def _read_web_history_unlocked() -> list[dict[str, Any]]:
    try:
        if _WEB_HISTORY_FILE.is_file():
            data = json.loads(_WEB_HISTORY_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [r for r in data if isinstance(r, dict)][:_WEB_HISTORY_LIMIT]
    except Exception:
        logging.exception("读取网页端历史失败")
    return []


def _write_web_history_unlocked(items: list[dict[str, Any]]) -> None:
    _WEB_HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = _WEB_HISTORY_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(items[:_WEB_HISTORY_LIMIT], ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, _WEB_HISTORY_FILE)


def _list_web_history() -> list[dict[str, Any]]:
    with _WEB_HISTORY_LOCK:
        return _read_web_history_unlocked()


def _add_web_history(rec: dict[str, Any]) -> list[dict[str, Any]]:
    with _WEB_HISTORY_LOCK:
        items = [r for r in _read_web_history_unlocked() if str(r.get("id")) != str(rec["id"])]
        items.insert(0, rec)
        items = items[:_WEB_HISTORY_LIMIT]
        _write_web_history_unlocked(items)
        return items


def _delete_web_history(item_id: str) -> list[dict[str, Any]]:
    with _WEB_HISTORY_LOCK:
        items = [r for r in _read_web_history_unlocked() if str(r.get("id")) != str(item_id)]
        _write_web_history_unlocked(items)
        return items


def _clear_web_history() -> None:
    with _WEB_HISTORY_LOCK:
        _write_web_history_unlocked([])


@app.get("/api/history")
async def history_list() -> dict[str, Any]:
    """网页端历史问答（服务端保存，换浏览器/清缓存也不丢）。"""
    items = await asyncio.to_thread(_list_web_history)
    return {"ok": True, "items": items, "limit": _WEB_HISTORY_LIMIT}


@app.post("/api/history")
async def history_add(body: dict[str, Any]) -> dict[str, Any]:
    rec = _clean_history_record(body)
    if rec is None:
        return {"ok": False, "error": "记录无效：缺少 query"}
    items = await asyncio.to_thread(_add_web_history, rec)
    return {"ok": True, "count": len(items), "id": rec["id"]}


@app.delete("/api/history")
async def history_clear() -> dict[str, Any]:
    await asyncio.to_thread(_clear_web_history)
    return {"ok": True}


@app.delete("/api/history/{item_id}")
async def history_delete(item_id: str) -> dict[str, Any]:
    items = await asyncio.to_thread(_delete_web_history, item_id)
    return {"ok": True, "count": len(items)}


@app.get("/api/env")
async def env_info(refresh: int = 0) -> dict[str, Any]:
    """本机环境探测结果（不含任何密钥取值），前端用来展示「本机环境」并解释上手难度。"""
    return await asyncio.to_thread(env_probe.collect, bool(refresh))


@app.post("/api/chat")
async def chat(body: dict[str, Any]) -> StreamingResponse:
    query = str(body.get("query", "")).strip()
    if not query:
        query = "有什么值得关注的开源大模型应用项目？"
    history = body.get("history") if isinstance(body.get("history"), list) else []
    raw_mode = body.get("mode")
    mode = raw_mode if raw_mode in ("teach", "score", "code") else "search"
    search_opts = _parse_search_opts(body)

    if mode == "score":
        stream = run_score(query[:500], history, search_opts)
    else:
        refs = body.get("refs") if isinstance(body.get("refs"), list) else []
        stream = run_agent(query[:500], history, mode, refs, search_opts)
    return StreamingResponse(
        stream,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


if __name__ == "__main__":
    uvicorn.run(app, host=config.HOST, port=config.PORT, log_level="warning")
