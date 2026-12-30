package main

import (
	"context"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

func TestDeriveUpdateAddr(t *testing.T) {
	cases := []struct {
		pc   string
		want string
	}{
		{"100.64.0.3:8791", "100.64.0.3:8795"},
		{"niji-pc.example.ts.net:8791", "niji-pc.example.ts.net:8795"},
		{"[fd7a:115c:a1e0::1]:8791", "[fd7a:115c:a1e0::1]:8795"},
		{"bad-address", ""},
		{"", ""},
	}
	for _, tc := range cases {
		if got := deriveUpdateAddr(tc.pc); got != tc.want {
			t.Errorf("deriveUpdateAddr(%q) = %q, want %q", tc.pc, got, tc.want)
		}
	}
}

func TestProxyListenerForwardsHTTP(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/update.json" {
			http.NotFound(w, r)
			return
		}
		_, _ = w.Write([]byte(`{"versionCode":45,"apkUrl":"http://127.0.0.1:18795/niji-phone.apk"}`))
	}))
	defer srv.Close()
	remote := srv.Listener.Addr().String()

	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatalf("listen: %v", err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	go proxyListener(ctx, ln, remote, "test", (&net.Dialer{}).DialContext)
	defer ln.Close()

	client := &http.Client{Timeout: 5 * time.Second}
	resp, err := client.Get("http://" + ln.Addr().String() + "/update.json")
	if err != nil {
		t.Fatalf("GET through proxy: %v", err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("status = %d, want 200", resp.StatusCode)
	}
	body, err := io.ReadAll(resp.Body)
	if err != nil {
		t.Fatalf("read body: %v", err)
	}
	want := `{"versionCode":45,"apkUrl":"http://127.0.0.1:18795/niji-phone.apk"}`
	if string(body) != want {
		t.Fatalf("body = %q, want %q", body, want)
	}
}

func TestProxyListenerDialFailureClosesConnection(t *testing.T) {
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatalf("listen: %v", err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	dial := func(ctx context.Context, network, addr string) (net.Conn, error) {
		return nil, io.ErrUnexpectedEOF
	}
	go proxyListener(ctx, ln, "127.0.0.1:1", "test", dial)
	defer ln.Close()

	conn, err := net.DialTimeout("tcp", ln.Addr().String(), 2*time.Second)
	if err != nil {
		t.Fatalf("dial proxy: %v", err)
	}
	defer conn.Close()
	_ = conn.SetReadDeadline(time.Now().Add(2 * time.Second))
	buf := make([]byte, 1)
	if _, err := conn.Read(buf); err == nil {
		t.Fatalf("expected connection to be closed after dial failure")
	}
}
