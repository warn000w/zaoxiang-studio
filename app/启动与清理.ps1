# 造相 · 启动与清理（三个按钮：启动/停止、清理图库、清理生成记录）
# CLI：pwsh -File 启动与清理.ps1 -Action start|stop|status|clean-gallery|clean-history
param(
    [ValidateSet('gui', 'start', 'stop', 'status', 'clean-gallery', 'clean-gallery-dry', 'clean-history')]
    [string]$Action = 'gui'
)

$ComfyRoot = 'D:\ComfyUI_windows_portable'
$ComfyPy = Join-Path $ComfyRoot 'python_embeded\python.exe'
$ComfyMain = Join-Path $ComfyRoot 'ComfyUI\main.py'
$ComfyTemp = Join-Path $ComfyRoot 'ComfyUI\temp'

$AppDir = $PSScriptRoot
if (-not $AppDir) { $AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
$BaseDir = Split-Path -Parent $AppDir
$GalleryDir = Join-Path $BaseDir 'gallery'
$YamlPath = Join-Path $BaseDir 'extra_model_paths.yaml'

# 用 ComfyUI 便携版 Python（路径稳定），不再依赖会变动的沙箱 Python 目录
$SandboxPy = $ComfyPy
$ComfyUrl = 'http://127.0.0.1:8188'
$PortalUrl = 'http://127.0.0.1:8000'
$script:LogBox = $null
$script:StatusLabel = $null
$script:MainBtn = $null

function Write-Log([string]$msg) {
    $line = (Get-Date -Format 'HH:mm:ss') + '  ' + $msg
    Write-Host $line
    if ($script:LogBox) {
        $script:LogBox.AppendText($line + "`r`n")
        $script:LogBox.SelectionStart = $script:LogBox.Text.Length
        $script:LogBox.ScrollToCaret()
        [System.Windows.Forms.Application]::DoEvents()
    }
}

function Get-PortOwner([int]$Port) {
    $c = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($c) { return [int]$c.OwningProcess }
    return 0
}

function Test-Listening([int]$Port) { (Get-PortOwner $Port) -ne 0 }

Add-Type -AssemblyName System.Net.Http -ErrorAction SilentlyContinue
$script:HttpProbe = $null

function Wait-Http([string]$Url, [int]$Seconds) {
    # 复用 HttpClient（省去 Invoke-WebRequest 每次新建开销），180ms 快速轮询感知就绪瞬间
    if (-not $script:HttpProbe) {
        $script:HttpProbe = New-Object System.Net.Http.HttpClient
        $script:HttpProbe.Timeout = [TimeSpan]::FromSeconds(2)
    }
    $client = $script:HttpProbe
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $task = $client.GetAsync($Url)
            if ($task.Wait(2500)) {
                $r = $task.GetAwaiter().GetResult()
                if ([int]$r.StatusCode -lt 500) { $r.Dispose(); return $true }
                $r.Dispose()
            }
        } catch {}
        Start-Sleep -Milliseconds 180
        if ($script:LogBox) { [System.Windows.Forms.Application]::DoEvents() }
    }
    return $false
}

$script:LanInfoCache = $null
$script:LanInfoCacheAt = [datetime]::MinValue

function Get-LanInfoUncached {
    # 接了网线后 WLAN 会残留旧地址（如 192.168.1.101），只按网卡别名取第一条会报错地址。
    # 判据：网卡已连接 + 有默认网关 + 排除虚拟网卡（Radmin / VPN / TUN / Hyper-V），
    # 并且有线优先于无线——有线是常驻链路，无线随时可能断开。
    $cands = Get-NetIPConfiguration -ErrorAction SilentlyContinue | Where-Object {
        $_.IPv4Address -and $_.IPv4DefaultGateway -and
        $_.NetAdapter.Status -eq 'Up' -and
        $_.InterfaceAlias -notmatch 'Radmin|VPN|TAP|TUN|okz|Loopback|vEthernet|Hyper-V'
    }
    $pick = {
        param($pattern, $kind)
        $one = $cands | Where-Object { $_.InterfaceAlias -match $pattern } | Select-Object -First 1
        if (-not $one) { return $null }
        return [pscustomobject]@{
            Ip      = ($one.IPv4Address | Select-Object -First 1).IPAddress
            Alias   = $one.InterfaceAlias
            Kind    = $kind
            Gateway = $one.IPv4DefaultGateway.NextHop
        }
    }
    $eth = & $pick '以太网|Ethernet' '有线'
    if ($eth) { return $eth }
    $wifi = & $pick 'WLAN|Wi-Fi' '无线'
    if ($wifi) { return $wifi }
    $any = $cands | Select-Object -First 1
    if ($any) {
        return [pscustomobject]@{
            Ip      = ($any.IPv4Address | Select-Object -First 1).IPAddress
            Alias   = $any.InterfaceAlias
            Kind    = '其他'
            Gateway = $any.IPv4DefaultGateway.NextHop
        }
    }
    return $null
}

