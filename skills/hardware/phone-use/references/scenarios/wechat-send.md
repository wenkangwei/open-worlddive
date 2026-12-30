# 微信发消息（HUAWEI MAR-LX3A · EMUI 10 · 微信英文UI 实测 2026-12-08）

树驱动 SOP，每步以 uiautomator dump 为判据，不靠截图目测。
参考了 PocketAgent phone-control 的铁律（信息源优先级 / 点击后闭环校验）与 wechat-ui-map（「+被Send替换」），在其基础上按本机修正。

## 前置

- adb 无线直连（本机 `192.168.1.20:5555`，手机重启后需回 Windows 重跑 usb2wifi.bat）
- IME 为 ADBKeyboard：`settings get secure default_input_method` = `com.android.adbkeyboard/.AdbIME`
- 屏幕已解锁、微信已登录

## SOP（五步，每步验证）

```
1. 进聊天窗：dump → 点聊天列表项（按 text 匹配联系人名）
2. 点输入框：input tap <EditText中心>     ← 树里 EditText 是空 text 的可点节点
3. 输文字：  am broadcast -a ADB_INPUT_B64 --es msg <base64>
4. 树级确认：dump 出现 'Send' Button 节点 = 文字已进框（此时 '+'/'Hide more' 消失）
5. 点 Send 节点中心 → 2s 后 dump 复核：
   ✅ 聊天区（y<1900）出现含消息文本的 TextView 且 EditText 清空
```

## 本机关键坐标（1080×2312，随版本漂移，以 dump 为准）

| 元素 | 坐标 | 树特征 |
|---|---|---|
| 输入框（键盘弹起后） | (486, 2056) | cls=EditText, text 空 |
| 输入框（键盘收起时） | (486, 2088) | 同上 |
| Send 键（有文字时） | (977, 2060) | **text='Send' 的 Button，仅文字进框后存在** |
| 「+」（无文字时） | (1015, 2060) | desc='Hide more function buttons' |

## 坑（实测踩过，代价：两次假成功）

1. **`ADB_INPUT_TEXT` 明文通道对长中文消息会静默失效**（短消息如「测试A」可进）。
   一律用 `ADB_INPUT_B64`：`python3 -c "import base64;print(base64.b64encode('消息'.encode()).decode())"`。
2. **发送成功的唯一可靠判据是树**：聊天区出现含消息文本的 TextView + EditText 清空。
   截图目测会把「输入框里的草稿」看成气泡（两次误报教训）。
3. **树里有没有 Send Button = 文字有没有进框**，不用看图。
4. **微信+键盘重页面时 uiautomator dump 偶发被 Killed（空树）**，重试 1-2 次即恢复。
5. 微信聊天栏点一次即聚焦（登录页也是）；若 ADB_CLEAR_TEXT 后再输入失败，重点按一次输入框重新激活。
6. 手机 PIN 锁 + 人脸，空闲 30s 自动锁屏（自动化前建议 `settings put system screen_off_timeout 600000`，用完恢复 30000）。
7. 铁律：执行期间一个屏幕一个驾驶员，用户勿触碰，否则状态对不上。
