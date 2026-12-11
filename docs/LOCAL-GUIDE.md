# 本机安装、接入与故障恢复

## 首次运行

从项目 GitHub Releases 获取完整 Windows x64 ZIP，解压后运行 `bin\GoldenFinger.exe`。保留 `golden-finger.runtime` 和配套 MCP EXE。主界面会显示普通用户或管理员权限；执行命令继承窗口权限。

本轮没有更改自动审批计时、策略、默认值或配置迁移。日常操作见 README 的“想自己点，还是让倒计时帮忙？”，完整策略见[技术说明](TECHNICAL-REFERENCE.md#轮询与执行设置)。

## 稳定安装目录

发行包附带 `bin\GoldenFingerSetup.exe`，无需另装 Python。以下命令从解压后的包目录执行；选择自己拥有写入权限的固定目录：

```powershell
.\bin\GoldenFingerSetup.exe install . --root "$env:LOCALAPPDATA\GoldenFingerApp"
.\bin\GoldenFingerSetup.exe status --root "$env:LOCALAPPDATA\GoldenFingerApp"
```

安装器在固定目录内保存完整版本和 `active.json`，生成稳定启动入口。它不会配置开机启动、创建桌面快捷方式、修改 Codex 配置或自动启动程序。

- `GoldenFinger.cmd`：启动当前版本窗口。
- `golden-finger-mcp.cmd`：启动当前版本连接器，供支持命令式 MCP 配置的客户端使用。
- `GoldenFingerSetup.cmd`：管理当前安装。

这些入口依赖 Windows PowerShell，不要求 Python；组织策略禁止执行脚本时，可使用 `status` 返回的完整 EXE 路径，遵守本机策略，不绕过系统限制。

不要从未知来源安装。ZIP 的 `--sha256` 必须使用可信发布页面提供的摘要；包内清单用于检查完整性，本身不证明发布者身份。

## 接入 Codex

1. 在 Codex 支持的插件安装入口导入 `status` 显示的 `plugin_directory` 完整目录。
2. 如果客户端没有本地目录导入入口，按该客户端支持的插件市场流程安装；不要编辑 Codex 私有数据库或伪造缓存安装。
3. 在你信任的项目聊天中打开输入框旁的权限菜单，手动选择「完全访问」。该模式会取消 Codex 的本地命令沙箱和对应审批，命令可按 Codex 进程的用户权限运行。需要保留沙箱时，可继续使用金手指处理普通问询。安装器只提供说明，权限由你在 Codex 里选择。 [Codex 权限说明](https://learn.chatgpt.com/docs/agent-approvals-security#run-without-approval-prompts)
4. 如需试用仍可能出现的本机跨会话发送审批，在 Desktop 的「设置 → Hooks」审查并信任金手指的 `PermissionRequest` Hook。窗口会显示目标和完整发送参数供手动确认。只有 Codex 实际派发给 Hook 的事件才走这条路径。 [Codex Hook 文档](https://learn.chatgpt.com/docs/hooks#permissionrequest)
5. 打开金手指的「接入检查」，在要使用的聊天中调用 `relay_health`，确认窗口和连接器的版本及 build ID 匹配。
6. 提交一条仅返回文字的请求，确认该聊天收到终态结果。普通问询和原生 Hook 的接入各自验收。

让 Agent 代为安装时，可直接复制[首页开头的安装提示词](../README.md)。它可以完成下载、SHA-256 校验和安装，再按当前客户端支持的插件市场或安装入口接入；需要在客户端点击安装、刷新或重启时，应明确交接。插件接入方式以 [OpenAI 官方文档](https://developers.openai.com/plugins/build/plugins) 为准，不能把写入安装文件等同于插件已在当前聊天启用。

如需复制完整活动插件到另一个导入目录：

```powershell
.\bin\GoldenFingerSetup.exe export D:\Plugins\GoldenFinger --root "$env:LOCALAPPDATA\GoldenFingerApp"
```

导出目标必须不存在，避免覆盖现有插件内容。导出后仍需通过客户端支持的方式安装和启用。

## 在项目中启用或解绑

首次在 Codex 项目中说“在当前项目启用金手指”，Agent 会把路由写入该项目根的 `AGENTS.md`。已有 `AGENTS.override.md` 的项目使用这个生效文件。其他项目和无项目对话各自按自己的配置运行。

在同一项目中说“解绑金手指”即可删除绑定。也可以从完整安装包的 `bin` 目录直接运行：

```powershell
.\GoldenFingerSetup.exe bind-project --project-root 'D:\我的项目'
.\GoldenFingerSetup.exe project-status --project-root 'D:\我的项目'
.\GoldenFingerSetup.exe unbind-project --project-root 'D:\我的项目'
```

## 更新与回退

更新前结束或明确终止正在运行的请求，正常关闭窗口及旧 MCP 连接器。安装器遇到安装根内的运行中 EXE 会拒绝切换版本。

```powershell
.\bin\GoldenFingerSetup.exe install D:\Downloads\golden-finger-0.6.0-windows-x64.zip --root "$env:LOCALAPPDATA\GoldenFingerApp"
.\bin\GoldenFingerSetup.exe rollback --root "$env:LOCALAPPDATA\GoldenFingerApp"
```

更新会先校验并复制到新版本目录，再切换活动指针；保留上一个版本供回退。回退也会校验目标版本。失败时不要手动拼装不同版本的 EXE 和 runtime。

若 Codex 导入的是具体版本目录或复制的缓存，升级/回退后需要按客户端支持的方式重新导入或更新插件，并重新连接 MCP。稳定启动入口不会修改客户端已经启动的连接器。窗口内存请求不跨重启恢复，也不会自动重放命令。

## 等待、执行与终止

- **待确认 → 停止**：取消等待，既不批准也不拒绝。
- **已获批排队 → 终止**：移出执行队列，命令不会启动。
- **正在执行 → 终止**：结束该请求的进程树，保留已经采集的输出；不会撤销已发生的更改。
- **Codex 停止当前调用**：取消通知及时处理；如果命令已经开始，不把停止等待解释成终止执行。需要明确调用 `terminate_command` 或点击窗口“终止”。

最多并发执行 4 条命令；同一实际 Git 工作区的子目录串行，非仓库目录按实际工作目录串行。来源标签仅用于显示，不作为身份认证。排队时显示排队状态，执行超时从实际执行阶段计算。

输出会标记采集截断或传输截断；看到截断标记不能把当前片段当作完整日志。进程结果和退出码优先返回。

## 通知、托盘与摘要

“更多 → 通知与选择偏好”可以选择是否唤起、置顶、自动选中新请求。偏好保存在独立的 `window-preferences.json`，不会改变审批设置。

“收起到系统托盘”只在托盘图标成功创建后隐藏窗口。托盘菜单可重新打开或退出；退出仍受当前活动请求的关闭确认保护。窗口的关闭按钮保持退出语义，不会悄悄改为托盘常驻。

“导出脱敏操作摘要”仅在用户选定文件时落盘；包括请求指纹、时间、审批方式、执行阶段和结果代码。不会写入原始命令、输出、令牌、任务标题或项目路径。摘要仅覆盖当前窗口内仍保留的有限历史，不是永久审计系统。

## 故障定位

| 现象 | 检查与处理 |
|---|---|
| 窗口正常，聊天找不到工具 | 检查插件安装/启用和当前聊天工具注册，不要仅重开窗口 |
| 构建不匹配 | 窗口与 MCP 换成同一完整发行包，关闭旧连接后重新连接 |
| 启用状态尚未确认 | 可能没有可识别配置、配置冲突或读取失败；以客户端插件设置为准 |
| 命令长时间排队 | 同工作区已有运行命令，或全局执行槽已满；可终止对应排队项 |
| Job Object 检测失败 | 查看检测错误码；此时不要承诺进程树约束已可用 |
| 更新提示正在运行 | 正常关闭对应窗口和连接器，再重试；安装器不会强杀进程 |
| 已执行但输出不全 | 检查 `stdout_truncated` / `stderr_truncated` 等标记 |
| 关闭窗口后旧请求消失 | 请求只在内存中，不恢复、不重放；核对实际副作用后决定下一步 |

## 验收清单

自动回归覆盖：长等待取消、取消与提交竞态、单请求终止、挂起启动与 Job 绑定、同项目排队、大中文双路输出、配置诊断、版本安装/升级/回退、恶意 ZIP 路径、完整头图资产及 EXE 自检。

发行构建采用固定 Python 版本，CI 单测覆盖 3.13 和 3.14。以下环境需要在对应机器手工验收，不能由本机测试代替：Windows 10/11 干净安装、多显示器、100%/150%/200% DPI、屏幕阅读器、受限组织策略、托盘重启恢复。

0.4.0 引入的语义确认、按钮映射和原始首项选择见[问询映射](../skills/golden-finger/references/decision-mapping.md)，该历史版本使用协议 8。当前 0.6.0 的协议和操作见下节，窗口与连接器必须配套升级。0.3.1 的短等待、恢复、环境预检、输出分页与损坏修复见 [迭代指南](ITERATION-031.md)。5 秒行为保持不变，长期运行验证按用户要求后续安排。

## 0.6.0 接入与日常操作

- 单选题点「同意」仍选第一项。需要其他答案时，点「选其他」再点「提交答案」，回执保留选项原始 ID 和位置。

- 接入检查先显示可执行的引导，提供复制聊天测试和修复任务；详细诊断继续保留。只有真实连接器取回回执，才显示最近实测成功；此证据不认证当前聊天，也不代表 Agent 已执行后续动作。
- 顶部可切换紧凑模式和完整视图。紧凑模式可临时展开队列，按 Esc 返回。视图偏好独立保存，不改变自动审批参数。
- 操作按钮、键盘选择或查看详情时保护当前请求。新请求继续入队，已有待处理请求时不重复抢焦点。
- 更多中的演示只在独立的本地练习状态运行，没有真实请求、命令、连接器或审批回执。演示完成后请复制测试提示词，在实际聊天验证。
- 快捷键：F1 打开接入引导，F2 切换视图，F3 打开演示；引导窗口内 Ctrl+C 复制测试提示词、F5 刷新、Page Up/Down 滚动、Esc 关闭。
- 本版协议为 9；窗口与连接器需使用同一 0.6.0 完整构建，不能混用旧版。5 秒行为与长期验证安排保持不变。

0.5.1 修复首次请求等待直接得到终态时的连接器取回确认；取回仍不代表 Agent 已执行后续动作。