function Get-LanInfo {
    if ($script:LanInfoCache -and ((Get-Date) - $script:LanInfoCacheAt).TotalSeconds -lt 30) {
        return $script:LanInfoCache
    }
    $script:LanInfoCache = Get-LanInfoUncached
    $script:LanInfoCacheAt = Get-Date
    return $script:LanInfoCache
}

function Get-LanIp {
    $info = Get-LanInfo
    if ($info) { return $info.Ip }
    return $null
}

function Start-Comfy([switch]$NoWait) {
    if (Test-Listening 8188) { Write-Log 'ComfyUI 已在运行（8188），跳过启动'; return $true }
    Write-Log '启动 ComfyUI（外部模型 + 外部图库，关闭网页资产扫描减负）…'
    $argList = @('-s', $ComfyMain, '--windows-standalone-build',
                 '--extra-model-paths-config', $YamlPath,
                 '--output-directory', $GalleryDir,
                 '--port', '8188', '--disable-assets')
    $logDir = Join-Path $BaseDir 'logs'
    if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
    Start-Process -FilePath $ComfyPy -ArgumentList $argList -WorkingDirectory $ComfyRoot -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $logDir 'comfy_live_stdout.log') `
        -RedirectStandardError (Join-Path $logDir 'comfy_live_stderr.log')
    if ($NoWait) { return $true }
    if (Wait-Http "$ComfyUrl/system_stats" 180) { Write-Log 'ComfyUI 已就绪'; return $true }
    Write-Log 'ComfyUI 启动超时：检查显卡驱动或 extra_model_paths.yaml'
    return $false
}

function Start-Portal([switch]$NoWait) {
    if (Test-Listening 8000) { Write-Log '门户后端已在运行（8000），跳过启动'; return $true }
    Write-Log '启动门户后端…'
    $logFile = Join-Path $AppDir '_portal.log'
    $errFile = Join-Path $AppDir '_portal.err.log'
    Start-Process -FilePath $SandboxPy -ArgumentList "`"$AppDir\run_portal.py`"" `
        -WorkingDirectory $AppDir -WindowStyle Hidden `
        -RedirectStandardOutput $logFile -RedirectStandardError $errFile
    if ($NoWait) { return $true }
    if (Wait-Http "$PortalUrl/api/mode" 60) { Write-Log '门户后端已就绪'; return $true }
    $tail = ''
    if (Test-Path -LiteralPath $errFile) {
        $tail = (Get-Content -LiteralPath $errFile -Tail 5 -Encoding UTF8) -join ' | '
    }
    Write-Log "门户后端启动失败。错误输出：$tail"
    return $false
}

function Show-Address {
    $info = Get-LanInfo
    $script:MobileUrl = if ($info) { "http://$($info.Ip):8000" } else { $null }
    if ($info) {
        $text = "电脑：$PortalUrl   手机：http://$($info.Ip):8000（$($info.Kind)·$($info.Alias)）"
        # 有线/无线同时在线时，把备用地址也列出来，免得主人拿旧地址在手机上试
        $alts = Get-NetIPConfiguration -ErrorAction SilentlyContinue | Where-Object {
            $_.IPv4Address -and $_.IPv4DefaultGateway -and $_.NetAdapter.Status -eq 'Up' -and
            $_.InterfaceAlias -notmatch 'Radmin|VPN|TAP|TUN|okz|Loopback|vEthernet|Hyper-V' -and
            ($_.IPv4Address | Select-Object -First 1).IPAddress -ne $info.Ip
        }
        if ($alts) {
            $extra = ($alts | ForEach-Object { "http://$((($_.IPv4Address | Select-Object -First 1).IPAddress))`:8000" }) -join ' / '
            $text += "   备用：$extra"
        }
    } else {
        $text = "电脑：$PortalUrl   手机：未获取到局域网 IP（检查网线/路由器）"
    }
    Write-Log $text
    if ($script:StatusLabel) { $script:StatusLabel.Text = "电脑  $PortalUrl`r`n手机  http://$($info.Ip):8000（$($info.Kind)）" }
    return $text
}

