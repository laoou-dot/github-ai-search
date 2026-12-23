"""GitHub 搜索工具集：给 Agent 调用的真实工具（Function Calling）。

每个工具做两件事：
1. 调用 GitHub REST API 拿到真实数据；
2. 把结果整理成紧凑、统一的结构，既方便大模型阅读，也方便前端渲染卡片。
"""
from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

import config


class GitHubError(Exception):
    """带友好提示的 GitHub API 错误。"""


def _headers(raw: bool = False) -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json",
        "User-Agent": "github-ai-search",
        "X-GitHub-Api-Version": "2022-11-28",
        # 不协商 br 压缩，避免旧版 brotli 解压库与 HTTP 客户端不兼容
        "Accept-Encoding": "identity",
    }
    if config.GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {config.GITHUB_TOKEN}"
    return headers


def _raise_for_status(resp: httpx.Response) -> None:
    if resp.status_code < 400:
        return
    if resp.status_code in (403, 429):
        remaining = resp.headers.get("x-ratelimit-remaining", "0")
        if remaining == "0":
            raise GitHubError(
                "GitHub API 请求次数已达上限（未登录搜索限速 10 次/分钟）。"
                "请等待约 1 分钟后重试，或在 .env 中配置 GITHUB_TOKEN 提高限额。"
            )
        raise GitHubError("GitHub API 暂时拒绝了请求（403/429），请稍后重试。")
    if resp.status_code == 401:
        raise GitHubError("GitHub Token 无效，请检查 .env 中的 GITHUB_TOKEN。")
    if resp.status_code == 422:
        raise GitHubError("搜索关键词不合法（422），请换一种说法再试。")
    raise GitHubError(f"GitHub API 返回错误：HTTP {resp.status_code}")


def _short(text: str | None, limit: int) -> str:
    text = (text or "").replace("\r", " ").replace("\n", " ").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _normalize_repo(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": "repo",
        "title": item.get("full_name", ""),
        "url": item.get("html_url", ""),
        "description": _short(item.get("description"), 180),
        "stars": item.get("stargazers_count", 0),
        "forks": item.get("forks_count", 0),
        "language": item.get("language") or "",
        "topics": (item.get("topics") or [])[:5],
        "updated_at": (item.get("pushed_at") or item.get("updated_at") or "")[:10],
        "avatar": (item.get("owner") or {}).get("avatar_url", ""),
        "homepage": item.get("homepage") or "",
    }


def _normalize_issue(item: dict[str, Any]) -> dict[str, Any]:
    repo_url = item.get("repository_url", "")
    repo = repo_url.replace(f"{config.GITHUB_API}/repos/", "") if repo_url else ""
    return {
        "kind": "issue",
        "title": item.get("title", ""),
        "url": item.get("html_url", ""),
        "repo": repo,
        "state": item.get("state", "open"),
        "is_pr": "pull_request" in item,
        "comments": item.get("comments", 0),
        "created_at": (item.get("created_at") or "")[:10],
        "description": _short(item.get("body"), 160),
        "labels": [lb.get("name", "") for lb in (item.get("labels") or [])][:4],
    }


async def search_repositories(
    client: httpx.AsyncClient,
    query: str,
    language: str = "",
    sort: str = "stars",
    limit: int = 8,
) -> dict[str, Any]:
    """按关键词搜索 GitHub 仓库，默认按 star 数排序。"""
    q = query.strip()
    if language.strip():
        q = f"{q} language:{language.strip()}"
    params: dict[str, Any] = {"q": q, "per_page": max(1, min(int(limit), 10))}
    if sort in ("stars", "forks", "updated"):
        params["sort"] = sort
        params["order"] = "desc"
    resp = await client.get(f"{config.GITHUB_API}/search/repositories", params=params, headers=_headers())
    _raise_for_status(resp)
    data = resp.json()
    items = [_normalize_repo(it) for it in data.get("items", [])]
    return {
        "ok": True,
        "total_count": data.get("total_count", len(items)),
        "items": items,
        "note": f"关键词「{q}」共命中 {data.get('total_count', 0)} 个仓库，返回前 {len(items)} 个。",
    }


