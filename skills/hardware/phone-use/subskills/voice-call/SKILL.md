---
name: voice-call
description: 实验性通话语音桥：用户明确要求时在微信语音/视频通话中开扬声器，循环录制对面声音→PC STT→Niji 生成回复→PC TTS 外放；需要用户开启 voice_call 工具授权，对方知情且不得静默录音。
apps: [wechat, com.tencent.mm]
aliases: [打电话, 语音通话, 微信电话, 电话里说话, 通话语音桥, call]
triggers: [打电话, 语音通话, 电话对话, 微信电话, 接电话, 打电话给]
intent: [call, voice, read, send]
risk: high
knowledge_in: references/pocketmcp.md + ../wechat-chat/SKILL.md
knowledge_out: .agent/data/skills/hardware/phone-use/agents/<workspace_id>/<agent_id>/knowledge/task/voice-call.json（candidate）
---

# voice-call — 微信电话语音桥（实验性）

**适用**：用户明确要求 Niji 给某人打微信语音/视频电话并对话，或明确要求接听/进入通话语音桥。
**前置**：
- 手机 App 工具授权里已开启 **Voice Call · 通话语音桥**（`voice_call` 工具组）；
- 麦克风权限已授予，微信可正常语音通话；
- 用户明确同意录音，且需让通话对方知情；禁止静默录音、禁止假装真人。

## 关键限制（必须如实告知用户）
- 普通 App 无法读取微信通话下行音频，也**不能把 TTS 注入通话上行**；本 skill 使用**扬声器声学回环**：
  手机开扬声器 → 麦克风录到对面外放 → PC `/v1/stt` 转写 → Niji 回复经 PC `/v1/tts` 外放 → 微信麦克风再拾取。
- 微信回声消除/环境噪声/网络可能让录音为空或对面听不清；失败就如实报告，不假装通话成功。
- 通话完成后不要重复 `call_audio speak`；最终回复保持简短，避免二次 TTS 干扰通话。

## 步骤

1. **打开通话**：按 `wechat-chat` 搜索/进入联系人会话；用户明确要求时点语音通话 `Voice Call`（或个人页通话按钮），等待界面进入通话中。
   - 若是**来电邀请**，先让用户确认再接听；不替用户自动接听陌生/敏感来电。
2. **打开扬声器**：
   `mcp__pocketmcp__call_audio {"action":"speaker_on"}`
   再 `{"action":"status"}` 确认 `speakerphone_on=true`（麦克风权限 true）。
3. **半双工对话循环**（最多 6 轮或 90 秒，按用户要求可调）：
   1. `mcp__pocketmcp__call_audio {"action":"listen","duration_seconds":6}`；
      - 返回 `text` 为空/纯噪声：可再听 1 次，仍空则告知用户「听不清/微信可能抑制了外放」并停止；
      - 听到对方说完/需要回答：用当前角色口吻生成简短自然回复（1~2 句，适合朗读，不提系统/AI/工具）。
   2. `mcp__pocketmcp__call_audio {"action":"speak","text":"<回复>"}`，等待播放完成（工具会阻塞到播完）。
   3. 继续下一轮 listen，直到对方说再见/用户要求结束/对方挂断（`screen_state` 显示通话界面消失）。
4. **结束**：
   - `call_audio {"action":"speaker_off"}`；
   - 用屏幕树找到挂断按钮结束通话（不确认支付/不点其它按钮）；
   - `global_action {"action":"home"}`；
   - 简短汇报：打给谁、对话轮数、是否成功、遇到的问题。
5. **经验沉淀**：按 phone-use 契约，用 `phone_skill knowledge_add`（subskill=voice-call）记录真机实测到的
   AEC/并发/延迟/可用性坑；不写私聊正文。

## 失败处理 / 边界
- `call_audio` 工具不可见 → 提醒用户到 **↑ 工具授权 → Voice Call · 通话语音桥** 打开；
- `listen` 报错权限 → 用户需在系统设置给 Niji Phone 麦克风权限；
- `speak` 失败/无声音 → 可能是 PC bridge/TTS 不可达或微信音频占用，直接汇报，不反复轰炸；
- 不录音到非用户指定场景；不把录音文件留作私密存档；不替用户接听陌生来电、不点支付/转账/验证码。
