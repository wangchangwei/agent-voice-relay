# Agent Voice Relay

一个 macOS 语音接线员。你说任务，程序把原话转给选定的 Agent；Agent 负责判断和执行。本地小模型只把长回复压成适合听的内容，不代替 Agent 做任务。

## 当前原型

- 一次开始通话，之后自动轮流收音和朗读。朗读时暂停收音，第一版不做插话。
- 默认把没点名的任务交给 Codex。可以在窗口里更改默认 Agent；点名 Claude 或 Hermes 只覆盖当前这一轮。
- 每个 Agent 的追问沿用本原型保存的会话。也可明确说「新任务」开启新会话。不默认接管桌面上已经打开的对话。
- Agent 返回结果后，通话内等空闲再播。挂断期间不播，重新接通后补播；成功朗读后才标为已播。完整答复保留供查看。当前不承诺跨设备重启继续运行中的任务。
- 语音识别和朗读使用 macOS 本机能力。默认 Codex、本机 Qwen 摘要模型、Agent 自身的已配置服务是不同层；使用外部 Agent 时，转发的文字仍会交给它的供应商。

## 架构

```text
麦克风 → 本机普通话识别 → 显式 Agent / 默认 Codex → Agent 会话
                                                 ↓
扬声器 ← macOS 朗读 ← 可选本地摘要 ← 已返回结果与播报队列
```

Swift 应用负责收音、路由、播报和会话选择；Python 调用已安装的 Agent CLI，并区分最终答复、进程错误和超时。Codex 在独立试验目录里以只读方式运行；Claude 和 Hermes 当前按无工具模式接入。原型不自动授权命令、不修改现有工程，也不推送或部署。

## 从源码试用

需要 Apple Silicon Mac、macOS 26+、Xcode Command Line Tools、Homebrew Python 3，以及已登录的 Codex CLI（已验证路径为 `/opt/homebrew/bin/codex`）。麦克风和语音识别权限由使用者在 macOS 中授予。若本机不支持离线普通话识别，程序停止而不是自动改用云端。

```sh
./build.sh
open 'Agent 语音转接.app'
```

点「开始通话」，直接说「用两句话解释什么是单元测试」。听见已转给 Codex 后不要再追问，验证结果能主动播出。等它念完，再说「用登录失败举个例子」，验证续接。需要验证补播时，在任务发出后点「结束通话」但不退出 App，等任务完成再开始通话。

较短回复不需要摘要模型。较长回复可选用系统 Apple Intelligence；也可把 [Qwen2.5 1.5B 官方 Q4_K_M GGUF](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF) 放到 `models/qwen2.5-1.5b-instruct-q4_k_m.gguf`，并准备 `/opt/homebrew/bin/llama-server`。仓库不包含权重，没有配置本地模型时只播报回复的开头，原文仍可查看。

## 验证过什么

| 项目 | 状态 |
| --- | --- |
| 本机语音原型 | 已有实际使用反馈；独立 Agent 转接版的长时间麦克风与自动播报仍需更多实测 |
| Codex | 实测派发、只读读取合成测试文件、续接同一会话 |
| 默认路由与播报规则 | 自测覆盖不点名走 Codex、点名覆盖、读完后去重、挂断不播 |
| Claude | 已接入适配代码；首次联测遇到用量或频率限制，未确认连通 |
| Hermes | 已接入适配代码；当前安装的隔离模型配置未跑通 |

`./build.sh` 会运行事件解析测试及 Swift 路由、播报规则自测。

## 同类项目与参考方向

| 项目 | 类型 | 与本项目的关系 |
| --- | --- | --- |
| [TapQ](https://github.com/spaceamoeba-t/tapq) | 多 Agent 双向语音控制 | 最接近。Codex 使用 App Server，Claude 使用流式 CLI；支持会话切换、进度和简报。现版语音用 OpenAI Realtime，需要 API Key。 |
| [Heard](https://github.com/heardlabs/heard) | Agent 结果与进度语音通知 | 用完成、失败、等待批准等事件决定何时播报。开源引擎主要负责播报；其 Mac 应用是另一项产品。 |
| [parlar](https://github.com/agent-sh/parlar) | 现有会话的本地双向语音插件 | 可参考本地语音与绑定正在运行的会话。仓库仍把 Apple Silicon 的真实麦克风与扬声器交互列为待实机验证。 |

对比来自项目文档和源码入口，未安装或实跑这些项目。接下来值得优先验证的是：**让 Codex 对接更稳定的会话事件，同时保留本地语音和「挂断不出声」的规则**，而不是再做一个通用聊天模型。