async def search_issues(
    client: httpx.AsyncClient,
    query: str,
    state: str = "all",
    limit: int = 6,
) -> dict[str, Any]:
    """搜索 GitHub Issue / Pull Request，用于了解社区讨论、报错与最佳实践。"""
    params: dict[str, Any] = {
        "q": query.strip(),
        "per_page": max(1, min(int(limit), 10)),
        "sort": "updated",
        "order": "desc",
    }
    if state in ("open", "closed"):
        params["q"] = f"{params['q']} state:{state}"
    resp = await client.get(f"{config.GITHUB_API}/search/issues", params=params, headers=_headers())
    _raise_for_status(resp)
    data = resp.json()
    items = [_normalize_issue(it) for it in data.get("items", [])]
    return {
        "ok": True,
        "total_count": data.get("total_count", len(items)),
        "items": items,
        "note": f"关键词「{query}」共命中 {data.get('total_count', 0)} 条 Issue/PR，返回最新 {len(items)} 条。",
    }


async def get_repo_readme(client: httpx.AsyncClient, repo: str) -> dict[str, Any]:
    """读取指定仓库的 README 摘要（repo 形如 owner/name）。"""
    repo = repo.strip().strip("/")
    if repo.count("/") != 1:
        return {"ok": False, "error": "repo 参数格式应为 owner/name，例如 langchain-ai/langgraph。"}
    resp = await client.get(f"{config.GITHUB_API}/repos/{repo}/readme", headers=_headers(raw=True))
    if resp.status_code == 404:
        return {"ok": False, "error": f"仓库 {repo} 不存在或没有 README。"}
    _raise_for_status(resp)
    text = resp.text
    return {
        "ok": True,
        "repo": repo,
        "url": f"https://github.com/{repo}",
        "content": text[:5000],
        "truncated": len(text) > 5000,
        "note": f"已读取 {repo} 的 README（{'截断至前 5000 字' if len(text) > 5000 else f'共 {len(text)} 字'}）。",
    }


async def search_code(
    client: httpx.AsyncClient,
    query: str,
    language: str = "",
    limit: int = 6,
) -> dict[str, Any]:
    """在 GitHub 代码中搜索（需要 GITHUB_TOKEN）。"""
    if not config.GITHUB_TOKEN:
        return {"ok": False, "error": "代码搜索需要配置 GITHUB_TOKEN，当前未配置，请改用 search_repositories。"}
    q = query.strip()
    if language.strip():
        q = f"{q} language:{language.strip()}"
    params = {"q": q, "per_page": max(1, min(int(limit), 10))}
    resp = await client.get(f"{config.GITHUB_API}/search/code", params=params, headers=_headers())
    if resp.status_code == 403 or resp.status_code == 422:
        return {"ok": False, "error": "代码搜索失败：Token 权限不足或搜索语法不受支持。"}
    _raise_for_status(resp)
    data = resp.json()
    items = []
    for it in data.get("items", []):
        repo = it.get("repository") or {}
        items.append(
            {
                "kind": "code",
                "title": it.get("name", ""),
                "path": it.get("path", ""),
                "url": it.get("html_url", ""),
                "repo": repo.get("full_name", ""),
                "description": _short(it.get("path"), 120),
            }
        )
    return {
        "ok": True,
        "total_count": data.get("total_count", len(items)),
        "items": items,
        "note": f"代码搜索「{q}」命中 {data.get('total_count', 0)} 个文件，返回前 {len(items)} 个。",
    }


# ---------------- 教学 / 读源码工具 ----------------

_IGNORE_DIRS = {
    "node_modules", ".git", ".github", "dist", "build", "vendor", "__pycache__",
    ".venv", "venv", "target", "coverage", ".next", ".nuxt", "site-packages",
    ".idea", ".vscode", "third_party", "third-party", "public", "static",
}
_IGNORE_EXT = {
    ".lock", ".log", ".map", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".ico",
    ".webp", ".woff", ".woff2", ".ttf", ".pdf", ".zip", ".gz", ".pyc", ".pyo",
    ".so", ".dll", ".exe", ".bin", ".jar", ".class", ".ipynb", ".min.js", ".min.css",
}
_KEY_BASENAMES = {
    "readme.md", "package.json", "requirements.txt", "pyproject.toml", "setup.py",
    "dockerfile", "docker-compose.yml", "makefile", "cargo.toml", "go.mod",
}
_KEY_HINTS = (
    "main.", "app.", "index.", "server.", "agent.", "config.", "settings.",
    "client.", "core.", "router.", "route.", "graph.", "state.", "schema.",
    "model.", "utils.", "cli.", "entry.",
)
_SOURCE_EXT = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".rs", ".java", ".kt", ".rb",
    ".php", ".cs", ".cpp", ".c", ".h", ".swift", ".dart", ".vue", ".svelte",
    ".html", ".css", ".sh", ".yaml", ".yml", ".toml", ".json",
}


