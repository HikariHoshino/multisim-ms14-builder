# 常驻的 Multisim 会话：启动一次 Multisim，之后从标准输入逐行读命令（字段用制表符分隔），每条命令的输出以 @@END 结尾，
# 出错时先输出 @@ERR 加原因。由 msrun.Session 驱动，一次检查多个电路时只启动一次 Multisim。
#   netlist <ms14>                         输出 Multisim 网表文本
#   deck <ms14> <命令文件> <日志>           对电路跑一小段原生仿真，再执行命令文件（listing expand），把 Multisim 自己生成的完整网表写进日志
#   sim <命令文件> <日志> <结果文件>        在空电路里执行命令文件（source 网表 + tran），等结果文件写完
#   quit                                   断开并退出
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
$app = New-Object -ComObject MultisimInterface.MultisimApp
$app.Connect()
function Say($s) { [Console]::Out.WriteLine($s); [Console]::Out.Flush() }
function WaitLog($c, $log, $mark, $limit) {
    # 命令行是异步执行的：等日志里出现结束标记，或仿真报错、取消
    $t = 0
    while ($t -lt $limit) {
        Start-Sleep -Milliseconds 200; $t += 0.2
        $l = Get-Content $log -Raw -ErrorAction SilentlyContinue
        if ($l -and ($l -match "(?m)^$mark\s*$")) { return "done" }
        if ($l -and ($l -match "canceled|Invalid circuit")) { return "error" }
    }
    return "timeout"
}
Say "@@READY"
while ($true) {
    $line = [Console]::In.ReadLine()
    if ($line -eq $null -or $line -eq "quit") { break }
    $a = $line.Split("`t")
    try {
        if ($a[0] -eq "netlist") {
            $c = $app.OpenFile($a[1])
            Say ([string]$c.ReportNetlist($false, 0, $null))
        } elseif ($a[0] -eq "deck") {
            $c = $app.OpenFile($a[1])
            $c.RunSimulation([double]$a[4], $false)
            $t = 0
            while ($t -lt 600 -and $c.SimulationState -ne 0) { Start-Sleep -Milliseconds 100; $t++ }
            $c.DoCommandLine($a[2], $a[3])
            Say ("state " + (WaitLog $c $a[3] "deck-done" 60) + " " + $c.LastErrorMessage)
        } elseif ($a[0] -eq "sim") {
            $c = $app.NewFile()
            $c.DoCommandLine($a[1], $a[2])
            Say ("state " + (WaitLog $c $a[2] "sim-done" ([double]$a[4])) + " " + $c.LastErrorMessage)
        } else {
            Say "@@ERR unknown command $($a[0])"
        }
    } catch {
        Say ("@@ERR " + $_.Exception.Message + " " + $app.LastErrorMessage)
    }
    Say "@@END"
}
$app.Disconnect()
