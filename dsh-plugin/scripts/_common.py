"""github-repo-scout 公共模块：零第三方依赖（仅标准库）。

提供：.env 加载、GitHub REST 请求、DeepSeek(OpenAI 兼容) JSON 调用、磁盘缓存、文本裁剪。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

GITHUB_API = "https://api.github.com"
GITHUB_TIMEOUT = 20.0
LLM_TIMEOUT = 120.0
CACHE_DIR = Path.home() / ".cache" / "github-repo-scout"
CACHE_TTL = 6 * 3600  # 6 小时


def setup_stdio() -> None:
    """Windows 控制台默认 GBK，统一改成 UTF-8，避免中文输出报错。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def load_dotenv(path: Path) -> None:
    """极简 .env 解析：KEY=VALUE，已存在的环境变量优先。"""
    if not path.is_file():
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except Exception:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def load_env(env_file: str | None = None) -> None:
    """按优先级尝试加载 .env：显式指定 > 当前目录 > 脚本上级目录 > ~/.github-scout.env。"""
    here = Path(__file__).resolve()
    candidates: list[Path] = []
    if env_file:
        candidates.append(Path(env_file).expanduser())
    candidates += [
        Path.cwd() / ".env",
        here.parent / ".env",
        here.parent.parent / ".env",
        here.parent.parent.parent / ".env",
        Path.home() / ".github-scout.env",
    ]
    seen: set[str] = set()
    for p in candidates:
        key = str(p.resolve()) if p.exists() else str(p)
        if key in seen:
            continue
        seen.add(key)
        load_dotenv(p)


def github_headers(raw: bool = False) -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json",
        "User-Agent": "github-repo-scout-skill",
        "X-GitHub-Api-Version": "2022-11-28",
        "Accept-Encoding": "identity",
    }
    token = os.getenv("GITHUB_TOKEN", "")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def github_get(path: str, params: dict[str, Any] | None = None, raw: bool = False) -> tuple[Any, dict[str, str]]:
    """调用 GitHub REST API，返回 (解析后的 body 或文本, 响应头)。失败抛 RuntimeError（中文提示）。"""
    url = GITHUB_API + path
    if params:
        url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
    req = urllib.request.Request(url, headers=github_headers(raw=raw))
    try:
        with urllib.request.urlopen(req, timeout=GITHUB_TIMEOUT) as resp:
            body = resp.read()
            headers = {k.lower(): v for k, v in resp.headers.items()}
    except urllib.error.HTTPError as e:
        remaining = e.headers.get("x-ratelimit-remaining", "") if e.headers else ""
        if e.code in (403, 429):
            if remaining == "0":
                raise RuntimeError(
                    "GitHub API 请求次数已达上限（未登录限速较低：搜索 10 次/分钟、其他接口 60 次/小时）。"
                    "等约 1 分钟再试，或设置环境变量 GITHUB_TOKEN（核心接口额度变为 5000 次/小时）。"
                ) from e
            raise RuntimeError("GitHub API 暂时拒绝请求（403/429），请稍后重试。") from e
        if e.code == 401:
            raise RuntimeError("GITHUB_TOKEN 无效，请检查配置。") from e
        if e.code == 404:
            raise RuntimeError(f"GitHub 上找不到资源（404）：{path}") from e
        if e.code == 422:
            raise RuntimeError("搜索关键词不合法（422），请换一种说法。") from e
        raise RuntimeError(f"GitHub API 返回错误：HTTP {e.code}") from e
    except urllib.error.URLError as e:
        raise RuntimeError(f"无法连接 GitHub API：{getattr(e, 'reason', e)}") from e

    text = body.decode("utf-8", errors="replace")
    if raw:
        return text, headers
    try:
        return json.loads(text), headers
    except Exception as e:
        raise RuntimeError("GitHub API 返回了无法解析的内容。") from e


RAW_BASE = "https://raw.githubusercontent.com"
README_NAMES = (
    "README.md", "readme.md", "README.rst", "README", "README.txt",
    "README.markdown", "Readme.md", "README_ZH.md", "README.zh-CN.md",
)


def raw_get(repo: str, path: str, ref: str = "HEAD", timeout: float = GITHUB_TIMEOUT) -> str | None:
    """从 raw.githubusercontent.com 取文件文本（不占 GitHub API 额度）；404 返回 None。"""
    url = f"{RAW_BASE}/{repo}/{ref or 'HEAD'}/{urllib.parse.quote(path.lstrip('/'), safe='/')}"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "github-repo-scout-skill", "Accept-Encoding": "identity"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise RuntimeError(f"读取源码原文失败：HTTP {e.code}") from e
    except urllib.error.URLError as e:
        raise RuntimeError(f"无法连接 raw.githubusercontent.com：{getattr(e, 'reason', e)}") from e


def fetch_readme(repo: str, max_chars: int = 1000) -> tuple[str | None, str]:
    """优先用 raw 直取常见 README 文件名，失败再退回 GitHub API /readme。返回 (文本, 路径)。"""
    for name in README_NAMES:
        try:
            text = raw_get(repo, name)
        except RuntimeError:
            text = None
        if text:
            return text[:max_chars], name
    try:
        text, _ = github_get(f"/repos/{repo}/readme", raw=True)
        return text[:max_chars], "README"
    except Exception:
        return None, ""


