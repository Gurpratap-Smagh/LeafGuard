param(
    [string]$Port = "COM5",
    [int]$Baud = 115200,
    [int]$Seconds = 8
)

Write-Host "=== Zigbee-via-ESP32 Hub Test ($Port @ $Baud) ===" -ForegroundColor Cyan
Write-Host "Architecture: Zone 1 XBee --(RF)--> Coordinator XBee --(UART2 RX16/TX17)--> ESP32 Hub ($Port)"

$sp = New-Object System.IO.Ports.SerialPort $Port, $Baud, "None", 8, "One"
$sp.ReadTimeout = 300
$sp.DtrEnable = $false
$sp.RtsEnable = $false

$apiReplies = 0
$z1Frames = 0
$z2Frames = 0
$chkErrors = 0

try {
    $sp.Open()
    Start-Sleep -Milliseconds 200
    $sp.DiscardInBuffer()

    # Trigger live XBee AT probe inside Hub_Gateway_ESP32 without rebooting the Hub
    $sp.Write("x")
    Write-Host "Sent 'x' probe to Hub ESP32. Listening for $Seconds seconds..." -ForegroundColor Yellow

    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $line = $sp.ReadLine().Trim()
            if ($line.Length -gt 0) {
                Write-Host "  $line"
                if ($line -match "XBEE API 0x88") { $apiReplies++ }
                elseif ($line -match "RX 0x92 AD0") { $z1Frames++ }
                elseif ($line -match "home/zone2/telemetry") { $z2Frames++ }
                elseif ($line -match "checksum error") { $chkErrors++ }
            }
        } catch [System.TimeoutException] {
            # keep polling until deadline
        }
    }
} finally {
    if ($sp.IsOpen) { $sp.Close() }
}

Write-Host "`n=== SUMMARY ===" -ForegroundColor Cyan
Write-Host "Coordinator XBee UART2 (0x88 replies) : $apiReplies"
Write-Host "Zone 1 Plant RF (0x92 AD0 frames)     : $z1Frames"
Write-Host "Zone 2 HVAC Local MQTT packets        : $z2Frames"
Write-Host "XBee UART2 checksum errors            : $chkErrors"

if ($apiReplies -gt 0) {
    Write-Host "COORDINATOR XBEE LINK: PASS (ESP32 <-> XBee UART2 is working)" -ForegroundColor Green
} else {
    Write-Host "COORDINATOR XBEE LINK: FAIL (No 0x88 reply on UART2 RX=16/TX=17 @ 9600)" -ForegroundColor Red
    Write-Host "  Check: XBee 3.3V/GND, DOUT->GPIO16, DIN->GPIO17, loopback jumper removed, and AP=1." -ForegroundColor DarkYellow
}
if ($z1Frames -gt 0) {
    Write-Host "ZONE 1 WIRELESS RF   : PASS ($z1Frames AD0 packets received)" -ForegroundColor Green
} else {
    Write-Host "ZONE 1 WIRELESS RF   : NONE (Zone 1 XBee not sending 0x92 right now)" -ForegroundColor DarkYellow
}
