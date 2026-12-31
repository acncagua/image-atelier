# Windows PowerShell 5.1 cannot supply a clean environment with Start-Process.
function Start-AtelierChild {
    param([string]$Executable, [string]$Arguments, [switch]$Gpu, [switch]$WaitForExit)
    $info = New-Object System.Diagnostics.ProcessStartInfo
    $info.UseShellExecute = $false
    $info.FileName = $Executable
    $info.Arguments = $Arguments
    $info.WorkingDirectory = (Get-Location).Path
    $allowed = @(
        'SystemRoot','windir','SystemDrive','ComSpec','Path','PATHEXT','TEMP','TMP',
        'USERPROFILE','HOMEDRIVE','HOMEPATH','APPDATA','LOCALAPPDATA','ProgramData',
        'ProgramFiles','ProgramFiles(x86)','ProgramW6432','CommonProgramFiles',
        'NUMBER_OF_PROCESSORS','PROCESSOR_ARCHITECTURE','PSModulePath','USERNAME',
        'USERDOMAIN','COMPUTERNAME','WT_SESSION','WT_PROFILE_ID'
    )
    if ($Gpu) {
        $allowed += @('CUDA_PATH','CUDA_HOME','CUDA_VISIBLE_DEVICES','CUDA_DEVICE_ORDER',
            'CUDA_MODULE_LOADING','CUDA_CACHE_PATH','NVIDIA_VISIBLE_DEVICES',
            'PYTORCH_CUDA_ALLOC_CONF','PYTORCH_ALLOC_CONF','TORCH_HOME',
            'TORCHINDUCTOR_CACHE_DIR','TRITON_CACHE_DIR','HF_HOME','HF_HUB_CACHE',
            'OMP_NUM_THREADS','MKL_NUM_THREADS','KMP_DUPLICATE_LIB_OK')
    }
    $info.EnvironmentVariables.Clear()
    foreach ($key in $allowed) {
        $value = [Environment]::GetEnvironmentVariable($key, 'Process')
        if ($null -ne $value) { $info.EnvironmentVariables[$key] = $value }
    }
    $info.EnvironmentVariables['PYTHONUTF8'] = '1'
    $process = [System.Diagnostics.Process]::Start($info)
    try {
        if ($WaitForExit) {
            $process.WaitForExit()
            if ($process.ExitCode -ne 0) { throw "Child process exited with code $($process.ExitCode)." }
        }
    } finally { $process.Dispose() }
}
