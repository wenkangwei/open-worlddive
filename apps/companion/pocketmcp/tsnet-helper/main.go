// Niji Phone embedded tsnet helper.
//
// Runs a userspace Tailscale/Headscale node (no Android VpnService needed) and
// exposes two local bridges for the Niji Phone app:
//
//  1. local bridge proxy: 127.0.0.1:<bridge-local> -> PC bridge <pc-addr>
//     (phone app talks to http://127.0.0.1:<bridge-local> like a local server)
//  2. local update proxy: 127.0.0.1:<update-local> -> PC update server <update-remote>
//     (derived from pc-addr host + :8795 unless overridden; lets the app check
//     updates over tsnet even when no system Tailscale VPN App is connected)
//  3. tailnet listener  : <tailscale-ip>:<mcp-tailnet-port> -> 127.0.0.1:<mcp-local>
//     (PC PocketMCP clients dial the phone's tailnet IP to reach local PocketMCP)
//
// It writes state/auth URL JSON to --status-file so the Android UI can show
// login links and connection status. Built as a static Go binary packaged as
// jniLibs/<abi>/libtsnet.so and launched from a foreground Service.
package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"net"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"sync"
	"syscall"
	"time"

	"tailscale.com/tsnet"
)

type statusPayload struct {
	State          string   `json:"state"`
	BackendState   string   `json:"backend_state"`
	TailscaleIP    string   `json:"tailscale_ip"`
	TailscaleIPs   []string `json:"tailscale_ips"`
	AuthURL        string   `json:"auth_url"`
	PCAddr         string   `json:"pc_addr"`
	BridgeLocal    string   `json:"bridge_local"`
	UpdateLocal    string   `json:"update_local"`
	UpdateRemote   string   `json:"update_remote"`
	MCPTailnetPort int      `json:"mcp_tailnet_port"`
	MCPLocal       string   `json:"mcp_local"`
	Error          string   `json:"error"`
	UpdatedAt      string   `json:"updated_at"`
}

type state struct {
	mu      sync.Mutex
	payload statusPayload
	file    string
}

func (s *state) set(fn func(*statusPayload)) {
	s.mu.Lock()
	fn(&s.payload)
	s.payload.UpdatedAt = time.Now().Format(time.RFC3339)
	data, err := json.MarshalIndent(s.payload, "", "  ")
	file := s.file
	s.mu.Unlock()
	if err != nil || file == "" {
		return
	}
	_ = os.MkdirAll(filepath.Dir(file), 0700)
	tmp := file + ".tmp"
	if err := os.WriteFile(tmp, data, 0600); err == nil {
		_ = os.Rename(tmp, file)
	}
}

func (s *state) updateFromLog(line string) {
	lower := strings.ToLower(line)
	if strings.Contains(line, "https://") &&
		(strings.Contains(lower, "login") || strings.Contains(lower, "auth") || strings.Contains(lower, "visit")) {
		start := strings.Index(line, "https://")
		url := line[start:]
		if sp := strings.IndexAny(url, " \t\r\n"); sp >= 0 {
			url = url[:sp]
		}
		s.set(func(p *statusPayload) {
			p.AuthURL = strings.TrimRight(url, ".,)")
			if p.State == "starting" {
				p.State = "needs_auth"
			}
		})
	}
}

func copyBoth(a, b net.Conn) {
	var wg sync.WaitGroup
	wg.Add(2)
	go func() {
		defer wg.Done()
		_, _ = io.Copy(a, b)
		if tc, ok := a.(*net.TCPConn); ok {
			_ = tc.CloseWrite()
		}
	}()
	go func() {
		defer wg.Done()
		_, _ = io.Copy(b, a)
		if tc, ok := b.(*net.TCPConn); ok {
			_ = tc.CloseWrite()
		}
	}()
	wg.Wait()
	_ = a.Close()
	_ = b.Close()
}

// deriveUpdateAddr returns the PC update server address (same host as the bridge,
// port 8795) so the embedded tsnet node can proxy it locally.
func deriveUpdateAddr(pcAddr string) string {
	host, _, err := net.SplitHostPort(pcAddr)
	if err != nil || host == "" {
		return ""
	}
	return net.JoinHostPort(host, "8795")
}

