# GitHub AI 搜索

用一句话搜遍 GitHub 的 AI 搜索网页：**DeepSeek（Function Calling Agent）+ GitHub REST API + FastAPI + SSE 流式输出**。

架构和课程里的 ReAct Agent 一致：模型不直接回答，而是先自己决定调用哪些 GitHub 工具（搜仓库 / 搜 Issue / 读 README），拿到真实数据后再生成带引用编号的中文回答；页面右侧实时展示 Agent 的调用轨迹。

## 功能

- **自然语言搜索**：中文描述需求，AI 自动转成英文检索词，支持按 star / 最近更新 / 相关度排序；搜索框下方有「排序」「时间」两个下拉（近半年 / 近一年 / 近两年内有更新），选择会记住并在工具层强制生效（`sort` 与 `pushed:>` 限定符），模型不能自行改掉
- **多工具 Agent**：`search_repositories`、`search_issues`、`get_repo_readme`，教学模式额外使用 `get_repo_tree`（看仓库目录）、`get_file_content`（读源码文件），配置 `GITHUB_TOKEN` 后还会启用 `search_code`
- **教学模式（教我实现）**：用户不懂某个项目/功能怎么实现时，切到「🎓 教我实现」模式，AI 会搜索可参考的开源项目 → 读 README → 看目录结构 → 读关键源码，最后按「一句话思路 / 可参考项目 / 实现步骤 / 最小代码骨架 / 常见坑」给出教学，代码片段注明 `参考自 owner/repo: path`
- **经验卡片（省 token）**：每次教学回答会自动提炼成短卡片（要点 + 步骤 + 参考仓库）存到 `data/lessons.json`；下次问到相似主题时自动检索命中并注入上下文，同时把工具轮数收紧为最多 1 轮补查，重复主题通常不再检索、直接复用（实测同一主题第二次提问从 7 次工具调用 / 70s 降到 0-2 次 / 4-5s）。工具结果另有 10 分钟进程内缓存，重复调用不再请求 GitHub
- **打分选型 + 用户拍板（省 token）**：切到「🎯 打分选型」后，AI 只做轻量检索（搜仓库 + 读 3-4 个 README，不写长回答），再用独立的结构化评分调用按 5 个维度打分并点评：
  - 需求匹配（0-30）、热度口碑（0-20）、维护活跃（0-20）、易读/教学价值（0-15）、易上手（0-15），总分 100
  - 每个候选给出推荐理由、优点、风险、适合场景，并标出「🎯 AI 推荐」；评分只允许来自真实检索到的仓库，越界的仓库会被丢弃
  - **上手难度可解释**：复用 Skill 的 `probe.py` 对候选仓库做静态门槛探测（依赖数量/重依赖、示例、安装命令、是否需要 GPU / API Key / Docker 等外部服务），评分卡上多一个可展开的「上手难度」面板，展示 低/中/高 + 探测依据 + 逐项门槛
  - **结合用户本机环境**：`env_probe.py` 只读探测本机系统、Python、内存、GPU（nvidia-smi / Apple Silicon）、Docker、Node、Git/pip/uv、已配置的密钥变量名、常见 Python 包；打分时把环境快照交给模型，卡片上给出「对你」的结论（如「需先补齐环境：需要配置 OPENAI_API_KEY」）。顶栏「本机环境」按钮可查看详情并重新检测；密钥只显示是否已配置，不返回取值
  - 评分结果以卡片展示后**由用户决定**：点某个项目的「✅ 参考它写代码」，AI 只读取该仓库（目录 + README + 2-3 个关键文件）后写代码，**不再搜索其他项目**；或点「✍️ 都不参考，直接写」，直接用模型自身知识写（0 次工具调用）
  - 每次回答都会显示实际消耗的模型 token（`⚡ 8.2k tokens`），方便直观对比省了多少
