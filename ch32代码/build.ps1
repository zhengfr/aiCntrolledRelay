# Build CH32X033 APP / BOOT firmware
#   Usage:
#     powershell -ExecutionPolicy Bypass -File build.ps1
#     powershell -ExecutionPolicy Bypass -File build.ps1 -Target boot
#
#   Flash layout:
#     BOOT   0x0000 ~ 0x1FFF   8KB
#     APP    0x2000 ~ 0xEFFF  52KB
#     META_A 0xF000
#     META_B 0xF400
#
#   Outputs:
#     obj/app/app.hex   app.bin
#     obj/boot/boot.hex boot.bin
#     obj/firmware.hex / firmware.bin  merged (one-shot flash)
param(
    [ValidateSet("all", "app", "boot")]
    [string]$Target = "all"
)

$ErrorActionPreference = "Stop"

$root = $PSScriptRoot
Set-Location $root

$bin = "D:\MounRiver\MounRiver_Studio2\resources\app\resources\win32\components\WCH\Toolchain\RISC-V Embedded GCC\bin"
$gcc     = Join-Path $bin "riscv-none-embed-gcc.exe"
$objcopy = Join-Path $bin "riscv-none-embed-objcopy.exe"
$size    = Join-Path $bin "riscv-none-embed-size.exe"

if (-not (Test-Path $gcc)) { throw "Toolchain not found: $gcc" }

$userDir = "code/app/User"
$bootDir = "code/BOOT"

$incs = @(
    "-I", $userDir, "-I", $bootDir,
    "-I", "SRC/Debug", "-I", "SRC/Core",
    "-I", "SRC/Peripheral/inc"
)

$baseFlags = @(
    "-march=rv32ec", "-mabi=ilp32e", "-msmall-data-limit=8", "-mno-save-restore",
    "-Os", "-fmessage-length=0", "-fsigned-char",
    "-ffunction-sections", "-fdata-sections",
    "-fno-unwind-tables", "-fno-asynchronous-unwind-tables",
    "-fno-stack-protector",
    "-Wall", "-Wunused", "-Wuninitialized",
    "-DCH32X035"
) + $incs

$commonSrc = @()
$commonSrc += (Resolve-Path "SRC/Debug/debug.c").Path
$commonSrc += (Resolve-Path "SRC/Core/core_riscv.c").Path
$commonSrc += Get-ChildItem "SRC/Peripheral/src" -Filter *.c | ForEach-Object { $_.FullName }
$commonSrc += (Resolve-Path "SRC/Startup/startup_ch32x035.S").Path

$appSrc = @()
$appSrc += (Resolve-Path "$userDir/main.c").Path
$appSrc += (Resolve-Path "$userDir/relay.c").Path
$appSrc += (Resolve-Path "$userDir/ain.c").Path
$appSrc += (Resolve-Path "$userDir/protocol.c").Path
$appSrc += (Resolve-Path "$userDir/ch32x035_it.c").Path
$appSrc += (Resolve-Path "$userDir/usb_desc.c").Path
$appSrc += (Resolve-Path "$userDir/usb_bulk.c").Path
$appSrc += (Resolve-Path "$userDir/ch32x035_usbfs_device.c").Path
$appSrc += (Resolve-Path "$userDir/boot_meta.c").Path
$appSrc += (Resolve-Path "$userDir/system_ch32x035.c").Path

$bootSrc = @()
$bootSrc += (Resolve-Path "$userDir/usb_desc.c").Path
$bootSrc += (Resolve-Path "$userDir/usb_bulk.c").Path
$bootSrc += (Resolve-Path "$userDir/ch32x035_usbfs_device.c").Path
$bootSrc += (Resolve-Path "$userDir/boot_meta.c").Path
$bootSrc += (Resolve-Path "$userDir/system_ch32x035.c").Path
$bootSrc += (Resolve-Path "$bootDir/boot_main.c").Path