def _split_repo(repo: str) -> str | None:
    repo = (repo or "").strip().strip("/")
    if repo.count("/") != 1:
        return None
    owner, name = repo.split("/")
    if not owner or not name or any(c in repo for c in " ?#"):
        return None
    return repo


def _path_score(path: str) -> int:
    name = path.rsplit("/", 1)[-1].lower()
    depth = path.count("/")
    score = 0
    if name in _KEY_BASENAMES:
        score += 60
    elif any((name.startswith(h) if h.endswith(".") else name == h) for h in _KEY_HINTS):
        score += 30
    ext = "." + name.rsplit(".", 1)[-1] if "." in name else ""
    if ext in _SOURCE_EXT:
        score += 15
    if depth == 0:
        score += 12
    elif depth == 1:
        score += 6
    return score - depth * 2


async def get_repo_tree(client: httpx.AsyncClient, repo: str, limit: int = 60) -> dict[str, Any]:
    """查看仓库的文件目录（优先返回入口文件、配置文件与核心源码），用于找参考代码。"""
    full = _split_repo(repo)
    if not full:
        return {"ok": False, "error": "repo 参数格式应为 owner/name，例如 langchain-ai/langgraph。"}
    meta = await client.get(f"{config.GITHUB_API}/repos/{full}", headers=_headers())
    if meta.status_code == 404:
        return {"ok": False, "error": f"仓库 {full} 不存在。"}
    _raise_for_status(meta)
    branch = (meta.json() or {}).get("default_branch") or "main"

    resp = await client.get(
        f"{config.GITHUB_API}/repos/{full}/git/trees/{quote(branch, safe='')}",
        params={"recursive": "1"},
        headers=_headers(),
    )
    _raise_for_status(resp)
    data = resp.json()
    blobs = [it for it in data.get("tree", []) if it.get("type") == "blob"]
    candidates: list[str] = []
    for it in blobs:
        path = it.get("path") or ""
        if not path:
            continue
        parts = path.split("/")
        if any(p in _IGNORE_DIRS for p in parts[:-1]):
            continue
        lower = path.lower()
        if any(lower.endswith(ext) for ext in _IGNORE_EXT):
            continue
        candidates.append(path)

    candidates.sort(key=lambda p: (-_path_score(p), p.count("/"), len(p), p))
    limit = max(10, min(int(limit), 100))
    picked = candidates[:limit]
    return {
        "ok": True,
        "repo": full,
        "branch": branch,
        "url": f"https://github.com/{full}",
        "paths": picked,
        "total_files": len(blobs),
        "truncated": len(candidates) > len(picked),
        "note": (
            f"仓库 {full}（分支 {branch}）共 {len(blobs)} 个文件，"
            f"按重要性挑选了 {len(picked)} 个路径返回。"
        ),
    }


async def get_file_content(
    client: httpx.AsyncClient,
    repo: str,
    path: str,
    start_line: int = 1,
    max_lines: int = 120,
) -> dict[str, Any]:
    """读取仓库中某个源码文件的内容（默认从第 1 行起最多 120 行），用于讲解真实写法。"""
    full = _split_repo(repo)
    if not full:
        return {"ok": False, "error": "repo 参数格式应为 owner/name，例如 langchain-ai/langgraph。"}
    path = (path or "").strip().lstrip("/")
    if not path:
        return {"ok": False, "error": "path 参数不能为空，可先用 get_repo_tree 查看文件列表。"}

    resp = await client.get(
        f"{config.GITHUB_API}/repos/{full}/contents/{quote(path, safe='/')}",
        headers=_headers(raw=True),
    )
    if resp.status_code == 404:
        return {"ok": False, "error": f"文件 {full}:{path} 不存在，请先用 get_repo_tree 确认路径。"}
    if resp.status_code == 403:
        return {"ok": False, "error": f"读取 {path} 失败：文件过大（超过 1MB）、无权限或触发限流。"}
    _raise_for_status(resp)

    raw = resp.text.replace("\r\n", "\n")
    lines = raw.split("\n")
    total = len(lines)
    max_lines = max(10, min(int(max_lines), 200))
    start = max(1, min(int(start_line), max(1, total)))
    end = min(total, start + max_lines - 1)
    content = "\n".join(lines[start - 1 : end])[:6000]
    truncated = (end < total) or (len("\n".join(lines[start - 1 : end])) > 6000)
    return {
        "ok": True,
        "repo": full,
        "path": path,
        "url": f"https://github.com/{full}/blob/HEAD/{quote(path, safe='/')}",
        "lines": f"{start}-{end}/{total}",
        "content": content,
        "truncated": truncated,
        "note": (
            f"已读取 {full}:{path} 第 {start}-{end} 行（共 {total} 行）"
            + ("，内容已截断。" if truncated else "。")
        ),
    }


