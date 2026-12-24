"""本机环境探测：让上手难度判断参考用户真实环境。

只读探测，不修改系统、不联网、不上传任何信息；对外只暴露「能力是否存在」，
密钥类信息只返回变量名，绝不返回取值。
"""
from __future__ import annotations

import ctypes
import importlib.metadata
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
_CACHE: dict[str, Any] = {"at": 0.0, "data": None}
_TTL = 120.0  # 秒，环境不会频繁变化
_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# 只检查这些常见包是否已安装，用来判断重依赖门槛
WATCH_PACKAGES = [
    "torch", "tensorflow", "transformers", "sentence-transformers", "vllm",
    "onnxruntime", "fastapi", "uvicorn", "streamlit", "pandas", "numpy",
    "playwright", "selenium", "opencv-python", "langchain", "langgraph", "graphrag",
]

KEY_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*(?:_API_KEY|_APIKEY|_TOKEN|_SECRET|_ACCESS_KEY|_KEY)$")
PLACEHOLDER_RE = re.compile(r"(x{4,}|your[_-]?|example|placeholder|changeme|^<|\.\.\.)", re.I)
API_NAME_RE = re.compile(r"\b[A-Z][A-Z0-9_]{2,}_(?:API_KEY|APIKEY|TOKEN|SECRET|ACCESS_KEY|KEY)\b")

# 只关注与开源项目运行相关的密钥名，避免把系统/工具自带的 token 名字带进提示词
WATCH_KEYS = {
    "DEEPSEEK_API_KEY", "GITHUB_TOKEN", "OPENAI_API_KEY", "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY", "GOOGLE_API_KEY", "AZURE_OPENAI_API_KEY", "DASHSCOPE_API_KEY",
    "HF_TOKEN", "HUGGINGFACE_HUB_TOKEN", "LANGSMITH_API_KEY", "TAVILY_API_KEY",
    "SERPAPI_API_KEY", "REPLICATE_API_TOKEN", "WANDB_API_KEY", "COHERE_API_KEY",
}
_IGNORED_KEY_PREFIX = ("WORKBUDDY_", "CODEBUDDY_", "EDITOR_SDK_")


def _run(args: list[str], timeout: float = 2.5) -> str:
    try:
        p = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=_CREATE_NO_WINDOW,
            encoding="utf-8",
            errors="replace",
        )
        return (p.stdout or "").strip()
    except Exception:
        return ""