- **流式回答**：SSE 逐字输出 Markdown 回答，回答中的 `[1]` `[2]` 可点击定位到来源卡片
- **来源可追溯**：仓库卡片展示 Star、Fork、语言、更新时间、Topics；Issue 卡片展示状态、评论数
- **调用轨迹可视化**：右侧时间线实时显示每一步调用了什么工具、参数是什么、命中多少条
- **多轮追问**：同一个对话里继续提问会自动带上最近 6 轮上下文（后端 `/api/chat` 接收 `history` 参数，Streamlit 面板走 `run_agent(query, history)`）。追问可以直接基于上文回答（如“这几个里哪个最适合新手？”），需要新信息时 Agent 仍会再调工具；追问未调工具时自动沿用上一轮的来源卡片，引用编号仍可点击。顶栏「新对话」/ 侧边栏「🆕 新对话」可随时清空上下文；回看历史记录会同时恢复当时的对话上下文，可以接着追问。
- **历史问答**：
  - 原生网页版：顶栏「历史」按钮打开抽屉，记录保存在服务端 `data/web_history.json`（最多 30 条，浏览器 `localStorage` 仅作首屏缓存与兜底），换浏览器或清缓存也不丢；点击可回看当时的回答、来源卡片、评分结果和调用轨迹，并恢复当时的排序 / 时间选择；支持单条删除与清空
  - Streamlit 面板：侧边栏「历史问答」列表，记录持久化到 `data/history.json`（最多 30 条），重启面板后仍可回看
- **导出 Markdown 报告**：回答卡片右上角「⬇ 导出报告」把当前结果下载为 `.md`——搜索 / 教学 / 写代码模式导出回答 + 引用来源 + 调用轨迹；打分选型导出结论 + 候选对比表 + 每个候选的维度分、优缺点、上手难度与本机缺口

## 快速开始

```bash
cd GitHub-AI搜索
python -m pip install -r requirements.txt

# 方式一：复制 .env.example 为 .env，填入 DEEPSEEK_API_KEY
# 方式二：直接设置环境变量
set DEEPSEEK_API_KEY=sk-你的密钥

python app.py
```

浏览器打开 <http://127.0.0.1:8010>。

也可以双击 `run.bat` 启动（Windows）。

## 环境变量

| 变量 | 必填 | 说明 |
| --- | --- | --- |
| `DEEPSEEK_API_KEY` | 是 | DeepSeek API 密钥 |
| `DEEPSEEK_MODEL` | 否 | 默认 `deepseek-chat` |
| `DEEPSEEK_BASE_URL` | 否 | 默认 `https://api.deepseek.com/v1` |
| `GITHUB_TOKEN` | 否 | 建议填写：搜索限额从 10 次/分钟大幅提升，并解锁代码搜索 |
| `APP_PORT` | 否 | 默认 `8010` |

## 两个可视化入口

| 入口 | 启动方式 | 地址 | 说明 |
| --- | --- | --- | --- |
| 原生网页版 | `python app.py` | http://127.0.0.1:8010 | FastAPI + 手写 HTML/CSS/JS，SSE 流式，界面最精致 |
| Streamlit 面板 | `streamlit run streamlit_app.py`（或双击 `run_streamlit.bat`） | http://127.0.0.1:8501 | 复用同一套 Agent 逻辑，适合课程演示 / 实验报告截图，无需单独启动后端 |

Streamlit 面板包含：侧边栏（模型与 Token 状态、可用工具、示例问题一键提问、教学记忆管理）、模式切换（🔍 找项目 / 🎓 教我实现 / 🎯 打分选型）、流式 Markdown 回答、来源卡片（打分模式为评分卡片 + 参考按钮）、右侧 Agent 调用轨迹（每步工具、参数、命中条数）。

打分选型在 Streamlit 中的流程：评分完成后，每张候选卡片下方会列出「🎯 推荐 · ✅ 参考 … 写代码」按钮和「✍️ 都不参考，直接写代码」；点击后进入参考写代码阶段，评分卡片折叠在「🎯 候选评分与推荐（可换一个参考项目重新生成）」中，可随时换参考或继续追问。

### 原生网页版背景壁纸

原生网页版的背景来自 Wallpaper Engine 创意工坊壁纸 `3757825891`（Deltarune 悬崖日落场景）。做法：解包 `scene.pkg`（PKGV0024 → 按 TEXV0005/TEXB0004 格式解码 DXT5/DXT1 纹理为 PNG）→ 把天空渐变、云层、太阳、远山剪影、海面、悬崖平台和三名角色按构图合成为 `static/bg-cliff.jpg`（1920×1080）→ 页面用 `body` 背景固定铺满，再叠一层 `body::before` 半透明遮罩（未搜索时较透，搜索后加深），保证正文可读。想换图时直接替换 `static/bg-cliff.jpg` 即可。

