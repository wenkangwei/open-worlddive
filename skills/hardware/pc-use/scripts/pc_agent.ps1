# pc-use elevated agent: executes allowlisted PC control actions from a file spool.
# Started by pc_ctl.py via UAC (RunAs). Stop by writing stop.flag into the spool dir.
param([string]$SpoolDir = "")

$ErrorActionPreference = "Stop"
if (-not $SpoolDir) {
  $SpoolDir = Join-Path $env:TEMP "niji_pc_use"
}
New-Item -ItemType Directory -Force -Path $SpoolDir | Out-Null

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class PcNative {
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
  [StructLayout(LayoutKind.Sequential)] public struct MOUSEINPUT { public int dx; public int dy; public uint mouseData; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
  [StructLayout(LayoutKind.Sequential)] public struct KEYBDINPUT { public ushort wVk; public ushort wScan; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
  [StructLayout(LayoutKind.Explicit)] public struct INPUTUNION { [FieldOffset(0)] public MOUSEINPUT mi; [FieldOffset(0)] public KEYBDINPUT ki; }
  [StructLayout(LayoutKind.Sequential)] public struct INPUT { public uint type; public INPUTUNION u; }
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
  [DllImport("user32.dll")] public static extern bool GetCursorPos(out POINT p);
  [DllImport("user32.dll")] public static extern int GetSystemMetrics(int i);
  [DllImport("user32.dll", SetLastError=true)] public static extern uint SendInput(uint n, INPUT[] a, int size);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc f, IntPtr l);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowTextLength(IntPtr h);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);

  const uint MOUSEEVENTF_MOVE = 0x0001;
  const uint MOUSEEVENTF_LEFTDOWN = 0x0002;
  const uint MOUSEEVENTF_LEFTUP = 0x0004;
  const uint MOUSEEVENTF_RIGHTDOWN = 0x0008;
  const uint MOUSEEVENTF_RIGHTUP = 0x0010;
  const uint MOUSEEVENTF_MIDDLEDOWN = 0x0020;
  const uint MOUSEEVENTF_MIDDLEUP = 0x0040;
  const uint MOUSEEVENTF_WHEEL = 0x0800;
  const uint KEYEVENTF_KEYUP = 0x0002;

  public static void Init() { SetProcessDPIAware(); }

  public static void MoveAbs(int x, int y) {
    int w = GetSystemMetrics(0), h = GetSystemMetrics(1);
    if (w < 2) w = 2; if (h < 2) h = 2;
    INPUT[] a = new INPUT[1];
    a[0].type = 0;
    a[0].u.mi.dx = (int)Math.Round(x * 65535.0 / (w - 1));
    a[0].u.mi.dy = (int)Math.Round(y * 65535.0 / (h - 1));
    a[0].u.mi.dwFlags = MOUSEEVENTF_MOVE | 0x8000;
    SendInput(1, a, Marshal.SizeOf(typeof(INPUT)));
  }

  public static void MouseButton(string button, bool down) {
    INPUT[] a = new INPUT[1];
    a[0].type = 0;
    uint f = MOUSEEVENTF_LEFTDOWN;
    string b = (button ?? "left").ToLower();
    if (b == "right") f = down ? MOUSEEVENTF_RIGHTDOWN : MOUSEEVENTF_RIGHTUP;
    else if (b == "middle") f = down ? MOUSEEVENTF_MIDDLEDOWN : MOUSEEVENTF_MIDDLEUP;
    else f = down ? MOUSEEVENTF_LEFTDOWN : MOUSEEVENTF_LEFTUP;
    a[0].u.mi.dwFlags = f;
    SendInput(1, a, Marshal.SizeOf(typeof(INPUT)));
  }

  public static void Wheel(int delta) {
    INPUT[] a = new INPUT[1];
    a[0].type = 0;
    a[0].u.mi.mouseData = (uint)delta;
    a[0].u.mi.dwFlags = MOUSEEVENTF_WHEEL;
    SendInput(1, a, Marshal.SizeOf(typeof(INPUT)));
  }

  public static void Key(ushort vk, bool up) {
    INPUT[] a = new INPUT[1];
    a[0].type = 1;
    a[0].u.ki.wVk = vk;
    a[0].u.ki.wScan = 0;
    a[0].u.ki.dwFlags = up ? KEYEVENTF_KEYUP : 0;
    SendInput(1, a, Marshal.SizeOf(typeof(INPUT)));
  }

  public static string Cursor() {
    POINT p; GetCursorPos(out p);
    return p.X + "," + p.Y;
  }

  public static string ListWindows() {
    StringBuilder sb = new StringBuilder();
    sb.Append("[");
    bool first = true;
    EnumWindows((h, l) => {
      if (!IsWindowVisible(h)) return true;
      int len = GetWindowTextLength(h);
      if (len <= 0) return true;
      StringBuilder t = new StringBuilder(len + 2);
      GetWindowText(h, t, t.Capacity);
      RECT r; GetWindowRect(h, out r);
      uint pid; GetWindowThreadProcessId(h, out pid);
      if (!first) sb.Append(",");
      first = false;
      sb.AppendFormat("{{\"hwnd\":{0},\"pid\":{1},\"title\":{2},\"rect\":[{3},{4},{5},{6}],\"minimized\":{7}}}",
        h.ToInt64(), pid, Q(t.ToString()), r.L, r.T, r.R, r.B, IsIconic(h) ? "true" : "false");
      return true;
    }, IntPtr.Zero);
    sb.Append("]");
    return sb.ToString();
  }

  public static string Q(string s) {
    if (s == null) return "\"\"";
    StringBuilder b = new StringBuilder("\"");
    foreach (char c in s) {
      if (c == '\\') b.Append("\\\\");
      else if (c == '"') b.Append("\\\"");
      else if (c == '\n') b.Append("\\n");
      else if (c == '\r') b.Append("\\r");
      else if (c == '\t') b.Append("\\t");
      else if (c < 32) b.AppendFormat("\\u{0:x4}", (int)c);
      else b.Append(c);
    }
    b.Append("\"");
    return b.ToString();
  }
}
"@

