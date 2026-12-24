# dsh-plugin-github-repo-scout

DeepSeek Harness (DSH) 插件：在左侧栏加一个 **「GitHub 选型」** 入口，点开是中央面板，输入需求即可检索 GitHub 开源项目、读 README 摘要、五维打分并给上手门槛结论——先选型再写码，省 token。

## 安装

**方式一：本地目录（推荐，立即可用）**

在 DSH 左侧栏 **插件 → 添加插件**，填入本目录的绝对路径，例如：

```
D:\cuteFTP\大模型应用\GitHub-AI搜索\dsh-plugin
```

安装后**重启 DSH**，左侧栏会出现「GitHub 选型」入口。

**方式二：GitHub 仓库**

把本目录推到 GitHub 仓库根目录（仓库里 `package.json` 必须在顶层），在「添加插件」填仓库地址：

```
https://github.com/<owner>/<repo>
```

## 使用

1. 点左侧栏「GitHub 选型」
2. 输入需求（如「用 Python 写一个 MCP 服务器，帮我找参考项目」），可选语言 / 候选数 / 打分次数 / 更新时间范围
3. 点「开始检索打分」，等待 15–60 秒，查看评分卡片：
   - 五维分数：需求匹配 30 / 热度口碑 20 / 维护活跃 20 / 易读价值 15 / 易上手 15
   - 推荐理由、优点、风险、适合场景
   - 上手门槛：低/中/高 + 静态探测依据（依赖数量、示例、GPU、API Key、外部服务）

## 依赖与配置

- 本机 Python 3（插件自带 `scripts/`，纯标准库，无需 pip 安装）
- 环境变量 `DEEPSEEK_API_KEY`（语义打分；没有则降级为按 star 排序）
- 环境变量 `GITHUB_TOKEN`（可选，建议配置以避免 60 次/小时限速）
  - 插件会从系统环境变量或 `~/.github-scout.env` 读取
  - 想指定解释器：设置 `DSH_SCOUT_PYTHON` 为 python 可执行文件路径

## 结构

```
dsh-plugin/
├── package.json        # dsh.bundle.patch + dsh.client 声明
├── cordis.patch.yml    # 把插件插入 DSH profile 配置树
├── index.js            # Host 半侧：/dsh-github-repo-scout/status 与 /run 路由，调用 scout.py
├── client.js           # 浏览器半侧：sidebar.panellist 图标 + main 面板
├── scripts/            # scout.py / probe.py / inspect_repo.py / _common.py
├── icon.svg
└── README.md
```

## 接口

- `GET /dsh-github-repo-scout/status`：检查 Python、脚本、密钥是否就绪（不返回密钥取值）
- `POST /dsh-github-repo-scout/run`：`{ query, lang?, top?, runs?, recent?, noCache? }` → 返回 `scout.py` 的 JSON 结果

## License

MIT