> 页面缓存：`/` 返回 `Cache-Control: no-cache, must-revalidate`，避免改版后浏览器仍用旧 HTML（旧版会出现顶栏缺失 / 顶部被裁）；`body` 用 `overflow-x: clip` 而不是 `hidden`，防止 sticky 顶栏失效。

## 项目结构

```
GitHub-AI搜索/
├── app.py              # FastAPI 后端：Agent 循环 + 打分选型（run_score）+ SSE 流式接口（search / teach / code 三套提示词）
├── github_tools.py     # GitHub 工具实现 + Function Calling 工具定义
├── env_probe.py        # 本机环境探测（系统 / GPU / Docker / 工具链 / 已配密钥名），用于判断上手难度
├── lessons.py          # 经验卡片：教学回答提炼、检索与注入（省 token）
├── config.py           # 配置（自动读取 .env）
├── static/index.html   # 原生网页前端（无构建依赖）
├── static/bg-cliff.jpg # 原生网页版背景壁纸（由 Wallpaper Engine 壁纸 3757825891 解包合成）
├── streamlit_app.py    # Streamlit 可视化面板（复用 app.run_agent）
├── .streamlit/config.toml  # Streamlit 暗色主题与端口配置
├── data/history.json   # Streamlit 面板的历史问答（首次提问后自动生成）
├── data/web_history.json  # 原生网页版的历史问答（首次提问后自动生成，最多 30 条）
├── data/lessons.json   # 教学经验卡片（首次教学后自动生成，最多 80 张）
├── requirements.txt
├── .env.example
├── run.bat             # 启动原生网页版
└── run_streamlit.bat   # 启动 Streamlit 面板
```

## 接口

- `GET /`：前端页面
- `GET /api/health`：检查模型与 Token 状态、可用工具、模式列表、评分维度、经验卡片数量
- `GET /api/env`：本机环境探测结果（`?refresh=1` 强制重新检测）；只返回能力与密钥变量名，不含任何密钥取值
- `GET /api/history`：网页端历史问答列表（服务端保存，最多 30 条）
- `POST /api/history`：保存一条历史记录（字段白名单 + 长度裁剪后写入 `data/web_history.json`）
- `DELETE /api/history/{id}`：删除单条记录；`DELETE /api/history`：清空全部
- `POST /api/chat`：SSE 流式问答，请求体 `{"query": "...", "history": [{"query": "上一轮问题", "answer": "上一轮回答"}], "mode": "search", "sort": "stars", "recent": 365}`（`history` 可省略，最多取最近 6 轮；`sort` 可选 `stars` / `updated` / `best-match`，`recent` 为只保留最近 N 天内有推送的仓库，0 表示不限）
  - `mode` 取值：`search`（找项目）、`teach`（教我实现）、`score`（打分选型，走 `run_score`）、`code`（参考写代码）
  - `code` 模式额外接收 `refs`：用户选定的参考仓库数组（如 `[{"title": "owner/repo", "url": "...", "stars": 1234}]`）；`refs` 为空表示都不参考、直接写

SSE 事件类型：`tool_call`（开始调用工具）、`tool_result`（工具结果与来源卡片）、`score_result`（打分选型的结构化候选：summary / items / dimensions / usage）、`usage`（本轮模型 token 用量）、`notes`（命中经验卡片）、`notes_saved`（本次回答已存为卡片）、`delta`（回答增量）、`discard`（撤回过渡语或泄漏的工具标记）、`done`、`error`。

## 这算不算 Skill？

当前形态更准确的说法是：**一个自带前端、带人工拍板的 Agent 应用**，但里面已经沉淀了 Skill 的核心资产，只差一层包装：

| 要素 | 项目里的对应物 | 是否具备 Skill 特征 |
| --- | --- | --- |
| 可复用的方法论 / 评分标准（rubric） | `app.py` 的 `SCORE_DIMENSIONS` + `SCORE_PROMPT` / `SCORE_JSON_PROMPT` / `CODE_PROMPT` | 是：五维评分、先轻检索再打分、只读选定仓库都是固定套路，与具体问题无关 |
| 经验沉淀、越用越省 | `lessons.py` + `data/lessons.json` | 是：把一次教学提炼成卡片，相似问题命中后直接复用、少调工具 |
| 可供外部 AI 调用的接口 | 工具函数（`github_tools.py`）与 SSE 接口 | 尚未按 Skill / MCP 协议封装 |
| 打包规范 | 无 `SKILL.md`，不是可被 Claude Code / Cursor / WorkBuddy 直接加载的技能包 | 否 |
| 人工决策环节 | 用户点「参考它写代码」/「直接写」 | 应用层特色，纯 Skill 里通常由模型或调用方自己决定 |

