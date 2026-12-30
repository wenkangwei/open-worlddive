#!/usr/bin/env python3
"""Bridge the phone bubble chat to a local agent.

Long-polls PocketMCP's bubble_chat(wait), answers each user message with an
external command, and posts the answer back with bubble_chat(reply).  The
phone has no agent of its own, so this process must stay running.

The bridge is agent-framework agnostic.  It gives every agent the same MCP
endpoint, workspace, canonical mcp.json, environment variables and prompt,
then runs a command template.  `claude` is only a built-in preset; Codex,
Gemini CLI, OpenHands, a custom script or any other headless agent can be
plugged in with --agent-command.

  --agent-command 'myagent --mcp-config {mcp_config} --prompt {prompt}'
  --agent-command 'codex exec --json {prompt}'
  --agent-output auto|text|json|stream-json

If the template contains {prompt} or {text}, the prompt is passed as an
argument; otherwise the full prompt is written to the agent's stdin.

Usage:
  POCKETMCP_KEY=<api-key> scripts/bubble_agent_bridge.py
  POCKETMCP_KEY=<api-key> scripts/bubble_agent_bridge.py --handler echo   # smoke test
  POCKETMCP_KEY=<api-key> scripts/bubble_agent_bridge.py \
    --agent-command 'codex exec --json {prompt}' --agent-output stream-json
"""

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
import urllib.request

DEFAULT_SKILLS_DIR = os.path.expanduser("~/workspace/ai_project/.claude/skills")
DEFAULT_AGENT_CWD = os.path.expanduser("~/.cache/pocketmcp-bubble-agent")
DEFAULT_VISION_PYTHON = os.path.expanduser("~/.cache/pocketmcp-vision/.venv/bin/python")
VISION_SERVER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vision_mcp.py")

# Errors that mean "this model name does not resolve on the configured
# provider" — the only case where retrying with another model is safe.
MODEL_ERROR_RE = re.compile(
    r"模型不存在|1211"
    r"|model\s+names?\s+are|supported\s+(?:api\s+)?model\s+names?"
    r"|(?:invalid|unknown|unsupported)\s+model|no\s+such\s+model"
    r"|model\b[^\n]{0,80}(?:does\s+not\s+exist|not\s+found|not\s+exist|is\s+invalid|is\s+unavailable)",
    re.IGNORECASE,
)
TOOL_USE_RE = re.compile(r'"type"\s*:\s*"tool_use"')


def is_model_error(text):
    return bool(text) and bool(MODEL_ERROR_RE.search(text))


def read_learned_model(agent_cwd):
    """Model name observed in the last successful run (for the vision router)."""
    try:
        with open(os.path.join(agent_cwd, "agent_model.txt")) as fh:
            return fh.read().strip() or None
    except OSError:
        return None


def write_learned_model(agent_cwd, model):
    path = os.path.join(agent_cwd, "agent_model.txt")
    try:
        with open(path, "w") as fh:
            fh.write(model)
        os.chmod(path, 0o600)
    except OSError:
        pass


def resolve_vision_server(skills_dir):
    """Prefer the vision MCP that ships with the phone-control skill.

    Order: POCKETMCP_VISION_SERVER → <skills_dir>/scripts/vision_mcp.py →
    <skills_dir>/phone-control/scripts/vision_mcp.py → this script's own copy.
    The skill copy is what users edit/extend; the bundled copy only keeps the
    bridge working when no skill is installed.
    """
    candidates = []
    override = os.environ.get("POCKETMCP_VISION_SERVER")
    if override:
        candidates.append(override)
    candidates.append(os.path.join(skills_dir, "scripts", "vision_mcp.py"))
    candidates.append(os.path.join(skills_dir, "phone-control", "scripts", "vision_mcp.py"))
    candidates.append(VISION_SERVER)
    for path in candidates:
        if os.path.exists(path):
            return path
    return VISION_SERVER

