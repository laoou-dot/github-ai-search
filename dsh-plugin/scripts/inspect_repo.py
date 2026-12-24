#!/usr/bin/env python3
"""github-repo-scout / inspect_repo.py

只读取用户已选定的那个仓库的内容，用于「参考它写代码」阶段，避免把整个仓库拉进上下文：
  python inspect_repo.py owner/name --readme --tree
  python inspect_repo.py owner/name --file src/main.py,requirements.txt --max-lines 120
  python inspect_repo.py owner/name --tree --path src

输出紧凑 JSON；内容截断（默认单文件 120 行 / README 1800 字 / tree 最多 250 条）。
README 与源码文件优先走 raw.githubusercontent.com（不占 GitHub API 额度）；
目录树走 GitHub API，额度用尽时自动降级为解析仓库网页的当前目录列表（非递归）。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _common as C  # noqa: E402
import probe as P  # noqa: E402

MAX_TREE_ENTRIES = 250
MAX_FILE_BYTES = 300_000
SKIP_DIRS = ("node_modules/", "dist/", "build/", ".git/", "vendor/", "assets/", "static/", "public/", "docs/", "tests/", "test/")


def _clean_repo(repo: str) -> str:
    repo = repo.strip().replace("https://github.com/", "").replace("http://github.com/", "")
    repo = repo.strip("/").removesuffix(".git")
    if repo.count("/") != 1 or not all(repo.split("/")):
        raise ValueError(f"仓库格式应为 owner/name，收到：{repo!r}")
    return repo


def get_readme(repo: str, max_chars: int) -> dict[str, Any]:
    text, name = C.fetch_readme(repo, max_chars=max_chars)
    if text is None:
        raise RuntimeError("未找到 README（或网络不可用）")
    return {
        "repo": repo,
        "path": name or "README",
        "chars": len(text),
        "truncated": len(text) >= max_chars,
        "content": text,
    }


def _tree_via_html(repo: str, sub_path: str, ref: str) -> dict[str, Any]:
    """API 限速时的降级：解析 GitHub 仓库树网页里的 embeddedData（只含当前目录一层）。"""
    path = sub_path.strip("/")
    url = f"https://github.com/{repo}/tree/{urllib.parse.quote(ref or 'HEAD')}"
    if path:
        url += "/" + urllib.parse.quote(path, safe="/")
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (github-repo-scout)", "Accept-Encoding": "identity"},
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            html = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise RuntimeError(f"目录不存在（404）：{path or '仓库根目录'}") from e
        raise RuntimeError(f"读取仓库网页失败：HTTP {e.code}") from e
    except urllib.error.URLError as e:
        raise RuntimeError(f"无法连接 github.com：{getattr(e, 'reason', e)}") from e

    m = re.search(r'<script type="application/json" data-target="react-app\.embeddedData">(.*?)</script>', html, re.S)
    if not m:
        raise RuntimeError("无法解析仓库目录页（页面结构可能已变化），请配置 GITHUB_TOKEN 后重试。")
    try:
        payload = json.loads(m.group(1)).get("payload") or {}
        route = None
        for k, v in payload.items():
            if isinstance(v, dict) and isinstance(v.get("tree"), dict) and "items" in v["tree"]:
                route = v
                break
        items = (route or {}).get("tree", {}).get("items") or []
    except Exception as e:
        raise RuntimeError(f"解析仓库目录页失败：{e}") from e

    paths: list[str] = []
    for it in items:
        p = str(it.get("path") or "")
        if not p:
            continue
        if str(it.get("contentType") or "") == "directory":
            p += "/"
        paths.append(p)
    paths.sort(key=lambda p: (0 if p.endswith("/") else 1, p.lower()))
    return {
        "repo": repo,
        "path": path,
        "total_files": len(paths),
        "truncated": False,
        "mode": "html_current_dir",
        "note": "GitHub API 额度已用尽，已降级为当前目录一层列表（非递归）；配置 GITHUB_TOKEN 可获得完整文件树。",
        "paths": paths[:MAX_TREE_ENTRIES],
    }


def get_tree(repo: str, sub_path: str, ref: str) -> dict[str, Any]:
    try:
        params: dict[str, Any] = {"recursive": 1}
        data, _ = C.github_get(f"/repos/{repo}/git/trees/{urllib.parse.quote(ref or 'HEAD')}", params)
    except RuntimeError as e:
        msg = str(e)
        if "已达上限" in msg or "403" in msg or "429" in msg:
            return _tree_via_html(repo, sub_path, ref)
        raise

    entries = [e for e in (data.get("tree") or []) if e.get("type") == "blob"]
    paths = [str(e.get("path") or "") for e in entries]
    if sub_path:
        prefix = sub_path.strip("/") + "/"
        paths = [p for p in paths if p == sub_path.strip("/") or p.startswith(prefix)]

    def rank(p: str) -> tuple[int, int, str]:
        low = p.lower()
        noisy = any(low.startswith(d) or f"/{d}" in low for d in SKIP_DIRS)
        return (1 if noisy else 0, low.count("/"), low)

    total = len(paths)
    paths.sort(key=rank)
    return {
        "repo": repo,
        "path": sub_path.strip("/"),
        "total_files": total,
        "truncated": total > MAX_TREE_ENTRIES,
        "mode": "api_recursive",
        "paths": paths[:MAX_TREE_ENTRIES],
    }


def get_file(repo: str, path: str, ref: str, max_lines: int, max_chars: int) -> dict[str, Any]:
    path = path.strip("/")
    if not path:
        raise ValueError("文件路径不能为空")

    # 优先 raw 直取，不消耗 API 额度；404 返回 None，再走 API 区分「目录」和「文件过大」
    text = C.raw_get(repo, path, ref)

    source = "raw.githubusercontent.com"
    if text is None:
        try:
            data, _ = C.github_get(f"/repos/{repo}/contents/{urllib.parse.quote(path, safe='/')}", {"ref": ref or None})
        except RuntimeError as e:
            if "已达上限" in str(e):
                raise RuntimeError(f"找不到文件 {path}（路径可能写错或不存在；GitHub API 已限速，无法进一步确认）") from e
            raise
        if isinstance(data, list):
            raise ValueError(f"{path} 是目录，请用 --tree --path {path}")
        size = int(data.get("size") or 0)
        if size > MAX_FILE_BYTES:
            return {"repo": repo, "path": path, "error": f"文件过大（{size} 字节），不适合直接读取，请换更核心的文件。"}
        text, _ = C.github_get(f"/repos/{repo}/contents/{urllib.parse.quote(path, safe='/')}", {"ref": ref or None}, raw=True)
        source = "api"

    if len(text.encode("utf-8", errors="ignore")) > MAX_FILE_BYTES:
        return {"repo": repo, "path": path, "error": f"文件过大（约 {len(text) // 1024} KB），不适合直接读取，请换更核心的文件。"}
    content, truncated = C.truncate_lines(text, max_lines, max_chars)
    return {
        "repo": repo,
        "path": path,
        "lines": len(text.splitlines()),
        "chars": len(text),
        "truncated": truncated,
        "source": source,
        "content": content,
    }


def main() -> int:
    C.setup_stdio()
    ap = argparse.ArgumentParser(description="读取指定 GitHub 仓库的 README / 目录 / 源码片段")
    ap.add_argument("repo", help="owner/name 或 GitHub 链接")
    ap.add_argument("--readme", action="store_true", help="读取 README 开头部分")
    ap.add_argument("--tree", action="store_true", help="列出仓库文件树（精简）")
    ap.add_argument("--probe", action="store_true", help="探测可运行性：依赖重量 / 示例 / GPU、API Key 等隐藏门槛 / 上手成本")
    ap.add_argument("--file", action="append", default=[], help="读取文件，可重复或逗号分隔")
    ap.add_argument("--path", default="", help="配合 --tree 只看某个子目录")
    ap.add_argument("--ref", default="", help="分支/标签/commit，默认 HEAD")
    ap.add_argument("--max-lines", type=int, default=120, help="单文件最多返回多少行（默认 120）")
    ap.add_argument("--max-chars", type=int, default=1800, help="README 最多返回多少字符（默认 1800）")
    ap.add_argument("--no-cache", action="store_true", help="忽略缓存重新拉取")
    ap.add_argument("--env-file", default="", help="指定 .env 路径")
    args = ap.parse_args()

    C.load_env(args.env_file or None)
    try:
        repo = _clean_repo(args.repo)
    except ValueError as e:
        C.emit_json({"ok": False, "error": str(e)})
        return 2

    files: list[str] = []
    for chunk in args.file:
        files += [p.strip() for p in str(chunk).split(",") if p.strip()]

    if not (args.readme or args.tree or files or args.probe):
        args.readme = True
        args.tree = True

    cache_id = C.cache_key(
        "inspect", repo, bool(args.readme), bool(args.tree), bool(args.probe),
        files, args.path, args.ref, args.max_lines, args.max_chars,
    )
    if not args.no_cache:
        hit = C.cache_get(cache_id)
        if hit:
            C.emit_json(hit)
            return 0

    result: dict[str, Any] = {"ok": True, "repo": repo, "errors": []}
    if args.probe:
        try:
            result["probe"] = P.probe_repo(repo, no_cache=args.no_cache)
        except Exception as e:
            result["errors"].append(f"probe: {e}")
    if args.readme:
        try:
            result["readme"] = get_readme(repo, max(400, min(args.max_chars, 6000)))
        except Exception as e:
            result["errors"].append(f"readme: {e}")
    if args.tree:
        try:
            result["tree"] = get_tree(repo, args.path, args.ref)
        except Exception as e:
            result["errors"].append(f"tree: {e}")
    if files:
        result["files"] = []
        for p in files[:4]:
            try:
                result["files"].append(get_file(repo, p, args.ref, max(20, min(args.max_lines, 300)), 9000))
            except Exception as e:
                result["files"].append({"repo": repo, "path": p, "error": str(e)})

    got_readme = "readme" in result
    got_tree = "tree" in result
    got_probe = bool((result.get("probe") or {}).get("ok"))
    got_files = any(not f.get("error") for f in (result.get("files") or []))
    if not (got_readme or got_tree or got_files or got_probe):
        result["ok"] = False
        reasons = list(result.get("errors") or [])
        reasons += [f"{f.get('path')}: {f['error']}" for f in (result.get("files") or []) if f.get("error")]
        result["error"] = "没有取到任何内容：" + ("；".join(reasons) or "未知原因")
    elif result["errors"]:
        result["warning"] = "部分内容获取失败：" + "；".join(result["errors"])

    if result.get("ok"):
        C.cache_set(cache_id, result)
    C.emit_json(result)
    return 0 if result.get("ok") else 3


if __name__ == "__main__":
    raise SystemExit(main())
