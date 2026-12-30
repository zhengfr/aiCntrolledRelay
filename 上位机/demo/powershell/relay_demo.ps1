# PowerShell 5.1+ 示例：通过 HTTP API 使用设备
#
# 先启动上位机：python app.py  或  python -m usbrelay serve
# 运行：powershell -ExecutionPolicy Bypass -File relay_demo.ps1
#       powershell -ExecutionPolicy Bypass -File relay_demo.ps1 http://127.0.0.1:8765
param([string]$Base = "http://127.0.0.1:8765")

$ErrorActionPreference = "Stop"
$Base = $Base.TrimEnd("/")

function Invoke-Api {
    param(
        [Parameter(Mandatory = $true)][string]$Method,
        [Parameter(Mandatory = $true)][string]$Path,
        $Body
    )
    $params = @{
        Uri         = "$Base$Path"
        Method      = $Method
        ContentType = "application/json"
        TimeoutSec  = 20
    }
    if ($null -ne $Body) { $params.Body = ($Body | ConvertTo-Json -Compress) }
    Invoke-RestMethod @params
}

# 1. 健康检查 + 设备信息
$health = Invoke-Api -Method GET -Path "/api/health"
Write-Host "API 版本: $($health.api_version)"

$device = (Invoke-Api -Method GET -Path "/api/device").device
if (-not $device.connected) { throw "设备未连接: $($device.error)" }
Write-Host "设备：$($device.product)  序列号=$($device.serial)  模式=$($device.mode)  固件=$($device.info.firmware)"

# 2. 读取 8 路通道状态
(Invoke-Api -Method GET -Path "/api/channels").channels | ForEach-Object {
    $state = if ($_.state) { "导通" } else { "断开" }
    $active = if ($_.active) { " 定时中" } else { "" }
    Write-Host ("  通道{0} {1}({2}) {3}{4}" -f $_.channel, $_.net, $_.pin, $state, $active)
}

# 3. 单路通断
Invoke-Api -Method POST -Path "/api/channels/1/on" | Out-Null
Start-Sleep -Milliseconds 400
Invoke-Api -Method POST -Path "/api/channels/1/off" | Out-Null
Write-Host "通道1 导通 400ms 后已断开"

# 4. 脉冲：导通 300ms 自动断开
Invoke-Api -Method POST -Path "/api/channels/2/pulse" -Body @{ on_ms = 300 } | Out-Null
Write-Host "通道2 已发出 300ms 脉冲"

# 5. 定时循环：通 500ms / 断 500ms，2 次
Invoke-Api -Method PUT -Path "/api/channels/3/schedule" -Body @{
    on_ms = 500; off_ms = 500; repeat = 2; start_on = $true
} | Out-Null
Write-Host "通道3 定时启动，等待 2 秒…"
Start-Sleep -Seconds 2
Invoke-Api -Method DELETE -Path "/api/channels/3/schedule" | Out-Null

# 6. 全开 / 全关
Invoke-Api -Method POST -Path "/api/all" -Body @{ state = "on" } | Out-Null
Start-Sleep -Milliseconds 300
Invoke-Api -Method POST -Path "/api/all" -Body @{ state = "off" } | Out-Null
Write-Host "全部通道已复位"

# 7. AIN 引脚
$ain = Invoke-Api -Method GET -Path "/api/ain"
Write-Host "AIN $($ain.info.count) 路 / $($ain.info.adc_bits) 位 / 参考 $($ain.info.vref_mv)mV"
$ain.pins | ForEach-Object {
    Write-Host ("  {0}({1}) 模式={2} 电平={3} {4}mV" -f $_.net, $_.pin, $_.mode, $_.level, $_.mv)
}

# 8. 电压表（min / max / avg / 纹波）
(Invoke-Api -Method GET -Path "/api/ain/volt?mask=255&samples=8").values | ForEach-Object {
    Write-Host ("  电压表 {0}: {1}mV ({2}~{3}mV, 纹波 {4}mV)" -f `
        $_.net, $_.avg_mv, $_.min_mv, $_.max_mv, $_.ripple_mv)
}

# 9. 逻辑分析仪：1kHz 采 64 点
$logic = Invoke-Api -Method POST -Path "/api/logic/capture" -Body @{ rate_hz = 1000; length = 64 }
Write-Host ("逻辑分析仪 {0} 点 @ {1}Hz，上升沿={2}" -f `
    $logic.count, $logic.rate_hz, ($logic.rising_edges -join ","))

# 10. 串口
Invoke-Api -Method POST -Path "/api/uart/config" -Body @{ baud = 115200 } | Out-Null
Invoke-Api -Method POST -Path "/api/uart/tx" -Body @{ text = "Hello from PowerShell" } | Out-Null
$rx = Invoke-Api -Method GET -Path "/api/uart/rx?max=56"
Write-Host "串口收到: $(if ($rx.rx) { $rx.rx } else { '（空）' })"

Write-Host "`n完成，接口文档: $Base/docs"