function Test-LanReach {
    # 拉起后自检一次：手机能不能打开，取决于「本机这个 IP 上 8000 是否真的在应答」，
    # 只监听 127.0.0.1、端口被占、防火墙拦网络类别，都会在这里暴露。
    $info = Get-LanInfo
    if (-not $info) { return }
    $url = "http://$($info.Ip):8000/"
    if (Wait-Http $url 6) {
        Write-Log "局域网自检：$url 本机可访问（手机连同一路由器即可打开）"
    } else {
        Write-Log "局域网自检：$url 打不开——多因防火墙没放行当前网络类别($($info.Kind))，或门户只监听了 127.0.0.1"
    }
}

function Stop-All {
    $ids = @((Get-PortOwner 8000), (Get-PortOwner 8188)) | Where-Object { $_ -ne 0 } | Select-Object -Unique
    if (-not $ids) { Write-Log '没有需要停止的服务'; return }
    foreach ($procId in $ids) {
        try { Stop-Process -Id $procId -Force -ErrorAction Stop; Write-Log "已停止进程 $procId" }
        catch { Write-Log "停止 $procId 失败：$($_.Exception.Message)" }
    }
    Start-Sleep -Seconds 2
    $left = @((Get-PortOwner 8000), (Get-PortOwner 8188)) | Where-Object { $_ -ne 0 }
    if ($left) { Write-Log "仍有进程占用端口：$($left -join ', ')" } else { Write-Log '端口 8000 / 8188 已释放' }
}

function Clear-Gallery([bool]$DryRun) {
    $pyScript = Join-Path $AppDir 'cleanup_tool.py'
    $pyArgs = @($pyScript)
    if ($DryRun) { $pyArgs += '--dry-run' }
    $raw = & $SandboxPy @pyArgs 2>&1
    try {
        $o = ($raw | ConvertFrom-Json)
        if ($DryRun) { Write-Log "预演：图库记录 $($o.rows) 条，可删文件 $($o.files) 个" }
        else { Write-Log "已清空图库：删除 $($o.rows) 条记录、$($o.deleted_files) 个图片文件" }
    } catch {
        Write-Log "清理图库失败：$raw"
    }
}

function Clear-ComfyRecords {
    if (-not (Test-Listening 8188)) { Write-Log 'ComfyUI 未运行：先启动再清生成记录'; return }
    try {
        Invoke-WebRequest -Uri "$ComfyUrl/history" -Method Post -ContentType 'application/json' -Body '{"clear":true}' -UseBasicParsing -TimeoutSec 10 | Out-Null
        Write-Log '已清空 ComfyUI 生成历史'
    } catch {
        Write-Log "生成历史清理失败：$($_.Exception.Message)"
    }
    try {
        Invoke-WebRequest -Uri "$ComfyUrl/queue" -Method Post -ContentType 'application/json' -Body '{"clear":true}' -UseBasicParsing -TimeoutSec 10 | Out-Null
        Write-Log '已清空任务队列'
    } catch {
        Write-Log "队列清理失败：$($_.Exception.Message)"
    }
    if (Test-Path -LiteralPath $ComfyTemp) {
        $n = 0
        Get-ChildItem -LiteralPath $ComfyTemp -File -ErrorAction SilentlyContinue | ForEach-Object {
            try { Remove-Item -LiteralPath $_.FullName -Force -ErrorAction Stop; $n++ } catch {}
        }
        Write-Log "已清理临时预览文件 $n 个（工作流与模型未动）"
    }
}

function Show-Status {
    $raw = & $SandboxPy (Join-Path $AppDir 'cleanup_tool.py') --dry-run 2>&1
    $rows = '未知'
    try { $rows = ($raw | ConvertFrom-Json).rows } catch {}
    Write-Log ("状态：ComfyUI=" + $(if (Test-Listening 8188) { '运行' } else { '停止' }) +
        "，门户=" + $(if (Test-Listening 8000) { '运行' } else { '停止' }) + "，图库 $rows 条")
    Show-Address | Out-Null
}