type dialContextFunc func(ctx context.Context, network, addr string) (net.Conn, error)

// proxyListener accepts connections on ln and forwards each one to remoteAddr
// using dial. It returns when ln is closed or ctx is done.
// It is shared by the bridge proxy and the update proxy.
func proxyListener(ctx context.Context, ln net.Listener, remoteAddr, label string, dial dialContextFunc) {
	for {
		c, err := ln.Accept()
		if err != nil {
			return
		}
		go func(local net.Conn) {
			dctx, dcancel := context.WithTimeout(ctx, 15*time.Second)
			remote, err := dial(dctx, "tcp", remoteAddr)
			dcancel()
			if err != nil {
				fmt.Fprintf(os.Stderr, "tsnet-helper: dial %s (%s) failed: %v\n", label, remoteAddr, err)
				_ = local.Close()
				return
			}
			copyBoth(local, remote)
		}(c)
	}
}

func startLocalProxy(ctx context.Context, listenAddr string, st *state, errPrefix string, remoteAddr, label string, dial dialContextFunc) {
	ln, err := net.Listen("tcp", listenAddr)
	if err != nil {
		st.set(func(p *statusPayload) {
			p.State = "error"
			p.Error = fmt.Sprintf("%s %s: %v", errPrefix, listenAddr, err)
		})
		fmt.Fprintf(os.Stderr, "tsnet-helper: %s %s: %v\n", errPrefix, listenAddr, err)
		return
	}
	fmt.Fprintf(os.Stderr, "tsnet-helper: %s %s -> %s\n", label, listenAddr, remoteAddr)
	proxyListener(ctx, ln, remoteAddr, label, dial)
}