$script:VK = @{
  "enter"=0x0D; "esc"=0x1B; "escape"=0x1B; "tab"=0x09; "space"=0x20; "backspace"=0x08;
  "delete"=0x2E; "del"=0x2E; "insert"=0x2D; "ins"=0x2D; "up"=0x26; "down"=0x28;
  "left"=0x25; "right"=0x27; "home"=0x24; "end"=0x23; "pageup"=0x21; "pagedown"=0x22;
  "ctrl"=0x11; "control"=0x11; "alt"=0x12; "shift"=0x10; "win"=0x5B; "lwin"=0x5B;
  "rwin"=0x5C; "capslock"=0x14; "printscreen"=0x2C; "pause"=0x13; "numlock"=0x90;
  "scrolllock"=0x91; "plus"=0xBB; "minus"=0xBD; "comma"=0xBC; "period"=0xBE;
  "slash"=0xBF; "backslash"=0xDC; "semicolon"=0xBA; "quote"=0xDE;
  "bracketleft"=0xDB; "bracketright"=0xDD; "grave"=0xC0
}
for ($i = 1; $i -le 12; $i++) { $script:VK["f$i"] = 0x6F + $i }

function Resolve-Vk([string]$name) {
  $n = $name.Trim().ToLower()
  if ($script:VK.ContainsKey($n)) { return [int]$script:VK[$n] }
  if ($n.Length -eq 1) {
    $ch = $n.ToUpper()[0]
    if (($ch -ge [char]'A' -and $ch -le [char]'Z') -or ($ch -ge [char]'0' -and $ch -le [char]'9')) { return [int]$ch }
    switch ($ch) {
      '-' { return 0xBD } '=' { return 0xBB } '[' { return 0xDB } ']' { return 0xDD }
      ';' { return 0xBA } "'" { return 0xDE } ',' { return 0xBC } '.' { return 0xBE }
      '/' { return 0xBF } '\' { return 0xDC } '`' { return 0xC0 }
    }
  }
  throw "unknown key: $name"
}

function Send-Chord([string]$spec) {
  $parts = $spec -split '\+'
  $vks = @()
  foreach ($p in $parts) { $vks += (Resolve-Vk $p) }
  for ($i = 0; $i -lt $vks.Count; $i++) {
    [PcNative]::Key([uint16]$vks[$i], $false)
    Start-Sleep -Milliseconds 25
  }
  for ($i = $vks.Count - 1; $i -ge 0; $i--) {
    [PcNative]::Key([uint16]$vks[$i], $true)
    Start-Sleep -Milliseconds 25
  }
}

function Arg($a, [string]$name, $default) {
  if ($null -eq $a) { return $default }
  $p = $a.PSObject.Properties[$name]
  if ($null -eq $p -or $null -eq $p.Value) { return $default }
  return $p.Value
}

function Send-Result([string]$id, $obj) {
  $h = @{}
  # 注意：不要用 $obj.Keys——若结果里恰好有名为 keys 的键，PowerShell 点访问会返回该键的值而非 KeyCollection
  if ($obj -is [hashtable]) { foreach ($kv in $obj.GetEnumerator()) { $h[[string]$kv.Key] = $kv.Value } }
  $h["id"] = $id
  $json = $h | ConvertTo-Json -Depth 8 -Compress
  $tmp = Join-Path $SpoolDir ("res_" + $id + ".json.tmp")
  $dst = Join-Path $SpoolDir ("res_" + $id + ".json")
  [System.IO.File]::WriteAllText($tmp, $json, (New-Object System.Text.UTF8Encoding($false)))
  Move-Item -Force -LiteralPath $tmp -Destination $dst
}

[void][PcNative]::Init()
New-Item -ItemType Directory -Force -Path $SpoolDir | Out-Null
[System.IO.File]::WriteAllText((Join-Path $SpoolDir "agent_ready.txt"), ("pid=" + $PID + " ts=" + (Get-Date).ToString("o")), (New-Object System.Text.UTF8Encoding($false)))

$lastHb = [DateTime]::MinValue
while ($true) {
  if (Test-Path (Join-Path $SpoolDir "stop.flag")) { break }
  if (((Get-Date) - $lastHb).TotalMilliseconds -gt 800) {
    try { [System.IO.File]::WriteAllText((Join-Path $SpoolDir "heartbeat.txt"), ((Get-Date).ToString("o") + " pid=" + $PID), (New-Object System.Text.UTF8Encoding($false))) } catch {}
    $lastHb = Get-Date
  }
  $reqs = Get-ChildItem -LiteralPath $SpoolDir -Filter "req_*.json" -ErrorAction SilentlyContinue | Sort-Object Name
  foreach ($f in $reqs) {
    $id = "unknown"
    try {
      $raw = [System.IO.File]::ReadAllText($f.FullName, [System.Text.Encoding]::UTF8)
      $req = $raw | ConvertFrom-Json
      $id = [string]$req.id
      $action = [string]$req.action
      $a = $req.args
      $res = @{}
      switch ($action) {
        "ping" {
          $isAdmin = (New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
          $res = @{ ok=$true; admin=$isAdmin; pid=$PID; width=[PcNative]::GetSystemMetrics(0); height=[PcNative]::GetSystemMetrics(1); cursor=[PcNative]::Cursor() }
        }
        "shot" {
          $out = Join-Path $SpoolDir ("shot_" + $id + ".png")
          $b = [System.Windows.Forms.SystemInformation]::VirtualScreen
          $bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
          $g = [System.Drawing.Graphics]::FromImage($bmp)
          $g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size)
          $bmp.Save($out, [System.Drawing.Imaging.ImageFormat]::Png)
          $g.Dispose(); $bmp.Dispose()
          $res = @{ ok=$true; path=$out; width=$b.Width; height=$b.Height; cursor=[PcNative]::Cursor() }
        }
        "windows" {
          $res = @{ ok=$true; windows=[PcNative]::ListWindows(); foreground=([PcNative]::GetForegroundWindow()).ToInt64() }
        }
        "focus" {
          $hv = [int64](Arg $a "hwnd" 0)
          if ($hv -eq 0) { throw "hwnd required" }
          $h = [IntPtr]$hv
          [PcNative]::ShowWindow($h, 9) | Out-Null
          [PcNative]::ShowWindow($h, 5) | Out-Null
          [PcNative]::keybd_event(0x12, 0, 0, [UIntPtr]::Zero)
          [PcNative]::SetForegroundWindow($h) | Out-Null
          [PcNative]::keybd_event(0x12, 0, 2, [UIntPtr]::Zero)
          Start-Sleep -Milliseconds 250
          $fg = [PcNative]::GetForegroundWindow()
          $res = @{ ok=$true; foreground=$fg.ToInt64(); matched=($fg -eq $h) }
        }
        "launch" {
          $prog = [string](Arg $a "program" "")
          if (-not $prog) { throw "program required" }
          if ($prog.Length -gt 512) { throw "program too long" }
          $pargs = [string](Arg $a "args" "")
          if ($pargs) { $p = Start-Process -FilePath $prog -ArgumentList $pargs -PassThru }
          else { $p = Start-Process -FilePath $prog -PassThru }
          $res = @{ ok=$true; pid=$p.Id }
        }
        "move" {
          $x = [int](Arg $a "x" -1); $y = [int](Arg $a "y" -1)
          if ($x -lt 0 -or $y -lt 0) { throw "x,y required" }
          [PcNative]::MoveAbs($x, $y)
          Start-Sleep -Milliseconds 80
          $res = @{ ok=$true; cursor=[PcNative]::Cursor() }
        }
        "click" {
          $x = [int](Arg $a "x" -1); $y = [int](Arg $a "y" -1)
          if ($x -lt 0 -or $y -lt 0) { throw "x,y required" }
          $btn = [string](Arg $a "button" "left")
          $count = [int](Arg $a "count" 1)
          [PcNative]::MoveAbs($x, $y)
          Start-Sleep -Milliseconds 70
          for ($i = 0; $i -lt $count; $i++) {
            [PcNative]::MouseButton($btn, $true)
            Start-Sleep -Milliseconds 45
            [PcNative]::MouseButton($btn, $false)
            if ($i -lt $count - 1) { Start-Sleep -Milliseconds 70 }
          }
          Start-Sleep -Milliseconds 90
          $res = @{ ok=$true; cursor=[PcNative]::Cursor() }
        }
        "drag" {
          $x1 = [int](Arg $a "x1" -1); $y1 = [int](Arg $a "y1" -1)
          $x2 = [int](Arg $a "x2" -1); $y2 = [int](Arg $a "y2" -1)
          if ($x1 -lt 0 -or $y1 -lt 0 -or $x2 -lt 0 -or $y2 -lt 0) { throw "x1,y1,x2,y2 required" }
          $dur = [int](Arg $a "duration_ms" 350)
          $steps = 16
          $btn = [string](Arg $a "button" "left")
          [PcNative]::MoveAbs($x1, $y1)
          Start-Sleep -Milliseconds 80
          [PcNative]::MouseButton($btn, $true)
          Start-Sleep -Milliseconds 80
          for ($i = 1; $i -le $steps; $i++) {
            $xx = [int]($x1 + ($x2 - $x1) * $i / $steps)
            $yy = [int]($y1 + ($y2 - $y1) * $i / $steps)
            [PcNative]::MoveAbs($xx, $yy)
            Start-Sleep -Milliseconds ([Math]::Max(10, [int]($dur / $steps)))
          }
          Start-Sleep -Milliseconds 60
          [PcNative]::MouseButton($btn, $false)
          Start-Sleep -Milliseconds 80
          $res = @{ ok=$true; cursor=[PcNative]::Cursor() }
        }
        "scroll" {
          $x = [int](Arg $a "x" -1); $y = [int](Arg $a "y" -1)
          $delta = [int](Arg $a "delta" 0)
          if ($x -ge 0 -and $y -ge 0) { [PcNative]::MoveAbs($x, $y); Start-Sleep -Milliseconds 60 }
          [PcNative]::Wheel($delta)
          $res = @{ ok=$true }
        }
        "key" {
          $keys = [string](Arg $a "keys" "")
          if (-not $keys) { throw "keys required" }
          Send-Chord $keys
          $res = @{ ok=$true; keys=$keys }
        }
        "type" {
          $text = [string](Arg $a "text" "")
          if ($text.Length -gt 4000) { throw "text too long" }
          Set-Clipboard -Value $text
          Start-Sleep -Milliseconds 60
          Send-Chord "ctrl+v"
          Start-Sleep -Milliseconds 80
          $res = @{ ok=$true; length=$text.Length }
        }
        default { throw "unknown action: $action" }
      }
      Send-Result $id $res
    } catch {
      try { Send-Result $id @{ ok=$false; error=([string]$_.Exception.Message) } } catch {}
    }
    Remove-Item -Force -LiteralPath $f.FullName -ErrorAction SilentlyContinue
  }
  Start-Sleep -Milliseconds 60
}