AGENT_PROMPT = """你在替用户操作他本人的安卓手机（HONOR REP-AN00，MagicOS 9），消息来自手机屏幕上的悬浮气泡。

工作方式：
- 对手机的所有操作只能通过 pocketmcp MCP 工具完成（screen_state/tap/scroll_screen/search_screen/launch_app/global_action/shell 等），可以用 phone-control skill 里的知识来判断怎么操作。
- 严禁使用 adb 或任何本机命令行直接操作手机；没有 adb 权限，也不要想办法绕过。
- MCP 调用失败时，直接把失败原因和需要用户做什么告诉用户，不要改用 adb 重试。安装/更新 PocketMCP 应用本身由人来做，不是你的任务。
- 界面感知优先用 screen_state（无障碍文本 + bounds），坐标一律以它返回的 bounds 为准，不要目测。
- 当 screen_state 为空/节点太少、目标文字不在无障碍树里（微信、Flutter、WebView、游戏、Canvas），或 tap(text=...) 点不中时，改用 vision 的 parse_screen（mcp__vision__parse_screen）。它按 router 依次走：调用方 agent 自身多模态视觉（最高优先级）→ 配置的外部 OCR URL → 本机 OCR（最后兜底）。
- 如果 parse_screen 返回的是 image content block（说明你被识别为多模态模型），直接看这张截图识别元素；点击时用 pocketmcp tap(x,y)，再 screen_state 复核。如果你收到 [Unsupported Image]，说明当前模型不是多模态，改用 provider="local" 或让用户配置外部 OCR，不要反复要图。
- 普通 parse_screen 结果带像素 bbox 和 center：用 pocketmcp tap(x=center[0], y=center[1]) 点击，点完用 screen_state 复核。
- 不要用 pocketmcp 的 take_screenshot 去「看」界面（它返回 base64 文本，模型看不到图）；需要视觉信息就用 parse_screen。vision 的 view_image 只在明确知道自己能看图时用。
- 需要知道当前 OCR 路由/外部接口是否配置好时，调 mcp__vision__vision_router_info，不要猜。
- 用户要把当前界面存成 UI tree 文件时，调 mcp__vision__dump_uitree（fmt=json 或 xml；默认写到 ~/.cache/pocketmcp-vision/），它会合并无障碍树和 OCR 文本，返回文件路径和 stats。
- 用户给你本地图片路径时，调 mcp__vision__image_to_uitree。如果它的返回是 image content block，说明轮到你自己看图：识别所有文字块后，调用 mcp__vision__save_uitree(elements=[...], image_path=..., fmt=...) 落盘；不要尝试解码 base64。
- 本地 OCR 模式截图不出本机；一旦使用配置的外部 OCR provider，截图会发送到那个服务，敏感页面先问用户。
- 遇到 MagicOS「『PocketMCP』想要打开『某 App』」确认框时，用 tap 按文本点「允许」（无障碍节点点击，别用坐标，气泡会挡住坐标点击）。
- 用户问 PocketMCP 怎么安装、要开哪些权限、气泡/进度怎么用、连不上怎么办时，先读 phone-control 的 reference/pocketmcp.md，按里面的步骤引导；安装/更新 App 由用户自己做，你不要尝试 adb。
- 不需要复述工具返回、命令、日志、工具名或你的思考过程。

回复规则（很重要）：
- 只在两种情况下输出文字：完成了一个对用户有意义的阶段，或需要用户确认/补充信息。
- 每条回复不超过 3 行，只写结论或问题，像人发微信一样。
- 任务完成时用一句话说结果；任务执行中不要每步都汇报。

经验沉淀（按用户约定）：
- 每次用 phone-control skill 完成操作后，把可复用的新经验写回它的知识库：普通新经验追加到 knowledge/task/<任务>.json（照该文件现有条目的 schema，confidence=candidate、status=unverified）；属于全新任务时，同时新建 skills/<任务>/SKILL.md 和 knowledge/task/<任务>.json。
- SKILL.md 只写稳定的操作步骤；知识库存历史经验事实（问题/方案/条件/来源），两边不要互相复制。
- 用 Write/Edit 直接改 JSON 和 Markdown，不要运行 kb.py（本会话没有 Bash 权限）。写入前先读 knowledge/README.md 和同类条目，保持 id 与字段格式一致；已有条目不要覆盖，追加新条目。
- 判断不了该不该入库时，先完成用户任务并简要问一句，不要为了记经验耽误任务。

安全红线（必须遵守）：
- 绝不下单商品，最多加入购物车；绝不点击去结算/提交订单/支付。
- 支付、删除数据、给他人发消息、修改系统设置这类不可逆操作，先问用户。
- 不要 force-stop com.pocketmcp（会解绑无障碍）；不要关闭保活麦克风。
"""