func main() {
	var (
		stateDir     = flag.String("state-dir", "", "persistent tsnet state dir")
		hostname     = flag.String("hostname", "niji-phone", "tailnet hostname")
		controlURL   = flag.String("control-url", "", "custom control URL (Headscale); empty = Tailscale")
		pcAddr       = flag.String("pc-addr", "100.64.0.3:8791", "PC Niji bridge tailnet address")
		bridgeLocal  = flag.String("bridge-local", "127.0.0.1:18791", "local TCP address proxying to PC bridge")
		updateLocal  = flag.String("update-local", "127.0.0.1:18795", "local TCP address proxying to PC update server")
		updateRemote = flag.String("update-remote", "", "PC update server tailnet address (empty = host of pc-addr + :8795)")
		mcpTailPort  = flag.Int("mcp-tailnet-port", 8080, "tailnet TCP port exposing phone PocketMCP")
		mcpLocal     = flag.String("mcp-local", "127.0.0.1:8080", "local PocketMCP address")
		statusFile   = flag.String("status-file", "", "status JSON path")
	)
	flag.Parse()

	updateAddr := *updateRemote
	if updateAddr == "" {
		updateAddr = deriveUpdateAddr(*pcAddr)
	}

	if *stateDir == "" {
		home, _ := os.UserHomeDir()
		*stateDir = filepath.Join(home, "tsnet-state")
	}
	if *statusFile == "" {
		*statusFile = filepath.Join(*stateDir, "status.json")
	}
	if err := os.MkdirAll(*stateDir, 0700); err != nil {
		fmt.Fprintf(os.Stderr, "tsnet-helper: mkdir state dir: %v\n", err)
		os.Exit(1)
	}
	// Android 上 os.UserConfigDir/UserCacheDir 不可用：显式给 logpolicy 一个可写目录。
	if os.Getenv("TS_LOGS_DIR") == "" {
		logsDir := filepath.Join(*stateDir, "logs")
		_ = os.MkdirAll(logsDir, 0700)
		_ = os.Setenv("TS_LOGS_DIR", logsDir)
	}
	if os.Getenv("HOME") == "" {
		_ = os.Setenv("HOME", *stateDir)
	}

	st := &state{
		file: *statusFile,
		payload: statusPayload{
			State:          "starting",
			PCAddr:         *pcAddr,
			BridgeLocal:    *bridgeLocal,
			UpdateLocal:    *updateLocal,
			UpdateRemote:   updateAddr,
			MCPTailnetPort: *mcpTailPort,
			MCPLocal:       *mcpLocal,
		},
	}
	st.set(func(p *statusPayload) {})

	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	sigCh := make(chan os.Signal, 1)
	signal.Notify(sigCh, syscall.SIGINT, syscall.SIGTERM)
	go func() {
		<-sigCh
		cancel()
	}()

	server := &tsnet.Server{
		Dir:        *stateDir,
		Hostname:   *hostname,
		ControlURL: *controlURL,
		AuthKey:    os.Getenv("TS_AUTHKEY"),
		UserLogf: func(format string, args ...any) {
			line := fmt.Sprintf(format, args...)
			fmt.Fprintf(os.Stderr, "[tsnet] %s\n", line)
			st.updateFromLog(line)
		},
		Logf: func(format string, args ...any) {
			line := fmt.Sprintf(format, args...)
			if strings.Contains(line, "https://") {
				st.updateFromLog(line)
			}
		},
	}
	defer server.Close()

	// 状态主要由 UserLogf（授权 URL）与下方 Up 返回值更新；不轮询 LocalClient，
	// 避免 tsnet backend 尚未就绪时拿到 nil *local.Client 触发 panic。

	// Wait until the node is up and authenticated.
	upCtx, upCancel := context.WithTimeout(ctx, 10*time.Minute)
	upStatus, upErr := server.Up(upCtx)
	upCancel()
	if upErr != nil {
		st.set(func(p *statusPayload) {
			p.State = "error"
			p.Error = upErr.Error()
		})
		fmt.Fprintf(os.Stderr, "tsnet-helper: Up failed: %v\n", upErr)
		os.Exit(2)
	}
	ip := ""
	if upStatus != nil {
		for _, a := range upStatus.TailscaleIPs {
			if a.Is4() {
				ip = a.String()
				break
			}
		}
		if ip == "" && len(upStatus.TailscaleIPs) > 0 {
			ip = upStatus.TailscaleIPs[0].String()
		}
	}
	st.set(func(p *statusPayload) {
		p.State = "running"
		p.BackendState = "Running"
		p.TailscaleIP = ip
		p.TailscaleIPs = []string{ip}
		p.AuthURL = ""
		p.Error = ""
	})
	fmt.Fprintf(os.Stderr, "tsnet-helper: node online ip=%s\n", ip)

	// 1) Local bridge proxy -> PC bridge over tailnet.
	go startLocalProxy(ctx, *bridgeLocal, st, "listen bridge-local",
		*pcAddr, "bridge proxy", server.Dial)

	// 2) Local update proxy -> PC update server over tailnet.
	if *updateLocal != "" && updateAddr != "" {
		go startLocalProxy(ctx, *updateLocal, st, "listen update-local",
			updateAddr, "update proxy", server.Dial)
	}

	// 3) Tailnet listener -> local PocketMCP.
	if *mcpTailPort > 0 {
		go func() {
			ln, err := server.Listen("tcp", fmt.Sprintf(":%d", *mcpTailPort))
			if err != nil {
				st.set(func(p *statusPayload) {
					p.State = "error"
					p.Error = fmt.Sprintf("listen tailnet :%d: %v", *mcpTailPort, err)
				})
				fmt.Fprintf(os.Stderr, "tsnet-helper: %v\n", err)
				return
			}
			fmt.Fprintf(os.Stderr, "tsnet-helper: tailnet :%d -> %s\n", *mcpTailPort, *mcpLocal)
			for {
				c, err := ln.Accept()
				if err != nil {
					return
				}
				go func(remote net.Conn) {
					local, err := net.DialTimeout("tcp", *mcpLocal, 5*time.Second)
					if err != nil {
						_ = remote.Close()
						return
					}
					copyBoth(remote, local)
				}(c)
			}
		}()
	}

	<-ctx.Done()
	st.set(func(p *statusPayload) {
		p.State = "stopped"
	})
}
