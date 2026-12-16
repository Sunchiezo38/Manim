# Windows PowerShell 5.1 / .NET Framework. Runs locally; does not install services.
$ErrorActionPreference = 'Stop'
try {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    Add-Type -AssemblyName System.Management
    $source = [System.IO.File]::ReadAllText((Join-Path $PSScriptRoot 'Monitor.cs'), [System.Text.Encoding]::UTF8)
    Add-Type -TypeDefinition $source -Language CSharp -ReferencedAssemblies @(
        'System.dll', 'System.Core.dll', 'System.Drawing.dll',
        'System.Windows.Forms.dll', 'System.Management.dll'
    )
    [CornerMonitor.Entry]::Run()
}
catch {
    $message = $_.Exception.ToString() + [Environment]::NewLine + ($_ | Out-String)
    $logFolder = Join-Path $env:LOCALAPPDATA 'CornerMonitor'
    try {
        [void][System.IO.Directory]::CreateDirectory($logFolder)
        [System.IO.File]::WriteAllText((Join-Path $logFolder 'error.log'), $message, [System.Text.Encoding]::UTF8)
    } catch { }
    try { [void][System.Windows.Forms.MessageBox]::Show($message, 'Corner Monitor - startup error') }
    catch { Write-Host $message }
    exit 1
}