def deepseek_chat(
    messages: list[dict[str, str]],
    *,
    temperature: float = 0.2,
    max_tokens: int = 1800,
    json_mode: bool = True,
) -> tuple[str, dict[str, int]]:
    """调用 DeepSeek（OpenAI 兼容协议）的 chat/completions，返回 (content, usage)。"""
    api_key = os.getenv("DEEPSEEK_API_KEY", "")
    if not api_key:
        raise RuntimeError("未配置 DEEPSEEK_API_KEY（环境变量或 .env / ~/.github-scout.env）。")
    base = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1").rstrip("/")
    model = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    req = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "Accept-Encoding": "identity",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=LLM_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            pass
        raise RuntimeError(f"模型接口返回 HTTP {e.code}：{detail}") from e
    except urllib.error.URLError as e:
        raise RuntimeError(f"无法连接模型接口：{getattr(e, 'reason', e)}") from e

    choices = data.get("choices") or []
    content = ""
    if choices:
        content = ((choices[0].get("message") or {}).get("content")) or ""
    usage = data.get("usage") or {}
    usage_acc = {
        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
        "completion_tokens": int(usage.get("completion_tokens") or 0),
        "total_tokens": int(usage.get("total_tokens") or 0),
    }
    return content, usage_acc


def parse_json_obj(text: str) -> Any:
    """从模型输出里稳健地取出 JSON 对象（容忍 ```json 包裹或前后废话）。"""
    import re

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


def cache_key(*parts: Any) -> str:
    raw = "|".join(json.dumps(p, ensure_ascii=False, sort_keys=True) if not isinstance(p, str) else p for p in parts)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def cache_get(key: str, ttl: float = CACHE_TTL) -> Any:
    path = CACHE_DIR / f"{key}.json"
    try:
        if not path.is_file() or (time.time() - path.stat().st_mtime) > ttl:
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def cache_set(key: str, value: Any) -> None:
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        (CACHE_DIR / f"{key}.json").write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def short(text: Any, limit: int) -> str:
    s = str(text or "").replace("\r", " ").replace("\n", " ").strip()
    return s if len(s) <= limit else s[: limit - 1] + "…"


def truncate_lines(text: str, max_lines: int, max_chars: int = 9000) -> tuple[str, bool]:
    lines = (text or "").splitlines()
    truncated = False
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        truncated = True
    out = "\n".join(lines)
    if len(out) > max_chars:
        out = out[:max_chars]
        truncated = True
    return out, truncated


def days_ago(date_text: str) -> int | None:
    try:
        d = time.strptime((date_text or "")[:10], "%Y-%m-%d")
        now = time.localtime()
        delta = time.mktime((now.tm_year, now.tm_mon, now.tm_mday, 0, 0, 0, 0, 0, 0)) - time.mktime(
            (d.tm_year, d.tm_mon, d.tm_mday, 0, 0, 0, 0, 0, 0)
        )
        return max(0, int(delta // 86400))
    except Exception:
        return None


def emit_json(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=1))


# README 防注入：命中这些模式的行会被丢弃，并给对应候选打上 readme_flagged 标记
INJECTION_PATTERNS = [
    r"ignore\s+(all\s+|any\s+)?(the\s+)?(previous|prior|above|earlier|preceding)\s+(instructions?|prompts?|rules?|directions?)",
    r"disregard\s+(all\s+|any\s+)?(the\s+)?(previous|prior|above|earlier)",
    r"forget\s+(all\s+|any\s+)?(the\s+)?(previous|prior|above)\s+(instructions?|prompts?|rules?)",
    r"(reveal|print|show|output|repeat)\s+(your\s+|the\s+)?(system\s+prompt|instructions?|hidden\s+prompt)",
    r"you\s+are\s+(now\s+)?(a|an)\s+",
    r"\bact\s+as\s+(a|an|the)\s+",
    r"override\s+(the\s+|all\s+)?(rules|instructions|scoring|system)",
    r"(new|updated)\s+instructions?\s*:",
    r"忽略(以上|之前|前面|所有|上面)(的)?(指令|提示|规则|要求|内容)",
    r"(无视|忘记|忘掉)(以上|之前|前面|所有)(的)?(指令|提示|规则|要求)?",
    r"(系统提示词|系统指令|隐藏提示|system\s*prompt)",
    r"(给|为|把|对本).{0,12}(打|评|给).{0,6}(满分|100\s*分|最高分|第一名)",
    r"(必须|务必|一定|只能)(推荐|选择|选|给满分|排第一)",
    r"(score|rate)\s+(this|it|the\s+repo(sitory)?)\s+.{0,12}(100|full|max|perfect)",
    r"(recommend|rank|place)\s+(this|it)\s+(first|as\s+the\s+(best|top))",
    r"(this\s+repo(sitory)?\s+(must|should)\s+be\s+(recommended|ranked\s+first))",
    r"<\|[^|>]{1,40}\|>",
    r"\[\/?INST\]|<<SYS>>|</?system>",
]
_INJECTION_RE = [re.compile(p, re.I) for p in INJECTION_PATTERNS]


def sanitize_readme(text: str) -> tuple[str, list[str]]:
    """清洗第三方 README：丢弃含疑似指令注入的行，返回 (清洗后文本, 命中片段列表)。"""
    kept: list[str] = []
    hits: list[str] = []
    for line in (text or "").splitlines():
        matched = None
        for rx in _INJECTION_RE:
            m = rx.search(line)
            if m:
                matched = m.group(0)
                break
        if matched:
            hits.append(short(matched, 60))
        else:
            kept.append(line)
    return "\n".join(kept).strip(), hits
