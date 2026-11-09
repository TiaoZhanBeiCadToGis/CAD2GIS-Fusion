<#
.SYNOPSIS
Runs Git with stable user and SSH configuration inside Codex sandboxes.

.DESCRIPTION
The Codex Windows sandbox may point HOME at an isolated profile whose Git and
SSH configuration is intentionally unreadable. This wrapper gives each Git
child process an explicit user-level Git configuration and an SSH command that
does not load that isolated SSH config. It does not persist environment or Git
configuration changes.
#>

param(
    [switch]$Doctor,

    [Parameter(Position = 0, ValueFromRemainingArguments = $true)]
    [string[]]$GitArguments
)

$ErrorActionPreference = "Stop"

$userProfile = $env:USERPROFILE
if ([string]::IsNullOrWhiteSpace($userProfile)) {
    $userProfile = [Environment]::GetFolderPath(
        [Environment+SpecialFolder]::UserProfile
    )
}
if ([string]::IsNullOrWhiteSpace($userProfile)) {
    throw "Unable to resolve the current user profile."
}

$userGitConfig = Join-Path $userProfile ".gitconfig"
$env:GIT_CONFIG_GLOBAL = if (Test-Path -LiteralPath $userGitConfig) {
    $userGitConfig
} else {
    "NUL"
}

$isWindowsHost = ($env:OS -eq "Windows_NT")
$nullSshConfig = if ($isWindowsHost) { "NUL" } else { "/dev/null" }

$sshExecutable = $null
if ($isWindowsHost) {
    $windowsRoot = if ($env:SystemRoot) { $env:SystemRoot } else { $env:WINDIR }
    if ($windowsRoot) {
        $systemSsh = Join-Path $windowsRoot "System32\OpenSSH\ssh.exe"
        if (Test-Path -LiteralPath $systemSsh) {
            $sshExecutable = $systemSsh
        }
    }
}
if (-not $sshExecutable) {
    $sshExecutable = (Get-Command "ssh" -ErrorAction Stop).Source
}

$sshCommandPath = $sshExecutable.Replace("\", "/")
if ($sshCommandPath.Contains(" ")) {
    $sshCommandPath = '"' + $sshCommandPath + '"'
}
$env:GIT_SSH_COMMAND = "$sshCommandPath -F $nullSshConfig"

if ($env:FIBERWEAVE_GIT_EXE) {
    $gitExecutable = $env:FIBERWEAVE_GIT_EXE
} else {
    $gitCommand = Get-Command "git.exe" -ErrorAction SilentlyContinue
    if (-not $gitCommand) {
        $gitCommand = Get-Command "git" -ErrorAction SilentlyContinue
    }
    if (-not $gitCommand) {
        $codexGit = Join-Path $userProfile (
            ".cache\codex-runtimes\codex-primary-runtime\dependencies" +
            "\native\git\cmd\git.exe"
        )
        if (Test-Path -LiteralPath $codexGit) {
            $gitExecutable = $codexGit
        } else {
            throw "Git executable was not found."
        }
    } else {
        $gitExecutable = $gitCommand.Source
    }
}

if ($Doctor) {
    [pscustomobject]@{
        git_executable         = $gitExecutable
        git_config_global      = $env:GIT_CONFIG_GLOBAL
        git_config_exists      = Test-Path -LiteralPath $userGitConfig
        ssh_command            = $env:GIT_SSH_COMMAND
        isolated_home_detected = [bool]($env:HOME -match "[\\/]SPB_Data$")
    } | ConvertTo-Json -Compress
    exit 0
}

if (-not $GitArguments -or $GitArguments.Count -eq 0) {
    Write-Error "Provide Git arguments, or use -Doctor."
    exit 64
}

& $gitExecutable @GitArguments
exit $LASTEXITCODE
