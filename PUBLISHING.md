# 发布到 GitHub 与 AstrBot 插件市场（1.0.0）

本文件是维护者发布操作清单，不影响插件运行，已通过 `.gitattributes` 从发布包中排除。

## 0. 替换仓库占位符

本仓库中 `YOUR_GITHUB_NAME` 是占位符，发布前改成你的 GitHub 用户名（小写），例如 `akz`：

```bash
# Linux / macOS / Git Bash，在插件目录执行
grep -rl "YOUR_GITHUB_NAME" . --exclude-dir=.git --exclude=PUBLISHING.md \
  | xargs sed -i 's/YOUR_GITHUB_NAME/你的GitHub用户名/g'
```

涉及文件：`metadata.yaml`（`repo` / `social_link`）、`README.md`（克隆地址、链接）。
替换后确认没有残留：

```bash
grep -rn "YOUR_GITHUB_NAME" . --exclude-dir=.git --exclude=PUBLISHING.md || echo "已全部替换"
```

## 1. 创建并推送 GitHub 仓库

1. 在 GitHub 新建 **public** 仓库，仓库名为 `astrbot_plugin_quiz_arena`（需与 `metadata.yaml` 的 `name` 一致）。
2. 仓库**根目录直接放插件文件**（不要再套一层子目录），即本目录内容：
   `main.py`、`metadata.yaml`、`_conf_schema.json`、`quiz_arena_core/`、`data/banks/`、`tools/`、`tests/`、`README.md` 等。
3. 初始化并推送：

```bash
cd astrbot_plugin_quiz_arena
git init -b main
git add -A
git commit -m "chore: release v1.0.0"
git tag -a v1.0.0 -m "Release 1.0.0"
git remote add origin https://github.com/<你的用户名>/astrbot_plugin_quiz_arena.git
git push -u origin main
git push origin v1.0.0
```

4. 在 GitHub 仓库页右侧 **Releases → Draft a new release**，选择标签 `v1.0.0`，标题 `v1.0.0`，正文可复制 `CHANGELOG.md` 的 `1.0.0` 部分，发布。

## 2. 发布前的本地检查

```bash
python -m compileall -q main.py quiz_arena_core tests tools
python tests/test_parser.py
python tests/test_memory.py
python tests/test_custom_banks.py
python tests/test_flow_fixes.py
python tests/simulate.py
python tools/validate_bank.py "data/banks/*.json"
```

全部通过且编译无错即可。压缩包体积需 ≤ **16MB**（当前约 1.6MB，远低于上限）。

## 3. 提交到 AstrBot 插件市场

1. 打开 <https://cloud.astrbot.app/publish>，登录 / 注册 AstrBot Cloud 账号。
2. 选择 **Publish from GitHub repository**，填入仓库地址：
   `https://github.com/<你的用户名>/astrbot_plugin_quiz_arena`
3. 平台会自动读取 `metadata.yaml`，核对以下字段：
   - 插件标识：`astrbot_plugin_quiz_arena`
   - 展示名称：`答题竞技场`
   - 版本：`1.0.0`
   - 分类：`entertainment`（娱乐 / 群内小游戏）
   - 支持平台：`aiocqhttp`
   - AstrBot 版本：`>=4.13,<5`
   - 仓库地址与 `metadata.yaml` 的 `repo` 一致
4. 提交申请并等待审核；审核通过后，AstrBot WebUI 的插件市场即可搜索到「答题竞技场」。

## 4. 上架后验证

- 在 WebUI → 插件市场搜索「答题竞技场」安装，确认版本显示 `1.0.0`，Logo 正常。
- 装好后（无需手动复制 `data/banks/`）执行 `/答题 题库`，应显示 6 个题库各 500 题（共 3000 题）。
- 上传一个自定义题库 JSON，确认「上传文件」入口和导入流程正常。

## 5. 后续版本更新

1. 修改 `metadata.yaml` 的 `version`（如 `1.0.1`），同步更新 `CHANGELOG.md`。
2. 提交并推送，打新 tag（`v1.0.1`）并 push。
3. 插件市场会自动识别新版本（无需重新提交仓库），用户侧收到更新提示。

## 6. 注意事项

- 不要提交 `__pycache__/`、`.venv/`、本地配置或任何账号凭据（`.gitignore` 已覆盖常见项）。
- 仓库必须为公开仓库。
- 题库内容采用 CC BY-NC-SA 4.0，代码采用 MIT，见 `LICENSE` / `LICENSE-CONTENT.md` / `ATTRIBUTION.md`。
- 发布记录与检查结果仅代表本地验证；实际市场审核结果以 AstrBot Cloud 反馈为准。