function Update-LanMemory {
    # 记住上次用的局域网 IP：换了网（笔记本插网线、换路由器）后，手机上存的旧地址会打不开，
    # 这里在拉起时比一次，变了就直说，省得主人以为服务挂了。
    $info = Get-LanInfo
    if (-not $info) { return }
    $file = Join-Path $AppDir '_last_lan.txt'
    $old = $null
    if (Test-Path -LiteralPath $file) { $old = (Get-Content -LiteralPath $file -Raw -Encoding UTF8).Trim() }
    if ($old -and $old -ne $info.Ip) {
        Write-Log "局域网 IP 已变化：$old → $($info.Ip)，手机请改用 http://$($info.Ip):8000"
    }
    [IO.File]::WriteAllText($file, $info.Ip, (New-Object Text.UTF8Encoding $false))
}

function Invoke-StartAll {
    # 并行拉起两个独立进程再分别等待就绪：门户 Python 导入仅 ~0.4s，无需排在 ComfyUI 后面干等
    $launchedA = Start-Comfy -NoWait
    $launchedB = Start-Portal -NoWait
    $a = $launchedA -and (Wait-Http "$ComfyUrl/system_stats" 180)
    if ($a) { Write-Log 'ComfyUI 已就绪' }
    $b = $launchedB -and (Wait-Http "$PortalUrl/api/mode" 60)
    if ($b) { Write-Log '门户后端已就绪' }
    if ($a -and $b) { Write-Log '全部就绪，手机与电脑都可直接使用' }
    Show-Address | Out-Null
    Update-LanMemory | Out-Null
    if ($b) { Test-LanReach | Out-Null }
}

function Update-MainBtn {
    $c8188 = Test-Listening 8188
    $c8000 = Test-Listening 8000
    if ($script:StatusPill) {
        if ($c8188 -and $c8000) {
            $script:StatusPill.StatusText = '服务运行中'
            $script:StatusPill.DotColor = [System.Drawing.Color]::FromArgb(111, 207, 151)
            $script:StatusPill.PillColor = [System.Drawing.Color]::FromArgb(28, 54, 42)
            $script:StatusPill.ForeColor = [System.Drawing.Color]::FromArgb(180, 236, 200)
        } elseif ($c8188 -or $c8000) {
            $script:StatusPill.StatusText = '部分运行'
            $script:StatusPill.DotColor = [System.Drawing.Color]::FromArgb(237, 198, 157)
            $script:StatusPill.PillColor = [System.Drawing.Color]::FromArgb(58, 46, 32)
            $script:StatusPill.ForeColor = [System.Drawing.Color]::FromArgb(237, 198, 157)
        } else {
            $script:StatusPill.StatusText = '未启动'
            $script:StatusPill.DotColor = [System.Drawing.Color]::FromArgb(130, 116, 128)
            $script:StatusPill.PillColor = [System.Drawing.Color]::FromArgb(36, 28, 39)
            $script:StatusPill.ForeColor = [System.Drawing.Color]::FromArgb(172, 156, 167)
        }
        $script:StatusPill.Invalidate()
    }
    if (-not $script:MainBtn) { return }
    if ($c8188 -or $c8000) {
        $script:MainBtn.Text = '停止服务'
        $script:MainBtn.UseGradient = $false
        $script:MainBtn.FillColor = [System.Drawing.Color]::FromArgb(200, 87, 103)
        $script:MainBtn.HoverColor = [System.Drawing.Color]::FromArgb(214, 101, 117)
        $script:MainBtn.PressColor = [System.Drawing.Color]::FromArgb(168, 68, 83)
        $script:MainBtn.ForeColor = [System.Drawing.Color]::FromArgb(255, 245, 247)
    } else {
        $script:MainBtn.Text = '一键启动'
        $script:MainBtn.UseGradient = $true
        $script:MainBtn.GradStart = [System.Drawing.Color]::FromArgb(231, 160, 181)
        $script:MainBtn.GradEnd = [System.Drawing.Color]::FromArgb(237, 198, 157)
        $script:MainBtn.ForeColor = [System.Drawing.Color]::FromArgb(43, 20, 32)
    }
    $script:MainBtn.Invalidate()
}

