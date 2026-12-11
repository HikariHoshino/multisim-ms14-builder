# 用法：msapi.ps1 <输入.ms14> <输出.ms14> <替换表.txt>
# 替换表每行：占位名|section|组|系列|型号，例如 P1||TTL|74LS|74LS153N
# 或 VAL|元件名|数值：设定电阻、电容、电感等的取值（数值不带单位，如 2200、1e-6）；元件名是替换前的占位名时自动换成替换后的名字。
# 结束时只关掉本脚本启动的 Multisim 进程，不碰用户自己开着的窗口。
$before = @(Get-Process multisim -ErrorAction SilentlyContinue | ForEach-Object { $_.Id })
$app = New-Object -ComObject MultisimInterface.MultisimApp
$app.Connect()
# 可选第 4 个参数：接口连上后写出这个文件，通知调用方去认领本脚本的 Multisim 进程；此时进程由调用方清理（并行运行时用）
if ($args.Length -gt 3) { Set-Content -Path $args[3] -Value "ready" }
$c = $app.OpenFile($args[0])
$renamed = @{}
foreach ($line in Get-Content $args[2]) {
    if (-not $line.Trim()) { continue }
    $f = $line.Split('|')
    if ($f[0] -eq "VAL") {
        $n = $f[1]; if ($renamed.ContainsKey($n)) { $n = $renamed[$n] }
        try { $c.RLCValue($n) = [double]$f[2]; $v = $c.RLCValue($n); "VAL $($f[1]) -> $v" } catch { "VAL $($f[1]) ERR $($c.LastErrorMessage)" }
        continue
    }
    $r = $c.ReplaceComponent($f[0], $f[1], 0, $f[2], $f[3], $f[4], "")
    $renamed[$f[0]] = "$r"
    "$($f[0]) -> $r"
}
$c.SaveAs($args[1])
$names = $c.EnumComponents(0)
$names
$app.Disconnect()
# 仿真服务进程（/SimServer）会在主进程退出前后才冒出来，隔两秒再查两轮，免得留下孤儿进程
if ($args.Length -le 3) { foreach ($i in 1..3) { Get-Process multisim -ErrorAction SilentlyContinue | Where-Object { $before -notcontains $_.Id } | Stop-Process -Force; Start-Sleep 2 } }
