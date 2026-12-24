#!/usr/bin/env python3
"""github-repo-scout / probe.py

仓库「能不能跑起来」探测：只读依赖清单（pyproject.toml / requirements.txt / package.json /
Cargo.toml / go.mod）、README 与根目录列表，给出依赖重量、安装命令、是否有示例，以及
需要 GPU / API Key / 外部服务等隐藏门槛，并估算上手成本（low / medium / high）。

  python probe.py owner/name
  python probe.py owner/name other/repo --md
  python probe.py owner/name --no-cache

不执行任何仓库代码，只做静态文本解析；README 会先经过防注入清洗。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _common as C  # noqa: E402

HEAVY_DEPS = {
    "torch", "pytorch", "tensorflow", "jax", "jaxlib", "transformers", "diffusers",
    "vllm", "onnxruntime-gpu", "cupy", "paddlepaddle", "mxnet", "deepspeed",
    "accelerate", "bitsandbytes", "xformers", "flash-attn", "triton", "tensorrt",
    "playwright", "selenium", "opencv-python", "opencv-python-headless",
    "sentence-transformers", "spacy", "llama-cpp-python", "nvidia-cuda-runtime-cu12",
}

LANG_FILES = {
    "python": ["pyproject.toml", "requirements.txt", "setup.py", "setup.cfg", "environment.yml", ".env.example"],
    "javascript": ["package.json", ".env.example"],
    "typescript": ["package.json", ".env.example"],
    "rust": ["Cargo.toml", ".env.example"],
    "go": ["go.mod", ".env.example"],
}
DEFAULT_FILES = ["pyproject.toml", "requirements.txt", "package.json", "setup.py", "Cargo.toml", "go.mod", ".env.example"]

INSTALL_RE = re.compile(
    r"(?:^|[\s$>`])((?:pip3?|uv|poetry|npm|pnpm|yarn|cargo|go|brew|winget|scoop|npx)"
    r"\s+(?:pip\s+)?(?:install|add|get|i)\s+[^\n`]+)",
    re.I,
)
GPU_RE = re.compile(r"\b(cuda|gpu|nvidia|rocm|vram|显存|显卡)\b", re.I)
GPU_NEG_RE = re.compile(
    r"(no|not|without|doesn't|does\s+not|无需|不需要|不用|免)\s*(need\s+to\s+)?(a\s+|an\s+)?(gpu|cuda|nvidia|显卡|显存)",
    re.I,
)
ENV_KEY_RE = re.compile(r"\b([A-Z][A-Z0-9]{2,}_(?:API_KEY|APIKEY|TOKEN|SECRET|ACCESS_KEY|KEY))\b")
API_PHRASE_RE = re.compile(
    r"(api[\s_-]?key|access[\s_-]?token|secret[\s_-]?key|密钥|令牌|(?:配置|设置|填写|获取).{0,8}(?:token|key))",
    re.I,
)
EXAMPLE_DIRS = {
    "examples", "example", "demo", "demos", "samples", "sample",
    "notebooks", "tutorials", "tutorial", "playground", "quickstart",
}
EXAMPLE_HINT_RE = re.compile(r"(examples?/|/examples?/|\bdemo\b|quickstart|快速开始|示例|tutorial)", re.I)
SERVICE_PATTERNS = {
    "docker": re.compile(r"\bdocker(-compose)?\b", re.I),
    "postgres": re.compile(r"\bpostgres(ql)?\b", re.I),
    "mysql": re.compile(r"\b(mysql|mariadb)\b", re.I),
    "redis": re.compile(r"\bredis\b", re.I),
    "mongodb": re.compile(r"\bmongo(db)?\b", re.I),
    "elasticsearch": re.compile(r"\belasticsearch\b", re.I),
    "kafka": re.compile(r"\bkafka\b", re.I),
    "rabbitmq": re.compile(r"\brabbitmq\b", re.I),
    "ollama": re.compile(r"\bollama\b", re.I),
    "milvus": re.compile(r"\bmilvus\b", re.I),
    "qdrant": re.compile(r"\bqdrant\b", re.I),
    "weaviate": re.compile(r"\bweaviate\b", re.I),
    "minio": re.compile(r"\bminio\b", re.I),
    "supabase": re.compile(r"\bsupabase\b", re.I),
}
COMPOSE_FILES = {"docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"}
REQUIRE_CTX_RE = re.compile(
    r"\b(require[sd]?|requirement|need(s|ed)?|must|start|launch|install|setup|set\s+up|configure|prerequisite|depend(s|encies)?|before\s+running)\b"
    r"|需要|需先|启动|安装|配置|依赖|前提",
    re.I,
)
DOCKER_RUN_RE = re.compile(r"\bdocker\s+(run|pull|build|push|images?)\b", re.I)

EFFORT_LABEL = {"low": "低", "medium": "中", "high": "高", "unknown": "未知"}


def _norm_dep(spec: Any) -> str:
    s = str(spec or "").strip().strip("\"'")
    s = re.split(r"[<>=!~;@\s\[]", s, maxsplit=1)[0].strip().lower()
    return s


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for x in items:
        if x and x not in seen:
            seen.add(x)
            out.append(x)
    return out


def parse_requirements(text: str) -> list[str]:
    deps: list[str] = []
    for raw in (text or "").splitlines():
        s = raw.split("#", 1)[0].strip()
        if not s or s.startswith("-") or "://" in s or s.startswith("git+"):
            continue
        name = _norm_dep(s)
        if name and re.match(r"^[a-z0-9][a-z0-9_.\-]*$", name):
            deps.append(name)
    return _dedupe(deps)


def parse_pyproject(text: str) -> dict[str, Any]:
    info: dict[str, Any] = {"name": "", "deps": [], "entry": "", "dynamic": False}
    try:
        import tomllib  # Python 3.11+

        data = tomllib.loads(text)
        proj = data.get("project") or {}
        info["name"] = str(proj.get("name") or "").strip()
        info["deps"] = _dedupe([_norm_dep(d) for d in (proj.get("dependencies") or [])])
        info["dynamic"] = "dependencies" in [str(x) for x in (proj.get("dynamic") or [])]
        scripts = proj.get("scripts") or {}
        if isinstance(scripts, dict) and scripts:
            info["entry"] = str(next(iter(scripts.keys())))
        poetry = (data.get("tool") or {}).get("poetry") or {}
        if not info["name"]:
            info["name"] = str(poetry.get("name") or "").strip()
        if not info["deps"]:
            info["deps"] = _dedupe(
                [_norm_dep(k) for k in (poetry.get("dependencies") or {}) if str(k).lower() != "python"]
            )
        return info
    except Exception:
        pass
    # 正则兜底（Python < 3.11 或 toml 不规范）
    m = re.search(r'(?m)^\s*name\s*=\s*["\']([^"\']+)["\']', text)
    if m:
        info["name"] = m.group(1)
    m = re.search(r"dependencies\s*=\s*\[(.*?)\]", text, re.S)
    if m:
        info["deps"] = _dedupe([_norm_dep(x) for x in re.findall(r'["\']([^"\']+)["\']', m.group(1))])
    if not info["deps"]:
        m = re.search(r"(?m)^\s*dynamic\s*=\s*\[([^\]]*)\]", text)
        if m and "dependencies" in m.group(1):
            info["dynamic"] = True
    return info


def parse_package_json(text: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except Exception:
        return {"name": "", "deps": [], "dev_count": 0, "entry": "", "has_bin": False}
    deps = _dedupe([_norm_dep(k) for k in (data.get("dependencies") or {})])
    bin_field = data.get("bin")
    entry = ""
    if isinstance(bin_field, dict) and bin_field:
        entry = str(next(iter(bin_field.keys())))
    elif isinstance(bin_field, str):
        entry = bin_field
    return {
        "name": str(data.get("name") or "").strip(),
        "deps": deps,
        "dev_count": len(data.get("devDependencies") or {}),
        "entry": entry,
        "has_bin": bool(bin_field),
    }


def parse_setup_py(text: str) -> list[str]:
    m = re.search(r"install_requires\s*=\s*\[(.*?)\]", text or "", re.S)
    if not m:
        return []
    return _dedupe([_norm_dep(x) for x in re.findall(r'["\']([^"\']+)["\']', m.group(1))])


def parse_setup_cfg(text: str) -> list[str]:
    deps: list[str] = []
    in_install = False
    for line in (text or "").splitlines():
        s = line.strip()
        if s.startswith("install_requires"):
            in_install = True
            continue
        if in_install:
            if not s or s.startswith("["):
                in_install = False
                continue
            deps.append(_norm_dep(s))
    return _dedupe([d for d in deps if d])


def parse_environment_yml(text: str) -> list[str]:
    deps: list[str] = []
    in_deps = False
    for line in (text or "").splitlines():
        if re.match(r"^\s*dependencies\s*:", line):
            in_deps = True
            continue
        if in_deps:
            if line and not line.startswith(" "):
                in_deps = False
                continue
            m = re.match(r"^\s*-\s*([A-Za-z0-9_.\-]+)", line)
            if m and m.group(1).lower() not in ("pip", "python"):
                deps.append(m.group(1).lower())
    return _dedupe(deps)


def parse_cargo_toml(text: str) -> dict[str, Any]:
    m = re.search(r'(?m)^\s*name\s*=\s*["\']([^"\']+)', text or "")
    name = m.group(1) if m else ""
    deps: list[str] = []
    m = re.search(r"(?ms)^\[dependencies\]\s*(.*?)(?=^\[|\Z)", text or "")
    if m:
        for line in m.group(1).splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            mm = re.match(r"([A-Za-z0-9_\-]+)\s*=", line)
            if mm:
                deps.append(mm.group(1).lower())
    return {"name": name, "deps": _dedupe(deps)}


def parse_go_mod(text: str) -> dict[str, Any]:
    mod = (re.search(r"(?m)^module\s+(\S+)", text or "") or [None, ""])[1]
    deps: list[str] = []
    in_block = False
    for line in (text or "").splitlines():
        s = line.strip()
        if s.startswith("require ("):
            in_block = True
            continue
        if in_block:
            if s == ")":
                in_block = False
                continue
            if s and not s.startswith("//"):
                deps.append(s.split()[0].lower())
        elif s.startswith("require "):
            parts = s.split()
            if len(parts) >= 2:
                deps.append(parts[1].lower())
    return {"name": mod, "deps": _dedupe(deps)}


def detect_services(text: str) -> list[str]:
    """只在「需要/启动/安装/依赖」等需求语境里识别外部服务，避免把 docker pull 之类的分发包说明当门槛。"""
    services: list[str] = []
    for line in (text or "").splitlines():
        low = line.lower()
        has_ctx = bool(REQUIRE_CTX_RE.search(line))
        for name, rx in SERVICE_PATTERNS.items():
            if name in services or not rx.search(line):
                continue
            if name == "docker":
                if DOCKER_RUN_RE.search(line):
                    continue
                if "docker compose" in low or "docker-compose" in low or has_ctx:
                    services.append(name)
            elif has_ctx:
                services.append(name)
    return services


def readme_signals(readme: str) -> dict[str, Any]:
    """从（已清洗的）README 里提取安装命令、GPU / API Key / 外部服务 / 示例线索。"""
    text = readme or ""
    installs: list[str] = []
    fallback = ""
    for line in text.splitlines():
        s = line.strip().strip("`").strip()
        m = INSTALL_RE.search(s)
        if not m:
            continue
        cmd = re.sub(r"\s+", " ", m.group(1)).strip().rstrip("`").strip()
        cmd = cmd.replace("'", "").replace('"', "")
        low = cmd.lower()
        if any(x in low for x in ("-r ", "requirements", " -e ", "--editable")):
            fallback = fallback or C.short(cmd, 80)
            continue
        cmd = C.short(cmd, 80)
        if cmd not in installs:
            installs.append(cmd)
        if len(installs) >= 6:
            break
    if not installs and fallback:
        installs.append(fallback)
    install = installs[0] if installs else ""

    requires_gpu = False
    for line in text.splitlines():
        if GPU_NEG_RE.search(line):
            continue
        if GPU_RE.search(line):
            requires_gpu = True
            break

    api_hints: list[str] = []
    for m in ENV_KEY_RE.finditer(text):
        v = m.group(1)
        if v not in api_hints:
            api_hints.append(v)
    requires_api_key = bool(api_hints) or bool(API_PHRASE_RE.search(text))

    services = detect_services(text)
    examples_hint = bool(EXAMPLE_HINT_RE.search(text))
    return {
        "install": install,
        "install_candidates": installs,
        "requires_gpu": requires_gpu,
        "requires_api_key": requires_api_key,
        "api_key_hints": api_hints[:4],
        "services": services,
        "examples_hint": examples_hint,
    }


def pick_install(candidates: list[str], ecosystems: list[str]) -> str:
    """README 里可能同时有 pip / npm / docker 多种安装方式，按仓库语言挑对应的那条。"""
    if not candidates:
        return ""
    prefixes = {
        "python": ("pip", "uv ", "poetry", "pipx"),
        "node": ("npm", "pnpm", "yarn", "npx", "bun"),
        "rust": ("cargo",),
        "go": ("go ",),
    }
    for eco in ecosystems:
        for cmd in candidates:
            if cmd.lower().startswith(prefixes.get(eco, ())):
                return cmd
    return candidates[0]


def _fetch_file(repo: str, name: str) -> tuple[str, str | None]:
    try:
        return name, C.raw_get(repo, name)
    except Exception:
        return name, None


SUBPKG_DIRS = ("packages", "libs", "python", "py", "src", "core")
MANIFEST_NAMES = (
    "pyproject.toml", "requirements.txt", "setup.py", "setup.cfg",
    "environment.yml", "package.json", "Cargo.toml", "go.mod",
)


def _find_sub_manifest(repo: str, root_entries: list[tuple[str, str]], lang: str = "") -> tuple[str, str, str] | None:
    """根目录没有依赖清单时（monorepo），到 packages/ libs/ 等子目录里找一份主清单（优先与仓库同名）。"""
    repo_name = repo.split("/")[-1].lower()
    if lang == "python":
        fnames = ["pyproject.toml"]
    elif lang in ("typescript", "javascript"):
        fnames = ["package.json"]
    else:
        fnames = ["pyproject.toml", "package.json"]
    dirs = [n for n, t in root_entries if t == "dir" and n.lower() in SUBPKG_DIRS]
    for d in dirs[:1]:
        try:
            data, _ = C.github_get(f"/repos/{repo}/contents/{urllib.parse.quote(d)}")
        except Exception:
            continue
        if not isinstance(data, list):
            continue
        subdirs = [str(x.get("name") or "") for x in data if x.get("type") == "dir" and x.get("name")]
        # 优先与仓库同名的子目录（如 libs/langgraph、packages/markitdown），否则最多试 2 个
        ordered = sorted(subdirs, key=lambda s: (0 if s.lower() == repo_name else 1, s.lower()))[:2]
        tasks = [(f"{d}/{sub}/{fname}", fname) for sub in ordered for fname in fnames]
        if not tasks:
            continue
        with ThreadPoolExecutor(max_workers=len(tasks)) as ex:
            futs = {ex.submit(C.raw_get, repo, path): (path, fname) for path, fname in tasks}
            for fut in futs:
                try:
                    text = fut.result()
                except Exception:
                    text = None
                if text:
                    path, fname = futs[fut]
                    return path, fname, text
    return None


def _fetch_root(repo: str) -> list[tuple[str, str]]:
    try:
        data, _ = C.github_get(f"/repos/{repo}/contents/")
        if isinstance(data, list):
            return [(str(x.get("name") or ""), str(x.get("type") or "")) for x in data]
    except Exception:
        pass
    return []


def probe_repo(
    repo: str,
    language_hint: str = "",
    *,
    no_cache: bool = False,
    use_api: bool | None = None,
) -> dict[str, Any]:
    """探测单个仓库的可运行性。只读公开文件，不执行代码。"""
    repo = repo.strip().strip("/")
    cache_id = C.cache_key("probe", repo, (language_hint or "").lower())
    if not no_cache:
        hit = C.cache_get(cache_id)
        if hit:
            hit["cached"] = True
            return hit

    if use_api is None:
        use_api = bool(os.getenv("GITHUB_TOKEN", ""))
    lang = (language_hint or "").lower()
    files_to_try = LANG_FILES.get(lang, DEFAULT_FILES)

    # 并行拉取 README、依赖清单与根目录列表（raw.githubusercontent.com 不占 API 额度）
    raw_files: dict[str, str] = {}
    readme_text: str | None = None
    root_entries: list[tuple[str, str]] = []
    with ThreadPoolExecutor(max_workers=min(8, len(files_to_try) + 2)) as ex:
        file_futs = [ex.submit(_fetch_file, repo, n) for n in files_to_try]
        readme_fut = ex.submit(C.fetch_readme, repo, 6000)
        root_fut = ex.submit(_fetch_root, repo) if use_api else None
        for f in file_futs:
            name, text = f.result()
            if text:
                raw_files[name] = text
        try:
            readme_text, _readme_name = readme_fut.result()
        except Exception:
            readme_text = None
        if root_fut is not None:
            try:
                root_entries = root_fut.result()
            except Exception:
                root_entries = []

    manifest_path = ""
    if root_entries and not any(m in raw_files for m in MANIFEST_NAMES):
        found = _find_sub_manifest(repo, root_entries, lang)
        if found:
            manifest_path, fname, text = found
            raw_files[fname] = text

    readme_clean, _hits = C.sanitize_readme(readme_text or "")
    sig = readme_signals(readme_clean)

    ecosystems: list[str] = []
    deps: list[str] = []
    deps_source = ""
    pkg_name = ""
    entry = ""
    dev_count = 0
    manifest_seen = False
    deps_dynamic = False

    def set_deps(new_deps: list[str], source: str) -> None:
        nonlocal deps, deps_source
        if new_deps and not deps:
            deps, deps_source = _dedupe(new_deps), source

    if "pyproject.toml" in raw_files:
        ecosystems.append("python")
        manifest_seen = True
        info = parse_pyproject(raw_files["pyproject.toml"])
        pkg_name = pkg_name or str(info.get("name") or "")
        entry = entry or str(info.get("entry") or "")
        if info.get("dynamic"):
            deps_dynamic = True
        set_deps(list(info.get("deps") or []), "pyproject.toml")
    if "requirements.txt" in raw_files:
        ecosystems.append("python")
        manifest_seen = True
        set_deps(parse_requirements(raw_files["requirements.txt"]), "requirements.txt")
    if "setup.py" in raw_files:
        ecosystems.append("python")
        manifest_seen = True
        set_deps(parse_setup_py(raw_files["setup.py"]), "setup.py")
        m = re.search(r'name\s*=\s*["\']([^"\']+)', raw_files["setup.py"])
        if m:
            pkg_name = pkg_name or m.group(1)
    if "setup.cfg" in raw_files:
        ecosystems.append("python")
        manifest_seen = True
        set_deps(parse_setup_cfg(raw_files["setup.cfg"]), "setup.cfg")
    if "environment.yml" in raw_files:
        ecosystems.append("python")
        manifest_seen = True
        set_deps(parse_environment_yml(raw_files["environment.yml"]), "environment.yml")
    if "package.json" in raw_files:
        ecosystems.append("node")
        manifest_seen = True
        info = parse_package_json(raw_files["package.json"])
        pkg_name = pkg_name or str(info.get("name") or "")
        entry = entry or str(info.get("entry") or "")
        dev_count = int(info.get("dev_count") or 0)
        set_deps(list(info.get("deps") or []), "package.json")
    if "Cargo.toml" in raw_files:
        ecosystems.append("rust")
        manifest_seen = True
        info = parse_cargo_toml(raw_files["Cargo.toml"])
        pkg_name = pkg_name or str(info.get("name") or "")
        set_deps(list(info.get("deps") or []), "Cargo.toml")
    if "go.mod" in raw_files:
        ecosystems.append("go")
        manifest_seen = True
        info = parse_go_mod(raw_files["go.mod"])
        pkg_name = pkg_name or str(info.get("name") or "")
        set_deps(list(info.get("deps") or []), "go.mod")

    ecosystems = _dedupe(ecosystems)
    heavy = sorted(set(deps) & HEAVY_DEPS)
    if deps_source:
        if heavy:
            dep_weight = "heavy"
        elif len(deps) <= 4:
            dep_weight = "light"
        elif len(deps) <= 12:
            dep_weight = "medium"
        else:
            dep_weight = "heavy"
    elif deps_dynamic:
        dep_weight = "unknown"  # 依赖是动态生成的（如 hatch 动态依赖），静态读不到
    elif manifest_seen:
        dep_weight = "light"  # 有依赖清单但未声明运行时依赖
    else:
        dep_weight = "unknown"

    # 示例目录：优先看根目录列表，没有 API 时退回 README 线索
    example_dirs = [f"{n}/" for n, t in root_entries if t == "dir" and n.lower() in EXAMPLE_DIRS]
    if example_dirs:
        has_examples: bool | None = True
    elif sig["examples_hint"]:
        has_examples = True
    elif root_entries:
        has_examples = False
    else:
        has_examples = None

    # 安装命令：README 优先（按仓库语言挑对应生态的那条），其次根据包名推断
    install = pick_install(list(sig.get("install_candidates") or []), ecosystems)
    install_source = "readme" if install else ""
    if not install and pkg_name:
        if "python" in ecosystems:
            install, install_source = f"pip install {pkg_name}", "inferred"
        elif "node" in ecosystems:
            install = f"npx {pkg_name}" if entry else f"npm install {pkg_name}"
            install_source = "inferred"
        elif "rust" in ecosystems:
            install, install_source = f"cargo install {pkg_name}", "inferred"
        elif "go" in ecosystems:
            install, install_source = f"go install {pkg_name}@latest", "inferred"

    services = list(sig["services"])
    root_lower = {n.lower() for n, _ in root_entries}
    if root_lower & COMPOSE_FILES and "docker" not in services:
        services.append("docker")
    api_hints = list(sig["api_key_hints"])
    requires_api_key = bool(sig["requires_api_key"] or ".env.example" in raw_files or ".env.example" in root_lower)
    if ".env.example" in (root_lower | set(raw_files.keys())) and not api_hints:
        api_hints = [".env.example（需复制为 .env 并填写密钥）"]

    # 上手成本：按「摩擦点」打分，规则固定可解释
    points = 0
    reasons: list[str] = []
    if sig["requires_gpu"]:
        points += 3
        reasons.append("需要 GPU/CUDA")
    if services:
        points += min(2, len(services))
        reasons.append("可能依赖外部服务：" + "、".join(services[:4]))
    if requires_api_key:
        points += 1
        hint = f"（{', '.join(api_hints[:2])}）" if api_hints else ""
        reasons.append("需要配置 API Key/Token" + hint)
    if dep_weight == "heavy":
        points += 2
        detail = f"（{', '.join(heavy[:3])}）" if heavy else f"（{len(deps)} 个依赖）"
        reasons.append("依赖较重" + detail)
    elif dep_weight == "medium":
        points += 1
        reasons.append(f"依赖中等（{len(deps)} 个）")
    elif dep_weight == "light":
        reasons.append(f"依赖较少（{len(deps)} 个）" if deps else "未声明第三方运行时依赖")
    if has_examples:
        points -= 1
        reasons.append("有示例/快速开始")
    if install:
        points -= 1
        reasons.append(f"安装方式明确：{install}")

    if dep_weight == "unknown" and not (
        sig["requires_gpu"] or requires_api_key or services or has_examples or install
    ):
        effort = "unknown"
    elif points <= 0:
        effort = "low"
    elif points <= 2:
        effort = "medium"
    else:
        effort = "high"
    result: dict[str, Any] = {
        "ok": True,
        "repo": repo,
        "ecosystem": ",".join(ecosystems) or "unknown",
        "deps": {
            "count": len(deps),
            "dev_count": dev_count,
            "source": deps_source,
            "manifest_path": manifest_path,
            "dynamic": deps_dynamic,
            "sample": deps[:8],
            "heavy": heavy[:5],
        },
        "dep_weight": dep_weight,
        "install": install,
        "install_source": install_source,
        "has_examples": has_examples,
        "example_dirs": example_dirs[:5],
        "requires_gpu": bool(sig["requires_gpu"]),
        "requires_api_key": requires_api_key,
        "api_key_hints": api_hints[:4],
        "external_services": services[:6],
        "effort": effort,
        "reasons": reasons[:6],
        "files_found": sorted(raw_files.keys()),
        "root_listed": bool(root_entries),
    }
    C.cache_set(cache_id, result)
    return result


def probe_many(repos: list[tuple[str, str]], *, no_cache: bool = False, workers: int = 6) -> dict[str, dict[str, Any]]:
    """并行探测多个仓库。repos 为 [(owner/name, language), ...]，返回 {repo.lower(): probe}。"""
    out: dict[str, dict[str, Any]] = {}

    def work(item: tuple[str, str]) -> tuple[str, dict[str, Any]]:
        repo, lang = item
        try:
            return repo.lower(), probe_repo(repo, lang, no_cache=no_cache)
        except Exception as e:  # 探测失败不影响主流程
            return repo.lower(), {"ok": False, "repo": repo, "error": str(e), "effort": "unknown"}

    if not repos:
        return out
    with ThreadPoolExecutor(max_workers=min(workers, len(repos))) as ex:
        for key, res in ex.map(work, repos):
            out[key] = res
    return out


def compact(p: dict[str, Any] | None) -> dict[str, Any]:
    """压成适合放进打分输入 / 输出候选的精简结构。"""
    if not p:
        return {"effort": "unknown"}
    if not p.get("ok", True):
        return {"effort": "unknown", "note": C.short(p.get("error"), 80)}
    return {
        "effort": p.get("effort") or "unknown",
        "dep_weight": p.get("dep_weight") or "unknown",
        "deps_count": int((p.get("deps") or {}).get("count") or 0),
        "heavy_deps": (p.get("deps") or {}).get("heavy") or [],
        "install": p.get("install") or "",
        "has_examples": p.get("has_examples"),
        "requires_gpu": bool(p.get("requires_gpu")),
        "requires_api_key": bool(p.get("requires_api_key")),
        "api_key_hints": p.get("api_key_hints") or [],
        "external_services": p.get("external_services") or [],
        "reasons": p.get("reasons") or [],
    }


def render_md(results: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for p in results:
        if not p.get("ok"):
            lines.append(f"## {p.get('repo')}\n- 探测失败：{p.get('error')}\n")
            continue
        deps = p.get("deps") or {}
        lines += [
            f"## {p.get('repo')}",
            f"- 上手成本：**{EFFORT_LABEL.get(p.get('effort'), '未知')}**（{p.get('effort')}）",
            f"- 依赖：{deps.get('count', 0)} 个（{p.get('dep_weight')}）"
            + (f"，较重：{', '.join(deps.get('heavy') or [])}" if deps.get("heavy") else ""),
            f"- 安装：{p.get('install') or '未识别'}",
            f"- 示例：{'有' if p.get('has_examples') else ('无' if p.get('has_examples') is False else '未知')}",
            f"- 隐藏门槛："
            + ("GPU " if p.get("requires_gpu") else "")
            + ("API Key " if p.get("requires_api_key") else "")
            + ("、".join(p.get("external_services") or []) or ("无" if not (p.get("requires_gpu") or p.get("requires_api_key") or p.get("external_services")) else "")),
            f"- 说明：{'；'.join(p.get('reasons') or []) or '无'}",
            "",
        ]
    return "\n".join(lines).strip()


def main() -> int:
    C.setup_stdio()
    ap = argparse.ArgumentParser(description="探测 GitHub 仓库的可运行性（依赖重量 / 示例 / 隐藏门槛 / 上手成本）")
    ap.add_argument("repos", nargs="+", help="owner/name，可多个")
    ap.add_argument("--no-cache", action="store_true", help="忽略缓存重新探测")
    ap.add_argument("--md", action="store_true", help="输出 Markdown 说明而不是 JSON")
    ap.add_argument("--env-file", default="", help="指定 .env 路径")
    args = ap.parse_args()

    C.load_env(args.env_file or None)
    results: list[dict[str, Any]] = []
    for raw in args.repos:
        repo = raw.strip().replace("https://github.com/", "").strip("/")
        if repo.count("/") != 1:
            results.append({"ok": False, "repo": raw, "error": "仓库格式应为 owner/name"})
            continue
        try:
            results.append(probe_repo(repo, no_cache=args.no_cache))
        except Exception as e:
            results.append({"ok": False, "repo": repo, "error": str(e)})
    if args.md:
        print(render_md(results))
    else:
        payload: Any = results[0] if len(results) == 1 else results
        print(json.dumps(payload, ensure_ascii=False, indent=1))
    return 0 if any(r.get("ok") for r in results) else 3


if __name__ == "__main__":
    raise SystemExit(main())
