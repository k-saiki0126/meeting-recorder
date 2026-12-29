# Turns off the Windows event sounds (the "No Sounds" scheme) for the current user.
# The previous settings are saved next to this script the first time it runs. To put them back:
#   reg import "<this folder>\system-sounds-backup.reg"
$backup = Join-Path $PSScriptRoot "system-sounds-backup.reg"
if (-not (Test-Path $backup)) {
    reg export "HKCU\AppEvents\Schemes" $backup /y | Out-Null
    "saved the current sound settings to $backup"
}
Set-ItemProperty -Path "HKCU:\AppEvents\Schemes" -Name "(default)" -Value ".None"
$changed = 0
Get-ChildItem "HKCU:\AppEvents\Schemes\Apps" | Get-ChildItem | ForEach-Object {
    $current = Join-Path $_.PSPath ".Current"
    if ((Test-Path -LiteralPath $current) -and (Get-ItemProperty -LiteralPath $current)."(default)") {
        Set-ItemProperty -LiteralPath $current -Name "(default)" -Value ""
        $changed++
    }
}
"scheme: " + (Get-ItemProperty "HKCU:\AppEvents\Schemes")."(default)"
"event sounds switched off: $changed"