function Initialize-ZxGuiClasses {
    if (-not ('ZxRoundButton' -as [type])) {
        Add-Type -AssemblyName System.Windows.Forms
        Add-Type -AssemblyName System.Drawing
        $zxRefs = [System.AppDomain]::CurrentDomain.GetAssemblies() | Where-Object { -not $_.IsDynamic -and $_.Location } | ForEach-Object { $_.Location }
        Add-Type -ReferencedAssemblies $zxRefs -TypeDefinition @'
using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Windows.Forms;

public class ZxRoundPanel : Panel {
    public string CenterText { get; set; }
    public int CornerRadius { get; set; }
    public Color FillColor { get; set; }
    public Color BorderColor { get; set; }
    public ZxRoundPanel() {
        this.SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer, true);
        this.CornerRadius = 16;
        this.FillColor = Color.FromArgb(25, 20, 28);
        this.BorderColor = Color.FromArgb(32, 244, 215, 228);
        this.BackColor = Color.FromArgb(16, 12, 18);
    }
    private GraphicsPath MakePath(Rectangle r, int rad) {
        int d = rad * 2;
        if (d > r.Width) d = r.Width;
        if (d > r.Height) d = r.Height;
        GraphicsPath p = new GraphicsPath();
        if (d <= 0) { p.AddRectangle(r); p.CloseFigure(); return p; }
        p.AddArc(r.X, r.Y, d, d, 180, 90);
        p.AddArc(r.Right - d - 1, r.Y, d, d, 270, 90);
        p.AddArc(r.Right - d - 1, r.Bottom - d - 1, d, d, 0, 90);
        p.AddArc(r.X, r.Bottom - d - 1, d, d, 90, 90);
        p.CloseFigure();
        return p;
    }
    protected override void OnPaint(PaintEventArgs e) {
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        Rectangle rect = new Rectangle(0, 0, this.Width - 1, this.Height - 1);
        using (GraphicsPath gp = MakePath(rect, this.CornerRadius)) {
            using (SolidBrush b = new SolidBrush(this.FillColor)) { e.Graphics.FillPath(b, gp); }
            if (this.BorderColor.A > 0) { using (Pen pen = new Pen(this.BorderColor, 1f)) { e.Graphics.DrawPath(pen, gp); } }
            if (!string.IsNullOrEmpty(this.CenterText)) {
                TextRenderer.DrawText(e.Graphics, this.CenterText, this.Font, new Rectangle(0, 0, this.Width, this.Height), this.ForeColor, TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix);
            }
        }
    }
}

public class ZxRoundButton : Button {
    public int CornerRadius { get; set; }
    public Color FillColor { get; set; }
    public Color HoverColor { get; set; }
    public Color PressColor { get; set; }
    public Color GradStart { get; set; }
    public Color GradEnd { get; set; }
    public Color BorderColor { get; set; }
    public bool UseGradient { get; set; }
    private bool _hover = false;
    private bool _press = false;
    public ZxRoundButton() {
        this.SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer, true);
        this.FlatStyle = FlatStyle.Flat;
        this.FlatAppearance.BorderSize = 0;
        this.Cursor = Cursors.Hand;
        this.CornerRadius = 13;
        this.FillColor = Color.FromArgb(36, 28, 39);
        this.HoverColor = Color.FromArgb(48, 38, 52);
        this.PressColor = Color.FromArgb(28, 21, 31);
        this.GradStart = Color.FromArgb(231, 160, 181);
        this.GradEnd = Color.FromArgb(237, 198, 157);
        this.BorderColor = Color.FromArgb(40, 244, 215, 228);
        this.ForeColor = Color.FromArgb(248, 241, 244);
        this.UseGradient = false;
    }
    protected override void OnMouseEnter(EventArgs e) { _hover = true; this.Invalidate(); base.OnMouseEnter(e); }
    protected override void OnMouseLeave(EventArgs e) { _hover = false; _press = false; this.Invalidate(); base.OnMouseLeave(e); }
    protected override void OnMouseDown(MouseEventArgs e) { if (e.Button == MouseButtons.Left) { _press = true; this.Invalidate(); } base.OnMouseDown(e); }
    protected override void OnMouseUp(MouseEventArgs e) { _press = false; this.Invalidate(); base.OnMouseUp(e); }
    private GraphicsPath MakePath(Rectangle r, int rad) {
        int d = rad * 2;
        if (d > r.Width) d = r.Width;
        if (d > r.Height) d = r.Height;
        GraphicsPath p = new GraphicsPath();
        p.AddArc(r.X, r.Y, d, d, 180, 90);
        p.AddArc(r.Right - d - 1, r.Y, d, d, 270, 90);
        p.AddArc(r.Right - d - 1, r.Bottom - d - 1, d, d, 0, 90);
        p.AddArc(r.X, r.Bottom - d - 1, d, d, 90, 90);
        p.CloseFigure();
        return p;
    }
    protected override void OnPaint(PaintEventArgs e) {
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        Rectangle rect = new Rectangle(0, 0, this.Width - 1, this.Height - 1);
        Color bg = _press ? this.PressColor : (_hover ? this.HoverColor : this.FillColor);
        Color fg = this.ForeColor;
        using (GraphicsPath gp = MakePath(rect, this.CornerRadius)) {
            if (!this.Enabled) {
                using (SolidBrush b = new SolidBrush(Color.FromArgb(32, 26, 35))) { e.Graphics.FillPath(b, gp); }
                fg = Color.FromArgb(130, 118, 128);
            } else if (this.UseGradient) {
                Color s = _press ? Color.FromArgb(205, 136, 158) : (_hover ? Color.FromArgb(242, 182, 200) : this.GradStart);
                Color t = _press ? Color.FromArgb(214, 175, 134) : (_hover ? Color.FromArgb(246, 214, 180) : this.GradEnd);
                using (LinearGradientBrush lb = new LinearGradientBrush(new Rectangle(0, 0, this.Width, this.Height), s, t, 35f)) { e.Graphics.FillPath(lb, gp); }
            } else {
                using (SolidBrush b = new SolidBrush(bg)) { e.Graphics.FillPath(b, gp); }
            }
            if (!this.UseGradient && this.BorderColor.A > 0 && this.Enabled) { using (Pen pen = new Pen(this.BorderColor, 1f)) { e.Graphics.DrawPath(pen, gp); } }
        }
        TextRenderer.DrawText(e.Graphics, this.Text, this.Font, new Rectangle(0, 0, this.Width, this.Height), fg, TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix);
    }
}

