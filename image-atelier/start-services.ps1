param([switch]$PreviewOnly)
$ErrorActionPreference = 'Stop'
$services = @(
    @{ Title = 'AssetManagementApp'; Batch = 'D:\Dev\AssetManagementApp\start_app.bat' },
    @{ Title = 'pixiv-library'; Batch = 'D:\Dev\pixiv-library\pixiv-library-private\run_viewer.bat' },
    @{ Title = 'obsidian-mcp-server'; Batch = 'D:\Dev\obsidian-mcp-server\obsidian-mcp-server.bat' },
    @{ Title = 'Image Atelier'; Batch = (Join-Path $PSScriptRoot 'start-atelier.bat') },
    @{ Title = 'ComfyUI(Qwen)'; Batch = (Join-Path $PSScriptRoot 'start-qwen.bat') }
)
$wtArgs = @()
foreach ($service in $services) {
    if (!(Test-Path -LiteralPath $service.Batch)) { throw "Batch file not found: $($service.Batch)" }
    if ($wtArgs.Count) { $wtArgs += ';' }
    # Keep actual quotes around titles and batch paths.
    $wtArgs += @('new-tab', '--title', ('"' + $service.Title + '"'), 'cmd.exe', '/k', ('"' + $service.Batch + '"'))
}
if ($PreviewOnly) { $wtArgs -join ' '; exit 0 }
. (Join-Path $PSScriptRoot 'child-process.ps1')
Start-AtelierChild -Executable (Get-Command wt.exe -CommandType Application).Source -Arguments ($wtArgs -join ' ') -Gpu
