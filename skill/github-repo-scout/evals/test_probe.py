#!/usr/bin/env python3
"""离线自测 probe.py：用假数据验证依赖解析、隐藏门槛识别与上手成本估算，不联网、不耗 token。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import probe as P  # noqa: E402

FAKE_FILES = {
    "demo/rag": {
        "pyproject.toml": '[project]\nname = "demo-rag"\ndependencies = ["torch", "fastapi"]\n',
        "requirements.txt": "torch>=2.0\nfastapi\nredis\nnumpy\n",
        ".env.example": "OPENAI_API_KEY=\n",
    },
    "demo/tiny": {
        "requirements.txt": "requests\nclick\n",
    },
}
FAKE_README = {
    "demo/rag": (
        "# Demo RAG\npip install demo-rag\nRequires an NVIDIA GPU (CUDA).\n"
        "Set OPENAI_API_KEY before running.\nStart docker compose with postgres and redis.\n"
        "See examples/ for usage.\n"
    ),
    "demo/tiny": "# Tiny helper\npip install tiny-tool\n## Usage\nimport tiny\nNo GPU required.\n",
}
FAKE_ROOTS = {
    "demo/rag": [
        {"name": "examples", "type": "dir"},
        {"name": "docker-compose.yml", "type": "file"},
        {"name": ".env.example", "type": "file"},
        {"name": "pyproject.toml", "type": "file"},
    ],
}


def fake_raw_get(repo: str, path: str, ref: str = "HEAD", timeout: float = 20.0):
    return FAKE_FILES.get(repo, {}).get(path)


def fake_fetch_readme(repo: str, max_chars: int = 1000):
    text = FAKE_README.get(repo)
    return (text[:max_chars] if text else None), ("README.md" if text else "")


def fake_github_get(path: str, params=None, raw: bool = False):
    repo = path.replace("/repos/", "", 1).strip("/")
    if repo.endswith("/contents"):
        repo = repo[: -len("/contents")]
    return FAKE_ROOTS.get(repo, []), {}


P.C.raw_get = fake_raw_get
P.C.fetch_readme = fake_fetch_readme
P.C.github_get = fake_github_get

ok = True


def check(name: str, cond: bool, detail: str = "") -> None:
    global ok
    ok = ok and cond
    print(f"{'PASS' if cond else 'FAIL'} {name}" + (f" - {detail}" if detail else ""))


rag = P.probe_repo("demo/rag", "Python", no_cache=True, use_api=True)
check("rag_heavy", rag["dep_weight"] == "heavy" and "torch" in rag["deps"]["heavy"], f"weight={rag['dep_weight']} deps={rag['deps']}")
check("rag_gpu", rag["requires_gpu"] is True)
check("rag_api_key", rag["requires_api_key"] is True and "OPENAI_API_KEY" in rag["api_key_hints"], str(rag["api_key_hints"]))
check(
    "rag_services",
    {"docker", "postgres", "redis"} <= set(rag["external_services"]),
    str(rag["external_services"]),
)
check("rag_examples", rag["has_examples"] is True and "examples/" in rag["example_dirs"], str(rag["example_dirs"]))
check("rag_install", rag["install"] == "pip install demo-rag", rag["install"])
check("rag_effort_high", rag["effort"] == "high", f"effort={rag['effort']} reasons={rag['reasons']}")

tiny = P.probe_repo("demo/tiny", "Python", no_cache=True, use_api=False)
check("tiny_light", tiny["dep_weight"] == "light" and tiny["deps"]["count"] == 2, str(tiny["deps"]))
check("tiny_no_gpu", tiny["requires_gpu"] is False, "应识别 'No GPU required' 为否定句")
check("tiny_effort_low", tiny["effort"] == "low", f"effort={tiny['effort']} reasons={tiny['reasons']}")
check("tiny_install", tiny["install"] == "pip install tiny-tool", tiny["install"])

# 纯解析函数抽查
check("parse_requirements", P.parse_requirements("# c\nfoo[extra]>=1.0 ; python_version>'3'\n-r base.txt\nbar==2\n") == ["foo", "bar"])
pj = P.parse_pyproject('[project]\nname="x"\ndependencies=["a>=1", "b[all]"]\n[project.scripts]\nx="x:main"\n')
check("parse_pyproject", pj["name"] == "x" and pj["deps"] == ["a", "b"] and pj["entry"] == "x", str(pj))
pj2 = P.parse_package_json('{"name":"y","dependencies":{"react":"^18"},"devDependencies":{"vite":"5"},"bin":{"y":"cli.js"}}')
check("parse_package_json", pj2["name"] == "y" and pj2["deps"] == ["react"] and pj2["dev_count"] == 1 and pj2["entry"] == "y", str(pj2))

print("ALL PASS" if ok else "SOME FAILED")
raise SystemExit(0 if ok else 1)