public class ZxStatusPill : Control {
    public string StatusText { get; set; }
    public Color DotColor { get; set; }
    public Color PillColor { get; set; }
    public ZxStatusPill() {
        this.SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer, true);
        this.StatusText = "未启动";
        this.DotColor = Color.FromArgb(130, 116, 128);
        this.PillColor = Color.FromArgb(36, 28, 39);
        this.ForeColor = Color.FromArgb(172, 156, 167);
        this.Font = new Font("Microsoft YaHei UI", 9f, FontStyle.Bold);
    }
    protected override void OnPaint(PaintEventArgs e) {
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        int rad = (this.Height - 1) / 2;
        Rectangle r = new Rectangle(0, 0, this.Width - 1, this.Height - 1);
        GraphicsPath gp = new GraphicsPath();
        gp.AddArc(r.X, r.Y, rad * 2, rad * 2, 180, 90);
        gp.AddArc(r.Right - rad * 2 - 1, r.Y, rad * 2, rad * 2, 270, 90);
        gp.AddArc(r.Right - rad * 2 - 1, r.Bottom - rad * 2 - 1, rad * 2, rad * 2, 0, 90);
        gp.AddArc(r.X, r.Bottom - rad * 2 - 1, rad * 2, rad * 2, 90, 90);
        gp.CloseFigure();
        using (SolidBrush b = new SolidBrush(this.PillColor)) { e.Graphics.FillPath(b, gp); }
        using (SolidBrush db = new SolidBrush(this.DotColor)) { int ds = 8; int dy = (this.Height - ds) / 2; e.Graphics.FillEllipse(db, 14, dy, ds, ds); }
        gp.Dispose();
        TextRenderer.DrawText(e.Graphics, this.StatusText, this.Font, new Rectangle(28, 0, this.Width - 30, this.Height), this.ForeColor, TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix);
    }
}
'@
    }
}

