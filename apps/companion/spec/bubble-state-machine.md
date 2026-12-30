# Niji 气泡状态机 v1

> 参考实现：`sim/bubble_state.py`；测试：`sim/test_bubble_state.py`。
> 资源：`knowledge/persona/assets/bubble/manifest.json`。

## 状态

| 状态 | 气泡资源 | 说明 |
|---|---|---|
| `idle` | default | 待机 |
| `sleepy` | sleepy | 无操作超时 |
| `wake` | happy | 被点/唤醒，短动画 |
| `listening` | wink | 正在听 |
| `thinking` | thinking | Agent 处理中 |
| `speaking` | happy | TTS 播放 |
| `surprised` | surprised | 通知/异常 |
| `pout` | pout | 被戳/不满 |
| `edge_hidden` | 无 | 贴边隐藏，只留把手 |
| `expanded` | 无（展开角色） | 点开后半身角色 |

## 事件

`tap`、`poke`、`drag_edge`、`drag_out`、`wake_word`、`start_listening`、`stop_listening`、
`agent_thinking`、`agent_speaking`、`agent_done`、`notification`、`expand`、`collapse`、`timeout`。

## 主路径

```
idle --tap--> wake --expand--> expanded
idle --timeout(60s)--> sleepy --tap--> wake
idle --notification--> surprised --3s--> idle
idle --poke--> pout --1.5s--> idle
idle --drag_edge--> edge_hidden --tap/drag_out--> wake
wake --start_listening--> listening --agent_thinking--> thinking
thinking --agent_speaking--> speaking --agent_done--> idle
```

## 约定

- 状态机只决定**气泡表现**；展开角色、聊天页、语音、Agent 工具是独立模块。
- 所有定时回退用 `tick(now)` 驱动，不依赖 Android Handler，方便测试。
- 危险动作（发送/支付/删除）不属气泡状态机，必须走确认门。
- 空闲超时、表情持续时间由 `BubbleConfig` 配置，用户可调。
