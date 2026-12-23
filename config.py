"""GitHub AI 搜索 - 全局配置。

所有配置均可通过环境变量覆盖；同目录下的 .env 文件也会被自动读取
（优先级：系统环境变量 > .env 文件 > 代码默认值）。
"""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"


def _load_dotenv(path: Path) -> None:
    """极简 .env 解析器，避免额外依赖 python-dotenv。"""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv(BASE_DIR / ".env")

# ---- DeepSeek 大模型（OpenAI 协议兼容）----
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")
TEMPERATURE = 0.3
MAX_AGENT_ROUNDS = 3  # Agent 最多「思考-调工具」几轮（最后一轮不再给工具，强制收敛成回答）
MAX_TEACH_ROUNDS = 4  # 教学模式允许的轮数稍多（搜索 -> 看目录/README -> 读源码）
MAX_SCORE_TOOL_ROUNDS = 2  # 打分选型：先最多 2 轮「搜索 + 读 README」，再单独结构化打分
MAX_CODE_ROUNDS = 2  # 参考写代码：先看目录/README，再读 2-3 个关键文件，然后写代码

# ---- GitHub API ----
# 不填 Token 也能搜索仓库/Issue（限速较低：搜索 10 次/分钟）；
# 配置 GITHUB_TOKEN 后限额大幅提高，并且解锁代码搜索（search_code）。
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
GITHUB_API = "https://api.github.com"
GITHUB_TIMEOUT = 20.0

# ---- Web 服务 ----
HOST = os.getenv("APP_HOST", "127.0.0.1")
PORT = int(os.getenv("APP_PORT", "8010"))