function Build-Firmware {
    param(
        [string]$Name,
        [string[]]$Sources,
        [string]$LinkerScript,
        [string[]]$ExtraFlags
    )

    $out = "obj/$Name"
    if (Test-Path $out) { Remove-Item $out -Recurse -Force }
    New-Item -ItemType Directory -Path $out | Out-Null

    $cflags = $baseFlags + $ExtraFlags
    $objs = @()

    foreach ($s in ($Sources + $commonSrc)) {
        $baseName = [System.IO.Path]::GetFileNameWithoutExtension($s)
        $o = Join-Path $out ($baseName + ".o")
        if ($s.EndsWith(".S")) {
            & $gcc @cflags -x assembler-with-cpp -c $s -o $o
        } else {
            & $gcc @cflags -c $s -o $o
        }
        if ($LASTEXITCODE -ne 0) { throw "[$Name] compile failed: $s" }
        $objs += $o
    }

    $elf = Join-Path $out "$Name.elf"
    $ldflags = @(
        "-march=rv32ec", "-mabi=ilp32e", "-msmall-data-limit=8", "-mno-save-restore", "-Os",
        "-nostartfiles", "-Wl,--gc-sections",
        "-T", $LinkerScript,
        "--specs=nano.specs", "--specs=nosys.specs"
    )
    & $gcc @ldflags @objs -o $elf -lc -lgcc -lnosys
    if ($LASTEXITCODE -ne 0) { throw "[$Name] link failed" }

    & $objcopy -O ihex $elf (Join-Path $out "$Name.hex")
    & $objcopy -O binary $elf (Join-Path $out "$Name.bin")
    if ($LASTEXITCODE -ne 0) { throw "[$Name] objcopy failed" }

    Write-Host ""
    Write-Host "==== $Name ===="
    & $size $elf
    Write-Host "HEX : $out/$Name.hex"
    Write-Host "BIN : $out/$Name.bin"
}

if ($Target -eq "all" -or $Target -eq "app") {
    Build-Firmware -Name "app" -Sources $appSrc `
        -LinkerScript "SRC/Ld/Link_app.ld" -ExtraFlags @()
}

if ($Target -eq "all" -or $Target -eq "boot") {
    Build-Firmware -Name "boot" -Sources $bootSrc `
        -LinkerScript "SRC/Ld/Link_boot.ld" -ExtraFlags @("-DBOOT_BUILD")
}

# Merge BOOT(0x0000) + APP(0x2000) into firmware.hex / firmware.bin
$bootHex = "obj/boot/boot.hex"
$appHex  = "obj/app/app.hex"
if (($Target -eq "all") -and (Test-Path $bootHex) -and (Test-Path $appHex)) {
    $outHex = "obj/firmware.hex"
    $merged = New-Object System.Collections.Generic.List[string]
    foreach ($file in @($bootHex, $appHex)) {
        foreach ($line in Get-Content $file) {
            $line = $line.Trim()
            if ($line -eq "") { continue }
            if ($line -match "^:00000001FF") { continue }
            $merged.Add($line)
        }
    }
    $merged.Add(":00000001FF")
    Set-Content -Path $outHex -Value $merged -Encoding ASCII

    Write-Host ""
    Write-Host "==== Merged (BOOT 0x0000 + APP 0x2000) ===="
    Write-Host "HEX : $outHex"

    $bootBin = "obj/boot/boot.bin"
    $appBin  = "obj/app/app.bin"
    $outBin  = "obj/firmware.bin"
    if ((Test-Path $bootBin) -and (Test-Path $appBin)) {
        $bb = [System.IO.File]::ReadAllBytes((Resolve-Path $bootBin))
        $ab = [System.IO.File]::ReadAllBytes((Resolve-Path $appBin))
        $pad = 0x2000 - $bb.Length
        if ($pad -lt 0) { throw "BOOT exceeds 8KB: $($bb.Length) bytes" }
        $all = New-Object byte[] ($bb.Length + $pad + $ab.Length)
        [Array]::Copy($bb, 0, $all, 0, $bb.Length)
        for ($i = 0; $i -lt $pad; $i++) { $all[$bb.Length + $i] = 0xFF }
        [Array]::Copy($ab, 0, $all, $bb.Length + $pad, $ab.Length)
        [System.IO.File]::WriteAllBytes((Join-Path $root $outBin), $all)
        Write-Host "BIN : $outBin  (start at 0x0000)"
    }
}
