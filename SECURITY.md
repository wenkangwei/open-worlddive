# Security Policy

## Supported versions

This repository currently has no tagged releases; security fixes target the `main` branch. If you use a fork or snapshot, please rebase or cherry-pick fixes regularly.

## Reporting a vulnerability

**Please report vulnerabilities privately** through GitHub Security Advisories:

1. Open the repository's **Security** tab.
2. Click **Report a vulnerability** (GitHub Security Advisory).
3. Describe the affected component/path, commit or version, reproduction steps, impact, and any suggested fix.

Do **not** open a public issue for unpatched vulnerabilities or secrets, and do **not** include real production secrets, personal data, or third-party private data in reports. If you must show a token or key, redact it (for example, `sk-***`). Please allow the maintainers time to investigate and patch before public disclosure.

We do not publish personal contact details here; GitHub Security Advisory is the primary channel. Response is best-effort, without a guaranteed SLA.

## Reporting exposed secrets

If you notice a credential, token, auth key, private network address, device serial, or personal identifier committed to the repository or its history:

- Report it privately via GitHub Security Advisory (same process as above).
- Do not copy the value into the advisory body beyond a redacted hint and the file/commit location.
- Maintainers will rotate/revoke affected credentials where possible and remove or rewrite the data as appropriate.

## Scope

**In scope**

- `runtime/` (skill registry, SOP engine, gateway), `world/`, `web/`, `app.py`
- `scripts/` and `skills/` (including scripts, MCP tooling, and eval runners)
- `apps/companion/backend/` (bridge HTTP/SSE, session handling, tool authorization) and `apps/companion/pocketmcp/` (Android app, embedded tsnet helper)
- Access-control issues, path traversal, command injection, unsafe defaults in tool authorization, or unintended data leakage in logs/exports

**Out of scope**

- Vulnerabilities in third-party upstream projects or components (for example PocketMCP, Tailscale/tsnet, Live2D runtimes, Feishu SDKs): please report them to the respective upstream projects. If the issue is in this repository's integration, report it here.
- Physical-device-only issues requiring access to someone else's phone or local machine, or problems caused solely by an insecure local network setup you control.
- Platform-rule disputes or account bans: this project is compliance-oriented and does not promise to bypass any platform limits.

## Security model and safe testing

- The project is a **local-first single-user/small-circle workbench**, not a public SaaS. Before exposing any port or allowing cross-network access, configure authentication and network isolation yourself (a private network/Tailscale is recommended). The companion bridge supports optional token auth (`NIJI_BRIDGE_TOKEN`).
- Sensitive companion tool groups (voice call, Bash, file read/write, native skills, etc.) are disabled by default and must be explicitly granted in the app; the approval worker defaults to `ask` and never auto-pushes.
- Runtime data and credentials live under `.agent/` (gitignored); credentials belong in `.agent/secrets/` with mode 0600. Run logs may contain sensitive content — redact before sharing.
- For good-faith security research, test only against your own local instances and devices; do not access other users' data, run denial-of-service tests, or test against live personal accounts/phones without permission.

## 中文摘要

- **漏洞上报**：请通过 GitHub 仓库 **Security → Report a vulnerability（Security Advisory）** 私下上报；不要在公开 issue 中披露未修复漏洞或敏感数据。
- **密钥/隐私泄露**：发现凭据、token、auth key、私网地址、设备序列号或个人信息被提交入库（含历史）时，同样走私密渠道并附脱敏后的位置信息；维护者会轮换/清理。
- **范围**：本仓运行时代码、脚本、技能与伴侣 App（bridge/Android/tsnet）在范围内；第三方上游问题请报给上游项目。
- **安全模型**：本地优先、非公网 SaaS；对外暴露前请自行配置鉴权与网络隔离；高权限工具默认关闭；审批 worker 默认 `ask` 且不自动 push。