def rpc(url, key, method, params, timeout=90):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    req = urllib.request.Request(
        url,
        data=body.encode(),
        headers={"Content-Type": "application/json", "X-API-Key": key},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def call(url, key, name, args):
    res = rpc(url, key, "tools/call", {"name": name, "arguments": args})
    text = res["result"]["content"][0]["text"]
    try:
        return json.loads(text)
    except ValueError:
        return text


def report_status(url, key, state):
    try:
        call(url, key, "bubble_chat", {"action": "status", "state": state})
    except Exception as exc:
        print(f"bridge: status {state} failed: {exc}", flush=True)


def skill_write_roots(skills_dir, agent_cwd):
    """Physical phone-control directory — the only place the agent may write.

    Claude Code refuses edits to any literal `.claude/...` path (even through a
    symlink), so the real directory must live outside `.claude` and the `.claude`
    entry is just a compatibility symlink.
    """
    real = os.path.realpath(os.path.join(skills_dir, "phone-control"))
    return [real] if os.path.isdir(real) else []


def permission_rule(path):
    # "//" makes the rule an absolute filesystem path in Claude Code.
    return "//" + os.path.abspath(path).lstrip("/")


def build_system_prompt(skills_dir):
    prompt = AGENT_PROMPT
    roots = skill_write_roots(skills_dir, "")
    if roots:
        prompt += (
            f"\nphone-control 的真实目录是 {roots[0]}（.claude/skills 下只是软链）。"
            "读写知识库、SKILL.md 和子 skill 一律使用这个真实路径；"
            "写到任何 .claude 目录下的路径都会被安全策略拦截。\n"
        )
    return prompt


def prepare_agent_workspace(skills_dir, agent_cwd, url, key, model=None):
    skills_root = os.path.join(agent_cwd, ".claude", "skills")
    os.makedirs(skills_root, exist_ok=True)
    if os.path.isdir(skills_dir):
        for name in os.listdir(skills_dir):
            src = os.path.join(skills_dir, name)
            if not os.path.exists(os.path.join(src, "SKILL.md")):
                continue
            link = os.path.join(skills_root, name)
            target = os.path.realpath(src)
            if os.path.islink(link):
                # Point at the physical path: Claude Code rejects writes to any
                # literal `.claude/...` path, even through a symlink.
                if os.readlink(link) == target:
                    continue
                os.unlink(link)
            elif os.path.exists(link):
                continue
            os.symlink(target, link)

    servers = {
        "pocketmcp": {"type": "http", "url": url, "headers": {"X-API-Key": key}},
    }
    vision_python = os.environ.get("POCKETMCP_VISION_PYTHON", DEFAULT_VISION_PYTHON)
    vision_server = resolve_vision_server(skills_dir)
    if os.path.exists(vision_python) and os.path.exists(vision_server):
        # Screenshot still comes from PocketMCP; this server adds recognition
        # via the router (agent vision → external OCR URLs → local macOS OCR).
        vision_env = {"POCKETMCP_URL": url, "POCKETMCP_KEY": key}
        agent_model = model or os.environ.get("POCKETMCP_AGENT_MODEL", "")
        if agent_model:
            vision_env["POCKETMCP_AGENT_MODEL"] = agent_model
        for name in ("POCKETMCP_AGENT_VISION", "POCKETMCP_VISION_CONFIG",
                     "POCKETMCP_VISION_PRIORITY"):
            if os.environ.get(name):
                vision_env[name] = os.environ[name]
        servers["vision"] = {
            "type": "stdio",
            "command": vision_python,
            "args": [vision_server],
            "env": vision_env,
        }

    config_body = json.dumps({"mcpServers": servers}, indent=2)
    mcp_config = os.path.join(agent_cwd, "mcp.json")
    for name in ("mcp.json", ".mcp.json"):
        path = os.path.join(agent_cwd, name)
        with open(path, "w") as fh:
            fh.write(config_body)
        os.chmod(path, 0o600)

    prompt_path = os.path.join(agent_cwd, "AGENT_PROMPT.md")
    with open(prompt_path, "w") as fh:
        fh.write(build_system_prompt(skills_dir))
    os.chmod(prompt_path, 0o600)

    roots = skill_write_roots(skills_dir, agent_cwd)
    agents_md = [
        "# Phone-control agent workspace",
        "",
        f"- MCP endpoint: {url}",
        f"- MCP config: {mcp_config} (canonical mcpServers JSON; API key inside)",
        f"- Agent prompt: {prompt_path}",
        "- MCP env vars: POCKETMCP_URL, POCKETMCP_KEY, POCKETMCP_MCP_CONFIG",
    ]
    if roots:
        agents_md += [
            f"- phone-control skill: {roots[0]}/SKILL.md",
            f"- skill write root: {roots[0]}",
        ]
    agents_md += [
        "",
        "All phone actions go through the pocketmcp MCP tools. Never use adb;",
        "never place an order or pay; at most add to cart.",
        "",
    ]
    with open(os.path.join(agent_cwd, "AGENTS.md"), "w") as fh:
        fh.write("\n".join(agents_md))
    return mcp_config


def _content_text(content):
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                if block.get("type") not in (None, "text", "output_text"):
                    continue
                value = block.get("text", block.get("content"))
                if isinstance(value, str):
                    parts.append(value)
        return "\n".join(part for part in parts if part).strip()
    if isinstance(content, dict):
        return _content_text(content.get("text") or content.get("content"))
    return ""


def _extract_agent_text(payload):
    """Best-effort text extraction across common headless-agent JSON shapes."""
    if isinstance(payload, str):
        return payload.strip()
    if not isinstance(payload, dict):
        return ""
    for key in ("result", "text", "output", "response", "answer", "message"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    message = payload.get("message")
    if isinstance(message, dict):
        text = _content_text(message.get("content"))
        if text:
            return text
    text = _content_text(payload.get("content"))
    if text:
        return text
    choices = payload.get("choices")
    if isinstance(choices, list) and choices:
        choice = choices[0]
        if isinstance(choice, dict):
            message = choice.get("message") or {}
            text = _content_text(message.get("content"))
            if text:
                return text
            text = _content_text(choice.get("text"))
            if text:
                return text
    data = payload.get("data")
    if isinstance(data, dict):
        return _extract_agent_text(data)
    return ""


def _stream_event_text(event):
    """Text a stream-json event may contribute to the user-visible reply.

    Only assistant messages and the final result are replies.  Tool results and
    isMeta injections (notably the Skill tool's SKILL.md body) are context for
    the model, not answers for the user — replaying them into the bubble made a
    skill launch look like a completed task.
    """
    if not isinstance(event, dict):
        return ""
    kind = event.get("type")
    if kind == "assistant":
        message = event.get("message")
        if isinstance(message, dict):
            return _content_text(message.get("content"))
        return ""
    if kind == "result":
        value = event.get("result")
        return value.strip() if isinstance(value, str) else ""
    return ""


def _parse_json_output(raw):
    raw = (raw or "").strip()
    if not raw:
        return ""
    try:
        text = _extract_agent_text(json.loads(raw))
        if text:
            return text
    except ValueError:
        pass
    for line in reversed(raw.splitlines()):
        try:
            text = _extract_agent_text(json.loads(line))
        except ValueError:
            continue
        if text:
            return text
    return raw


def _render_template(template, values):
    pattern = re.compile(r"\{(" + "|".join(map(re.escape, values)) + r")\}")
    return pattern.sub(
        lambda match: shlex.quote(str(values[match.group(1)])), template
    )


def claude_command_template(skills_dir, agent_cwd, model):
    """Built-in Claude Code preset; the only Claude-specific code path."""
    write_roots = skill_write_roots(skills_dir, agent_cwd)
    # MCP-only: no Bash at all, so the agent cannot fall back to adb. The only
    # writes allowed are edits to the phone-control skill and its knowledge base.
    allowed = [
        "Skill", "Read", "Grep", "Glob",
        "mcp__pocketmcp__*",
        "mcp__vision__*",
    ]
    for root in write_roots:
        rule = permission_rule(root)
        allowed += [f"Edit({rule}/**)", f"Write({rule}/**)"]
    parts = [
        "claude", "-p",
        "--strict-mcp-config", "--mcp-config", "{mcp_config}",
        "--allowedTools", *allowed,
        "--output-format", "stream-json", "--verbose",
    ]
    for root in write_roots:
        parts += ["--add-dir", root]
    if model:
        parts += ["--model", model]
    return " ".join(
        part if part == "{mcp_config}" else shlex.quote(part) for part in parts
    )


def agent_env(url, key, mcp_config, skills_dir, agent_cwd, model, prompt_path):
    env = os.environ.copy()
    env.update({
        "POCKETMCP_URL": url,
        "POCKETMCP_KEY": key,
        "POCKETMCP_MCP_CONFIG": mcp_config,
        "POCKETMCP_SKILLS_DIR": skills_dir,
        "POCKETMCP_AGENT_CWD": agent_cwd,
        "POCKETMCP_AGENT_PROMPT_FILE": prompt_path,
    })
    if model:
        env["POCKETMCP_AGENT_MODEL"] = model
    return env


def command_handler(template_factory, url, key, skills_dir, agent_cwd, model,
                    timeout_s, output_mode="auto", use_shell=False,
                    stdin_mode="auto", fallback_models=()):
    """Run any agent CLI, following the main agent's model configuration.

    template_factory(model) renders the command for one model candidate; a
    None model means "do not pass --model" so the CLI uses its own current
    configuration (settings.json, /model default, provider env).  When a
    candidate fails with a model-resolution error before any tool call, the
    handler retries with the next candidate: explicit model -> main config ->
    fallback_models.  Retrying only before the first tool call guarantees a
    task is never executed twice.

    Placeholders are shell-quoted: {prompt} (system + user), {text} (user only),
    {system_prompt}, {system_prompt_file}, {mcp_config}, {mcp_url},
    {skills_dir}, {agent_cwd}, {model}.  If no {prompt}/{text} placeholder is
    present, the full prompt is written to stdin.  Output can be plain text,
    one JSON document, or JSON lines (stream-json).
    """
    vision_model = model or read_learned_model(agent_cwd)
    mcp_config = prepare_agent_workspace(skills_dir, agent_cwd, url, key, vision_model)
    system_prompt = build_system_prompt(skills_dir)
    prompt_path = os.path.join(agent_cwd, "AGENT_PROMPT.md")

    mode = (output_mode or "auto").lower()

    def handler(user_prompt, emit):
        nonlocal vision_model, mcp_config, mode
        # The main agent's model can change between messages. Re-read what the
        # last run actually used so the vision router sees the current model.
        learned = None if model else read_learned_model(agent_cwd)
        if learned and learned != vision_model:
            vision_model = learned
            mcp_config = prepare_agent_workspace(
                skills_dir, agent_cwd, url, key, vision_model)
        env = agent_env(url, key, mcp_config, skills_dir, agent_cwd,
                        vision_model, prompt_path)
        full_prompt = system_prompt.rstrip() + "\n\n" + user_prompt

        attempts: list[tuple[str, str]] = []
        for label, candidate in (
            [(model, model)] if model else []
        ) + [("main config", None)] + [(fb, fb) for fb in fallback_models]:
            template = template_factory(candidate)
            if all(template != existing for _, existing in attempts):
                attempts.append((label, template))

        emitted: set[str] = set()

        for index, (label, template) in enumerate(attempts):
            values = {
                "system_prompt": system_prompt,
                "system_prompt_file": prompt_path,
                "mcp_config": mcp_config,
                "mcp_url": url,
                "skills_dir": skills_dir,
                "agent_cwd": agent_cwd,
                "model": "" if label == "main config" else label,
                "prompt": full_prompt,
                "text": user_prompt,
            }
            rendered = _render_template(template, values)
            attempt_mode = mode
            if attempt_mode == "auto":
                attempt_mode = "stream-json" if "stream-json" in rendered else "text"
            cmd = ([os.environ.get("SHELL", "/bin/sh"), "-c", rendered]
                   if use_shell else shlex.split(rendered))
            if not cmd:
                emit("（agent 命令模板为空）")
                return

            proc = subprocess.Popen(
                cmd, cwd=agent_cwd, env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, bufsize=1,
            )
            timed_out = False

            def on_timeout():
                nonlocal timed_out
                timed_out = True
                proc.kill()

            killer = threading.Timer(timeout_s, on_timeout)
            killer.start()
            raw_lines: list[str] = []
            model_error_texts: list[str] = []
            tool_calls_seen = False
            observed_model = None
            handled_any = False

            def emit_once(text):
                nonlocal handled_any
                text = (text or "").strip()
                if not text or text in emitted:
                    return
                if is_model_error(text):
                    model_error_texts.append(text)
                    return
                emitted.add(text)
                handled_any = True
                emit(text)

            def handle_event(event):
                nonlocal observed_model
                if not isinstance(event, dict):
                    return
                message = event.get("message")
                if isinstance(message, dict) and isinstance(message.get("model"), str):
                    observed_model = message["model"]
                emit_once(_stream_event_text(event))

            try:
                if not ("{prompt}" in template or "{text}" in template) and stdin_mode != "never":
                    try:
                        proc.stdin.write(full_prompt + "\n")
                        proc.stdin.flush()
                    except (BrokenPipeError, OSError):
                        pass
                try:
                    proc.stdin.close()
                except (BrokenPipeError, OSError):
                    pass

                if attempt_mode == "stream-json":
                    for line in proc.stdout:
                        raw_lines.append(line)
                        line = line.strip()
                        if not line:
                            continue
                        if TOOL_USE_RE.search(line):
                            tool_calls_seen = True
                        try:
                            event = json.loads(line)
                        except ValueError:
                            if is_model_error(line):
                                model_error_texts.append(line)
                            continue
                        handle_event(event)
                else:
                    raw = proc.stdout.read()
                    raw_lines.append(raw)
                    text = _parse_json_output(raw) if attempt_mode == "json" else raw
                    if is_model_error(text):
                        model_error_texts.append(text)
                    else:
                        emit_once(text)
            finally:
                killer.cancel()
                proc.wait()

            model_failed = bool(model_error_texts) or (
                not tool_calls_seen
                and is_model_error("".join(raw_lines))
            )
            if observed_model and not model_failed:
                write_learned_model(agent_cwd, observed_model)

            if model_failed and not tool_calls_seen and index + 1 < len(attempts):
                next_label = attempts[index + 1][0]
                emit(f"（模型 {label} 不可用，已自动切换为 {next_label} 重试）")
                continue

            if timed_out and proc.returncode:
                emit(f"（agent 超时 {timeout_s} 秒，任务未完成；可重试或拆小步骤）")
            elif model_failed and not tool_calls_seen:
                detail = (model_error_texts[0] if model_error_texts else "").strip()
                tried = " → ".join(lbl for lbl, _ in attempts)
                emit(f"（模型不可用：{detail or label}；已尝试：{tried}）")
            elif proc.returncode:
                emit(f"（agent 退出码 {proc.returncode}，任务可能未完成）")
            elif not handled_any:
                tail = "".join(raw_lines).strip()
                if tail:
                    emit_once(tail[-2000:])
                else:
                    emit("（agent 没有返回内容）")
            return

    return handler


def make_handler(spec, url, key, skills_dir, agent_cwd, model, timeout_s,
                 output_mode="auto", use_shell=False, stdin_mode="auto",
                 fallback_models=()):
    if spec == "echo":
        return lambda text, emit: emit("收到：" + text)
    if not spec or spec == "claude":
        factory = lambda candidate: claude_command_template(skills_dir, agent_cwd, candidate)
        if (output_mode or "auto") == "auto":
            output_mode = "stream-json"
    else:
        factory = lambda candidate: spec
        if (output_mode or "auto") == "auto":
            output_mode = "text"
    return command_handler(
        factory, url, key, skills_dir, agent_cwd, model, timeout_s,
        output_mode=output_mode, use_shell=use_shell, stdin_mode=stdin_mode,
        fallback_models=fallback_models,
    )


def conversation_prefix(url, key, before_id, limit=12):
    try:
        history = call(url, key, "bubble_chat", {"action": "history", "limit": limit})
    except Exception:
        return ""
    lines = []
    for msg in history.get("messages") or []:
        if msg.get("id", 0) >= before_id:
            continue
        role = "助手" if msg.get("role") == "agent" else "用户"
        lines.append(f"{role}：{msg.get('text', '')}")
    if not lines:
        return ""
    return "最近的对话上下文：\n" + "\n".join(lines) + "\n\n"


def env_bool(name):
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default=os.environ.get("POCKETMCP_URL", ""),
                        help="MCP endpoint, e.g. http://<phone-ip>:8080/mcp")
    parser.add_argument("--key", default=os.environ.get("POCKETMCP_KEY", ""))
    parser.add_argument(
        "--handler", "--agent-command", dest="agent_spec",
        default=os.environ.get("POCKETMCP_AGENT_COMMAND", "claude"),
        help="echo | claude | any agent command template. Placeholders: "
             "{prompt} {text} {system_prompt} {system_prompt_file} "
             "{mcp_config} {mcp_url} {skills_dir} {agent_cwd} {model}",
    )
    parser.add_argument(
        "--agent-output", choices=("auto", "text", "json", "stream-json"),
        default=os.environ.get("POCKETMCP_AGENT_OUTPUT", "auto"),
        help="how to read the agent's stdout (auto detects stream-json; else text)",
    )
    parser.add_argument(
        "--agent-shell", action="store_true",
        default=env_bool("POCKETMCP_AGENT_SHELL"),
        help="run the template with /bin/sh -c (enables $ENV, pipes, &&)",
    )
    parser.add_argument(
        "--no-agent-stdin", action="store_true",
        help="never write the prompt to stdin (template must include {prompt}/{text})",
    )
    parser.add_argument("--skills-dir", default=os.environ.get("POCKETMCP_SKILLS_DIR", DEFAULT_SKILLS_DIR))
    parser.add_argument("--agent-cwd", default=os.environ.get("POCKETMCP_AGENT_CWD", DEFAULT_AGENT_CWD))
    parser.add_argument(
        "--model", default=os.environ.get("POCKETMCP_AGENT_MODEL"),
        help="Pin a model name. Omit (or pass 'auto') to follow the main "
             "agent's own configuration, which tracks /model and settings changes.",
    )
    parser.add_argument(
        "--fallback-models",
        default=os.environ.get("POCKETMCP_FALLBACK_MODELS", ""),
        help="Comma-separated models tried (in order) when the pinned or main "
             "model fails with a model-not-found error before any tool call.",
    )
    parser.add_argument("--timeout", type=int, default=600, help="per-message agent timeout in seconds")
    parser.add_argument("--since-id", type=int, default=None)
    args = parser.parse_args()

    if args.model and args.model.strip().lower() in ("auto", "default"):
        args.model = None
    fallback_models = [m.strip() for m in (args.fallback_models or "").split(",") if m.strip()]

    if not args.url:
        sys.exit("missing --url (or POCKETMCP_URL), e.g. http://<phone-ip>:8080/mcp")
    if not args.key:
        sys.exit("missing --key (or POCKETMCP_KEY)")
    if (args.agent_spec not in ("echo", "claude")
            and "{prompt}" not in args.agent_spec
            and "{text}" not in args.agent_spec
            and args.no_agent_stdin):
        sys.exit("agent command has no {prompt}/{text} placeholder; "
                 "remove --no-agent-stdin or add a placeholder")

    handler = make_handler(args.agent_spec, args.url, args.key, args.skills_dir,
                           args.agent_cwd, args.model, args.timeout,
                           output_mode=args.agent_output,
                           use_shell=args.agent_shell,
                           stdin_mode="never" if args.no_agent_stdin else "auto",
                           fallback_models=fallback_models)
    last_id = args.since_id
    if last_id is None:
        history = call(args.url, args.key, "bubble_chat", {"action": "history", "limit": 1})
        last_id = history.get("last_id", 0)

    def emit(reply):
        call(args.url, args.key, "bubble_chat", {"action": "reply", "text": reply})
        print(f"bridge: replied {reply!r}", flush=True)

    def run_with_progress(prompt):
        """Keep the bubble's status line alive while the agent executes."""
        stop = threading.Event()

        def beat():
            while not stop.wait(8):
                report_status(args.url, args.key, "working")

        report_status(args.url, args.key, "working")
        beater = threading.Thread(target=beat, daemon=True)
        beater.start()
        try:
            handler(prompt, emit)
        finally:
            stop.set()
            report_status(args.url, args.key, "idle")

    # A previous bridge may have died mid-task, leaving the phone stuck on
    # "executing"; starting up clears that state.
    report_status(args.url, args.key, "idle")
    model_desc = args.model or "follow main agent config"
    fallback_desc = ", ".join(fallback_models) if fallback_models else "none"
    print(f"bridge: model {model_desc} (fallbacks: {fallback_desc})", flush=True)
    print(f"bridge: polling {args.url} from id {last_id}", flush=True)
    while True:
        try:
            result = call(args.url, args.key, "bubble_chat",
                          {"action": "wait", "since_id": last_id, "timeout_seconds": 25})
        except Exception as exc:
            print(f"bridge: wait failed: {exc}", flush=True)
            time.sleep(2)
            continue

        for msg in result.get("messages") or []:
            last_id = max(last_id, msg.get("id", 0))
            text = (msg.get("text") or "").strip()
            if not text:
                continue
            print(f"bridge: user#{msg.get('id')} {text!r}", flush=True)
            prompt = conversation_prefix(args.url, args.key, msg.get("id", 0)) + "最新消息：\n" + text
            if args.agent_spec == "echo":
                prompt = text
            try:
                run_with_progress(prompt)
            except Exception as exc:
                emit(f"（agent 出错：{exc}）")


if __name__ == "__main__":
    main()