def _gpu() -> dict[str, Any]:
    smi = shutil.which("nvidia-smi")
    if smi:
        out = _run([smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"], 3.0)
        if out:
            parts = [x.strip() for x in out.splitlines()[0].split(",")]
            vram = None
            try:
                vram = round(float(parts[1]) / 1024, 1)
            except Exception:
                pass
            return {"available": True, "kind": "cuda", "name": parts[0] or "NVIDIA GPU", "vram_gb": vram}
        return {"available": True, "kind": "cuda", "name": "NVIDIA GPU", "vram_gb": None}
    if platform.system() == "Darwin" and platform.machine().lower() in ("arm64", "aarch64"):
        return {"available": True, "kind": "mps", "name": "Apple Silicon (MPS)", "vram_gb": None}
    return {"available": False, "kind": "", "name": "", "vram_gb": None}


def _ram_gb() -> float | None:
    try:
        if os.name == "nt":
            class _MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            st = _MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(st)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return round(st.ullTotalPhys / 1024**3, 1)
            return None
        return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024**3, 1)
    except Exception:
        return None


def _packages() -> list[str]:
    found: list[str] = []
    for name in WATCH_PACKAGES:
        try:
            found.append(f"{name}=={importlib.metadata.version(name)}")
        except Exception:
            continue
    return found


def _configured_keys() -> list[str]:
    """返回已配置的密钥变量名（不含取值），来源：白名单内的环境变量 + 项目 .env。"""
    names: set[str] = set()

    def _ok(name: str, value: str) -> bool:
        if not name or not value or name.startswith(_IGNORED_KEY_PREFIX):
            return False
        if not KEY_NAME_RE.match(name) or PLACEHOLDER_RE.search(value):
            return False
        return True

    for k, v in os.environ.items():
        if k in WATCH_KEYS and _ok(k, v):
            names.add(k)
    env_file = BASE_DIR / ".env"
    if env_file.is_file():
        try:
            for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip().strip('"').strip("'")
                if _ok(k, v):
                    names.add(k)
        except Exception:
            pass
    return sorted(names)


def _short_gpu(name: str) -> str:
    s = (name or "GPU").replace("NVIDIA GeForce ", "").replace("NVIDIA ", "")
    for suffix in (" Laptop GPU", " GPU", " (MPS)"):
        if s.endswith(suffix):
            s = s[: -len(suffix)]
    return s.strip() or "GPU"


def brief(env: dict[str, Any]) -> str:
    gpu = env.get("gpu") or {}
    py = ".".join((env.get("python") or "?").split(".")[:2])
    parts = [env.get("os") or "未知系统", f"Py {py}"]
    parts.append(_short_gpu(gpu.get("name") or "") if gpu.get("available") else "无 GPU")
    parts.append("Docker ✓" if env.get("docker") else "无 Docker")
    return " · ".join(parts)


def collect(force: bool = False) -> dict[str, Any]:
    """探测并缓存本机环境；force=True 强制重新探测。"""
    now = time.time()
    if not force and _CACHE["data"] and now - float(_CACHE["at"]) < _TTL:
        return _CACHE["data"]

    sysname = platform.system() or ""
    os_name = {"Windows": "Windows", "Darwin": "macOS", "Linux": "Linux"}.get(sysname, sysname or "Unknown")
    release = platform.release()
    if sysname == "Windows":
        try:
            if sys.getwindowsversion().build >= 22000:
                release = "11"
        except Exception:
            pass

    docker_bin = shutil.which("docker")
    node_bin = shutil.which("node")
    data: dict[str, Any] = {
        "os": os_name,
        "os_release": release,
        "arch": platform.machine(),
        "python": platform.python_version(),
        "cpu_count": os.cpu_count(),
        "ram_gb": _ram_gb(),
        "gpu": _gpu(),
        "docker": bool(docker_bin),
        "node": _run([node_bin, "-v"], 2.0) if node_bin else "",
        "git": bool(shutil.which("git")),
        "uv": bool(shutil.which("uv")),
        "pip": bool(shutil.which("pip") or shutil.which("pip3")),
        "configured_keys": _configured_keys(),
        "packages": _packages(),
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    data["brief"] = brief(data)
    _CACHE.update(at=now, data=data)
    return data


def compact(env: dict[str, Any]) -> dict[str, Any]:
    """压成适合放进打分提示词的紧凑结构（不含任何密钥取值）。"""
    gpu = env.get("gpu") or {}
    return {
        "os": env.get("os"),
        "python": env.get("python"),
        "ram_gb": env.get("ram_gb"),
        "gpu": {
            "available": bool(gpu.get("available")),
            "name": gpu.get("name") or "",
            "kind": gpu.get("kind") or "",
        },
        "docker": bool(env.get("docker")),
        "node": env.get("node") or "",
        "has_api_keys": env.get("configured_keys") or [],
        "installed_packages": [p.split("==")[0] for p in (env.get("packages") or [])],
    }


def match_run(run: dict[str, Any] | None, env: dict[str, Any]) -> dict[str, Any]:
    """把项目门槛（probe 的 runnability）和本机环境对一下，给出「对你」的结论。"""
    run = run or {}
    blockers: list[str] = []
    notes: list[str] = []
    gpu = env.get("gpu") or {}

    if run.get("requires_gpu"):
        if gpu.get("available"):
            notes.append(f"本机有 GPU（{gpu.get('name') or '可用'}），可尝试本地跑")
        else:
            blockers.append("项目需要 GPU/CUDA，本机未检测到 NVIDIA GPU")

    services = [str(s).lower() for s in (run.get("external_services") or [])]
    docker = bool(env.get("docker"))
    if "docker" in services and not docker:
        blockers.append("项目需要 Docker，本机未安装 Docker")
    other = [s for s in services if s != "docker"]
    if other:
        if docker:
            notes.append("外部服务（" + "、".join(other[:3]) + "）可用本机 Docker 启动")
        else:
            blockers.append("需要外部服务：" + "、".join(other[:3]) + "（本机无 Docker，需自行安装）")

    if run.get("requires_api_key"):
        hints = [str(h) for h in (run.get("api_key_hints") or [])]
        keys = set(env.get("configured_keys") or [])
        names: list[str] = []
        for h in hints:
            for n in API_NAME_RE.findall(h):
                if n not in names:
                    names.append(n)
        if names:
            have = [n for n in names if n in keys]
            miss = [n for n in names if n not in keys]
            if have:
                notes.append("已检测到 " + "、".join(have[:2]) + " 配置")
            if miss:
                blockers.append("需要配置 " + "、".join(miss[:2]) + "（尚未在 .env 检测到）")
        else:
            hint_txt = "、".join(h[:30] for h in hints[:2])
            blockers.append(
                "需要配置 API Key/Token：" + hint_txt if hint_txt else "需要按 README 配置 API Key/Token（未识别具体变量名）"
            )

    install = str(run.get("install") or "")
    if re.match(r"^\s*uv\s", install) and not env.get("uv"):
        notes.append("安装命令用到 uv，本机未检测到 uv（可先安装 uv，或改用 pip）")

    heavy = [str(d).lower() for d in (run.get("heavy_deps") or [])]
    if heavy:
        installed = {p.split("==")[0].lower() for p in (env.get("packages") or [])}
        missing = [d for d in heavy if d not in installed and d.replace("_", "-") not in installed]
        if missing:
            notes.append("重依赖未安装：" + "、".join(missing[:3]))

    effort = str(run.get("effort") or "unknown")
    if blockers:
        verdict = "需先补齐环境：" + blockers[0]
    elif effort == "low":
        verdict = "本机基本可直接跑"
    elif effort == "medium":
        verdict = "本机可跑，需装依赖或做简单配置"
    elif effort == "high":
        verdict = "门槛较高，建议先看示例或借助云端环境"
    else:
        verdict = "门槛未知，建议先读 README 的安装步骤"

    return {"verdict": verdict, "blockers": blockers[:4], "notes": notes[:4]}


if __name__ == "__main__":
    import json

    print(json.dumps(collect(force=True), ensure_ascii=False, indent=2))