如果要把它变成真正的 Skill / 给别的 AI 用，有两条路：

1. **打包成 Skill（已完成）**：成品在 `skill/github-repo-scout/`，已同步安装到 `~/.workbuddy/skills/github-repo-scout/`。
   - `SKILL.md`：触发条件、四步流程（`scout.py` 打分 → 用户确认 → `inspect_repo.py` 只读选定仓库 → 按模板写代码）、省 token 规则。
   - `scripts/scout.py`：一条命令完成「改写关键词 → 搜 GitHub（不贴合自动换词重搜）→ 读 README 摘要 → 可运行性探测 → 五维打分（默认 2 次取均值）」，输出精简 JSON / Markdown，6 小时磁盘缓存；支持 `--runs`、`--recent`（`pushed:>日期` 过滤）、`--lang`。
   - `scripts/probe.py`：静态探测「能不能跑起来」——读 `pyproject.toml` / `requirements.txt` / `package.json` 等依赖清单（含 monorepo 子目录）与 README，给出依赖重量、安装命令、示例、GPU / API Key / 外部服务等隐藏门槛和上手成本（low / medium / high）。
   - `scripts/inspect_repo.py`：读取选定仓库的 README / 目录 / 指定文件（默认截断 120 行），`--probe` 可附带上手成本探测；README 与源码走 `raw.githubusercontent.com`，API 限速时目录树自动降级为解析仓库网页当前目录。
   - `scripts/_common.py`：零第三方依赖（仅标准库）的 GitHub / DeepSeek 请求、缓存封装与 README 防注入清洗。
   - `references/scoring-rubric.md`：五维评分口径、分数锚点、runnability 与 stability 字段说明；`references/code-from-ref.md`：选定仓库后的实现模板。
   - `evals/queries.json` + `evals/run_eval.py`：10 条评测查询的回归评测（默认 2 次打分，报告含命中率、一致性、token 与耗时；当前基线推荐命中 10/10、Top3 10/10、第一名一致 10/10、平均约 11.3k tokens / 41.6 秒，`--runs 1` 约 5–6k tokens）；`evals/test_security.py` / `evals/test_probe.py`：README 防注入与可运行性探测的离线自测。
   - 安全：`scout.py` 会清洗 README 中的指令注入行、用 `<untrusted_readme>` 隔离并在系统提示词中声明不可信，被标记仓库会强制追加风险提示（`security.readme_injection_flagged`）。
   - 手动运行：`python skill/github-repo-scout/scripts/scout.py "Python 把 PDF 转成 Markdown" --md`（加 `--runs 1` 更省 token）；需要 `DEEPSEEK_API_KEY`，建议配置 `GITHUB_TOKEN`（否则 GitHub 核心接口 60 次/小时，容易限速）。
2. **反向包装成 MCP Server（可选，未做）**：把 `search_repositories`、`get_repo_readme`、`get_repo_tree`、`get_file_content` 和一个 `score_candidates` 工具暴露成 MCP 工具，让 Claude Desktop / Cursor 直接调用；也可以再加一个「搜 GitHub → 打分 → 读选定仓库写代码」的高层工具。这正好对应课程的 MCP 主题。

## 常见问题

- **提示 GitHub API 请求次数达上限**：未登录的搜索接口限速 10 次/分钟，等一分钟再试，或在 `.env` 配置 `GITHUB_TOKEN`。
- **搜索效果不好**：GitHub 对中文检索支持较弱，AI 会自动翻译关键词；也可以在问题里补充英文关键词、语言或星数要求。
- **页面提示未配置 DEEPSEEK_API_KEY**：检查 `.env` 文件是否和 `app.py` 在同一目录，或环境变量是否已生效。
- **报错 `Decompressor.decompress() got an unexpected keyword argument 'output_buffer_limit'`**：这是系统里 brotli/brotlicffi 解压库版本较旧、与 HTTP 客户端的 Brotli 解压不兼容导致的。项目已在两处显式禁用 br 压缩（LLM 客户端 `default_headers={"Accept-Encoding": "gzip, deflate"}`、GitHub 请求头 `Accept-Encoding: identity`），拉取最新代码重启即可，无需手动升级 brotli。
