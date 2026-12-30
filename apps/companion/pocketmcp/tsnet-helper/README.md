# tsnet-helper — optional Tailscale tsnet bridge

`libtsnet.so` is an optional Go helper (userspace Tailscale/tsnet node) that exposes
local bridges for Niji Phone without Android VpnService:

- local bridge proxy: `127.0.0.1:<bridge-local>` → PC bridge `<pc-addr>`
- local update proxy: `127.0.0.1:<update-local>` → PC update server `<update-remote>`
- tailnet listener: `<tailscale-ip>:<mcp-tailnet-port>` → `127.0.0.1:<mcp-local>`

## Not distributed

The compiled binary (~22 MB, `app/src/main/jniLibs/<abi>/libtsnet.so`) is **not committed**
to this repository. Build it yourself when you need private-network access:

```bash
cd apps/companion/pocketmcp/tsnet-helper
./build.sh arm64     # → ../app/src/main/jniLibs/arm64-v8a/libtsnet.so
# or for an emulator:
./build.sh x86_64
```

Requirements: Go ≥ 1.27.4 (see `go.mod`). The build downloads Go modules from
`GOPROXY` (override with your own proxy if needed).

## License

Uses `tailscale.com/tsnet` (BSD-3-Clause); see `THIRD_PARTY_NOTICES.md`.
`TsnetService.kt` reports a clear error if `libtsnet.so` is absent, so the app
still works for direct LAN/ADB connections without this helper.