function New-LauncherForm {
    Initialize-ZxGuiClasses
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing

    $cBg      = [System.Drawing.Color]::FromArgb(16, 12, 18)
    $cSurface = [System.Drawing.Color]::FromArgb(25, 20, 28)
    $cText    = [System.Drawing.Color]::FromArgb(248, 241, 244)
    $cText2   = [System.Drawing.Color]::FromArgb(172, 156, 167)
    $cRose    = [System.Drawing.Color]::FromArgb(231, 160, 181)
    $cChamp   = [System.Drawing.Color]::FromArgb(237, 198, 157)
    $fMain    = New-Object System.Drawing.Font('Microsoft YaHei UI', 9)

    $form = New-Object System.Windows.Forms.Form
    $form.Text = '造相 · 本地刷图台'
    $form.ClientSize = New-Object System.Drawing.Size(664, 592)
    $form.StartPosition = 'CenterScreen'
    $form.BackColor = $cBg
    $form.ForeColor = $cText
    $form.Font = $fMain
    $form.FormBorderStyle = 'FixedDialog'
    $form.MaximizeBox = $false
    $form.AutoScaleMode = [System.Windows.Forms.AutoScaleMode]::None

    $logo = New-Object ZxRoundPanel
    $logo.SetBounds(24, 24, 52, 52)
    $logo.CornerRadius = 14
    $logo.FillColor = $cRose
    $logo.BorderColor = [System.Drawing.Color]::Empty
    $logo.ForeColor = [System.Drawing.Color]::FromArgb(58, 24, 40)
    $logo.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 20, [System.Drawing.FontStyle]::Bold)
    $logo.CenterText = '造'
    $form.Controls.Add($logo)

    $title = New-Object System.Windows.Forms.Label
    $title.Text = '造相 · 本地刷图台'
    $title.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 16, [System.Drawing.FontStyle]::Bold)
    $title.ForeColor = $cText
    $title.BackColor = $cBg
    $title.SetBounds(90, 22, 380, 34)
    $form.Controls.Add($title)

    $sub = New-Object System.Windows.Forms.Label
    $sub.Text = 'MOSS-Image · H3-Image 本地创作工坊'
    $sub.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 9)
    $sub.ForeColor = $cText2
    $sub.BackColor = $cBg
    $sub.SetBounds(92, 56, 410, 22)
    $form.Controls.Add($sub)

    $script:StatusPill = New-Object ZxStatusPill
    $script:StatusPill.SetBounds(508, 34, 132, 32)
    $form.Controls.Add($script:StatusPill)

    $ctrlCard = New-Object ZxRoundPanel
    $ctrlCard.SetBounds(24, 102, 616, 170)
    $ctrlCard.CornerRadius = 18
    $ctrlCard.FillColor = $cSurface
    $form.Controls.Add($ctrlCard)

    $lblCtrl = New-Object System.Windows.Forms.Label
    $lblCtrl.Text = '服务控制'
    $lblCtrl.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 10, [System.Drawing.FontStyle]::Bold)
    $lblCtrl.ForeColor = $cChamp
    $lblCtrl.BackColor = $cSurface
    $lblCtrl.SetBounds(18, 12, 92, 24)
    $ctrlCard.Controls.Add($lblCtrl)

    $lblHint = New-Object System.Windows.Forms.Label
    $lblHint.Text = '并行拉起双服务 · 保留模型缓存切换更快'
    $lblHint.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 8)
    $lblHint.ForeColor = $cText2
    $lblHint.BackColor = $cSurface
    $lblHint.SetBounds(112, 14, 400, 20)
    $ctrlCard.Controls.Add($lblHint)

    $script:MainBtn = New-Object ZxRoundButton
    $script:MainBtn.SetBounds(18, 42, 272, 54)
    $script:MainBtn.UseGradient = $true
    $script:MainBtn.Text = '一键启动'
    $script:MainBtn.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 11.5, [System.Drawing.FontStyle]::Bold)
    $ctrlCard.Controls.Add($script:MainBtn)

    $btnGallery = New-Object ZxRoundButton
    $btnGallery.SetBounds(304, 42, 142, 54)
    $btnGallery.Text = '清理图库'
    $btnGallery.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 10.5, [System.Drawing.FontStyle]::Bold)
    $btnGallery.UseGradient = $false
    $ctrlCard.Controls.Add($btnGallery)

    $btnRecords = New-Object ZxRoundButton
    $btnRecords.SetBounds(458, 42, 140, 54)
    $btnRecords.Text = '清理生成记录'
    $btnRecords.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 9, [System.Drawing.FontStyle]::Bold)
    $btnRecords.UseGradient = $false
    $ctrlCard.Controls.Add($btnRecords)

    $script:StatusLabel = New-Object System.Windows.Forms.Label
    $script:StatusLabel.Text = '正在读取地址…'
    $script:StatusLabel.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 9)
    $script:StatusLabel.ForeColor = $cText2
    $script:StatusLabel.BackColor = $cSurface
    $script:StatusLabel.SetBounds(18, 106, 456, 52)
    $ctrlCard.Controls.Add($script:StatusLabel)

    $btnCopy = New-Object ZxRoundButton
    $btnCopy.SetBounds(486, 114, 112, 32)
    $btnCopy.Text = '复制手机地址'
    $btnCopy.CornerRadius = 9
    $btnCopy.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 8)
    $btnCopy.UseGradient = $false
    $ctrlCard.Controls.Add($btnCopy)

    $logCard = New-Object ZxRoundPanel
    $logCard.SetBounds(24, 288, 616, 280)
    $logCard.CornerRadius = 18
    $logCard.FillColor = $cSurface
    $form.Controls.Add($logCard)

    $lblLog = New-Object System.Windows.Forms.Label
    $lblLog.Text = '运行日志'
    $lblLog.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 10, [System.Drawing.FontStyle]::Bold)
    $lblLog.ForeColor = $cChamp
    $lblLog.BackColor = $cSurface
    $lblLog.SetBounds(18, 12, 120, 24)
    $logCard.Controls.Add($lblLog)

    $btnClearLog = New-Object ZxRoundButton
    $btnClearLog.SetBounds(508, 10, 90, 26)
    $btnClearLog.Text = '清空显示'
    $btnClearLog.CornerRadius = 8
    $btnClearLog.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 8)
    $btnClearLog.UseGradient = $false
    $logCard.Controls.Add($btnClearLog)

    $script:LogBox = New-Object System.Windows.Forms.RichTextBox
    $script:LogBox.SetBounds(16, 42, 584, 224)
    $script:LogBox.BackColor = $cBg
    $script:LogBox.ForeColor = [System.Drawing.Color]::FromArgb(216, 203, 212)
    $script:LogBox.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 9)
    $script:LogBox.BorderStyle = [System.Windows.Forms.BorderStyle]::None
    $script:LogBox.ReadOnly = $true
    $logCard.Controls.Add($script:LogBox)

    $script:Busy = $false
    $script:MainBtn.Add_Click({
        if ($script:Busy) { return }
        try {
            $script:Busy = $true
            if ((Test-Listening 8188) -or (Test-Listening 8000)) { Stop-All } else { Invoke-StartAll }
        } finally {
            $script:Busy = $false
            Update-MainBtn
        }
    })
    $btnGallery.Add_Click({
        $r = [System.Windows.Forms.MessageBox]::Show('清空图库：删除全部记录与对应图片文件，不可恢复。继续？', '确认清理图库', 'YesNo', 'Warning')
        if ($r -eq 'Yes') { Clear-Gallery $false }
    })
    $btnRecords.Add_Click({
        $r = [System.Windows.Forms.MessageBox]::Show('清空 ComfyUI 历史、队列与临时预览（不动工作流与模型）。继续？', '确认清理生成记录', 'YesNo', 'Warning')
        if ($r -eq 'Yes') { Clear-ComfyRecords }
    })
    $btnCopy.Add_Click({
        $m = $script:MobileUrl
        if (-not $m) { $ip = Get-LanIp; if ($ip) { $m = "http://${ip}:8000" } }
        if ($m) {
            [System.Windows.Forms.Clipboard]::SetText($m)
            Write-Log "已复制手机访问地址：$m"
        } else {
            Write-Log '未获取到局域网地址，暂无法复制'
        }
    })
    $btnClearLog.Add_Click({
        $script:LogBox.Clear()
    })

    Update-MainBtn
    Write-Log '面板就绪：ComfyUI 与门户可一键并行启动 / 停止。'
    Show-Address | Out-Null
    return $form
}

# ===== CLI =====
switch ($Action) {
    'start' { Invoke-StartAll }
    'stop' { Stop-All }
    'status' { Show-Status }
    'clean-gallery' { Clear-Gallery $false }
    'clean-gallery-dry' { Clear-Gallery $true }
    'clean-history' { Clear-ComfyRecords }
    'gui' {
        $form = New-LauncherForm
        [void]$form.ShowDialog()
    }
}