# ---------------- Function Calling 工具定义 ----------------

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_repositories",
            "description": (
                "按关键词搜索 GitHub 仓库，返回仓库名、描述、star 数、语言、链接等。"
                "适合回答「有哪些 XX 项目/框架/工具」类问题。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "英文检索关键词，例如 'multi-agent framework'"},
                    "language": {"type": "string", "description": "可选，限定编程语言，如 Python、TypeScript"},
                    "sort": {
                        "type": "string",
                        "enum": ["stars", "updated", "best-match"],
                        "description": "排序方式：stars 按星标数、updated 按最近更新、best-match 按相关度",
                    },
                    "limit": {"type": "integer", "description": "返回数量，1-10，默认 8"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_issues",
            "description": "搜索 GitHub 上的 Issue / Pull Request，适合了解社区讨论、踩坑记录、使用经验。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "英文检索关键词"},
                    "state": {"type": "string", "enum": ["all", "open", "closed"], "description": "Issue 状态"},
                    "limit": {"type": "integer", "description": "返回数量，1-10，默认 6"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_repo_readme",
            "description": "读取某个具体仓库的 README 内容，用于深入了解它的功能、安装方式与用法。",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo": {"type": "string", "description": "仓库全名，格式 owner/name，例如 langchain-ai/langgraph"}
                },
                "required": ["repo"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_repo_tree",
            "description": (
                "查看某个仓库的目录结构（优先返回 README、配置文件、入口文件和核心源码路径）。"
                "教学或找参考实现时用，先把目录看清楚，再决定读哪个文件。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "repo": {"type": "string", "description": "仓库全名，格式 owner/name"},
                    "limit": {"type": "integer", "description": "最多返回多少个路径，10-100，默认 60"},
                },
                "required": ["repo"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_file_content",
            "description": (
                "读取仓库里某个源码文件或配置文件的内容（默认前 120 行），用来讲解真实代码写法、"
                "或给用户看最小实现片段。path 必须来自 get_repo_tree 返回的路径。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "repo": {"type": "string", "description": "仓库全名，格式 owner/name"},
                    "path": {"type": "string", "description": "文件路径，例如 src/agent.py"},
                    "start_line": {"type": "integer", "description": "起始行号，默认 1"},
                    "max_lines": {"type": "integer", "description": "读取行数，10-200，默认 120"},
                },
                "required": ["repo", "path"],
            },
        },
    },
]

if config.GITHUB_TOKEN:
    TOOL_SCHEMAS.append(
        {
            "type": "function",
            "function": {
                "name": "search_code",
                "description": "在 GitHub 代码中按关键词搜索，适合查找具体实现或示例代码（已配置 Token，可用）。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "英文代码关键词"},
                        "language": {"type": "string", "description": "可选，限定编程语言"},
                        "limit": {"type": "integer", "description": "返回数量，1-10，默认 6"},
                    },
                    "required": ["query"],
                },
            },
        }
    )

TOOL_IMPL = {
    "search_repositories": search_repositories,
    "search_issues": search_issues,
    "get_repo_readme": get_repo_readme,
    "get_repo_tree": get_repo_tree,
    "get_file_content": get_file_content,
    "search_code": search_code,
}

TOOL_LABELS = {
    "search_repositories": "搜索仓库",
    "search_issues": "搜索 Issue / PR",
    "get_repo_readme": "读取 README",
    "get_repo_tree": "查看仓库目录",
    "get_file_content": "读取源码文件",
    "search_code": "搜索代码",
}
