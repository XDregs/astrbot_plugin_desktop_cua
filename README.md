# astrbot_plugin_desktop_cua

一个 AstrBot 插件，向对话中的 LLM 暴露本机桌面的截图与鼠标键盘操作能力（Computer Use）。

- 依赖少：只需要 `pynput`，截图用 Pillow（AstrBot 自带）
- 权限默认收紧：默认关闭，且只对 AstrBot 管理员开放
- 可审计：所有动作写入 JSONL 日志

## 工具

| 工具 | 参数 | 说明 |
|---|---|---|
| `desktop_screenshot` | 无 | 全屏截图（含多显示器），图片随工具结果返回 |
| `desktop_announce` | `intent` | 声明操作意图；`confirm` 模式下，点击/打字/按键前需要先调用（120 秒内有效） |
| `desktop_click` | `x`, `y`, `button`?, `double`? | 在坐标处点击，支持左/右/中键与双击 |
| `desktop_type` | `text` | 向当前聚焦输入框键入文本，支持中文 |
| `desktop_key` | `key`, `modifiers`? | 按下按键或组合键，如 `key="s"` + `modifiers=["ctrl"]` 表示 Ctrl+S |
| `desktop_scroll` | `x`, `y`, `steps`? | 在坐标处滚动滚轮，正数向上、负数向下 |

坐标约定：截图为边长不超过 `screenshot_long_edge` 的缩放图，工具返回中会注明原始与缩放后的分辨率。
`desktop_click` / `desktop_scroll` 接收缩放图坐标，插件内部换算为真实屏幕坐标。

## 安装

1. 将本目录放到 AstrBot 的 `data/plugins/` 下
2. 依赖 `pynput` 已列在 `requirements.txt` 中，AstrBot 加载插件时会自动读取并安装，一般无需手动处理
3. 在 AstrBot 面板中重载插件

依赖装不上时（如环境无网络），手动安装：`pip install pynput`

## 配置

配置文件位于 AstrBot 的 `data/config/astrbot_plugin_desktop_cua_config.json`，修改后需重载插件。

| 项 | 默认值 | 说明 |
|---|---|---|
| `enabled` | `false` | 总开关。关闭时不注册任何工具 |
| `allowed_senders` | `[]` | 额外允许使用本插件的发送者 ID 列表（字符串）。AstrBot 管理员（`admins_id`）始终可用，无需填写 |
| `consent_mode` | `confirm` | `confirm`：点击/打字/按键前必须先在 120 秒内调用 `desktop_announce`；`allow`：直接执行 |
| `screenshot_long_edge` | `2048` | 截图长边像素上限 |

## 权限模型

满足以下任一条件即可调用：

- 发送者是 AstrBot 配置中的管理员（`admins_id`）
- 发送者在插件配置的 `allowed_senders` 中

其余请求会被拒绝并记入审计日志。已在群聊等多人场景使用时，建议只通过 `allowed_senders` 精确放行。

## 安全设计

- `enabled` 默认 `false`，安装后不会自动生效
- `allowed_senders` 为空时只有管理员可用
- `confirm` 模式的「先说再做」在工具侧强制执行，不依赖提示词
- 所有调用（包括被拒绝的）写入审计日志：`data/plugin_data/astrbot_plugin_desktop_cua/desktop_cua_audit.jsonl`
- 插件只做截图与键鼠模拟，不涉及提权、进程注入等行为

## 已知限制

- 以 Windows 为主要测试平台；`pynput` 理论上支持 macOS / Linux，但未验证
- Windows 安全桌面（UAC 弹窗、锁屏界面）下无法截图或输入
- 截图以图片形式随工具结果返回，需要 AstrBot 支持 `CallToolResult` 中的 `ImageContent`

## 致谢与声明

本插件的设计参考了 DeepSeek Harness（DSH）的 Computer Use 实现。相关内容版权归原作者所有；如有侵权，请联系删除。

## License

MIT
