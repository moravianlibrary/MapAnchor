function Install-MapAnchor {
    $ErrorActionPreference = 'Continue'
    $repo = 'moravianlibrary/MapAnchor'
    $pythonRequest = 'cpython-3.13-windows-x86_64-none'
    $docs = 'https://moravianlibrary.github.io/MapAnchor'

    function Fail([string]$message) {
        Write-Host ''
        Write-Host "MapAnchor install failed: $message" -ForegroundColor Red
        Write-Host "Help: $docs/troubleshooting/"
        throw 'MapAnchor install failed.'
    }

    function Find-Uv {
        $cmd = Get-Command uv -ErrorAction SilentlyContinue
        if ($cmd) { return $cmd.Source }
        $dirs = @()
        if ($env:XDG_BIN_HOME) { $dirs += $env:XDG_BIN_HOME }
        $dirs += (Join-Path $env:USERPROFILE '.local\bin')
        if ($env:CARGO_HOME) { $dirs += (Join-Path $env:CARGO_HOME 'bin') }
        $dirs += (Join-Path $env:USERPROFILE '.cargo\bin')
        foreach ($dir in $dirs) {
            $candidate = Join-Path $dir 'uv.exe'
            if (Test-Path $candidate) { return $candidate }
        }
        return $null
    }

    function Get-LatestTag {
        $request = [System.Net.HttpWebRequest]::Create("https://github.com/$repo/releases/latest")
        $request.Method = 'HEAD'
        $request.AllowAutoRedirect = $false
        $request.UserAgent = 'MapAnchor-installer'
        $response = $request.GetResponse()
        try { $location = $response.Headers['Location'] } finally { $response.Close() }
        if (-not $location) { return '' }
        return ($location -split '/')[-1]
    }

    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

    $uv = Find-Uv
    if (-not $uv) {
        Write-Host 'Installing uv, the tool that installs MapAnchor and its Python...'
        & powershell -NoProfile -ExecutionPolicy ByPass -Command 'irm https://astral.sh/uv/install.ps1 | iex'
        if ($LASTEXITCODE -ne 0) { Fail 'uv could not be installed.' }
        $uv = Find-Uv
        if (-not $uv) { Fail 'uv was installed but cannot be found. Open a new window and run this line again.' }
    }

    $tag = $env:MAPANCHOR_VERSION
    if (-not $tag) {
        try { $tag = Get-LatestTag } catch { Fail 'could not reach GitHub to find the latest MapAnchor release.' }
    }
    if ($tag -notmatch '^v[0-9]') { Fail "could not find the latest MapAnchor release (got '$tag')." }

    $bin = (& $uv tool dir --bin).Trim()
    $savedPath = $env:Path
    $env:Path = (($env:Path -split ';') | Where-Object { $_ -and ($_.TrimEnd('\') -ne $bin.TrimEnd('\')) }) -join ';'
    & $uv tool update-shell *> $null
    $env:Path = "$bin;$savedPath"

    Write-Host "Installing MapAnchor $tag. This downloads about a hundred megabytes and takes a minute or two..."
    & $uv tool install --force --python $pythonRequest "mapanchor[api] @ https://github.com/$repo/archive/refs/tags/$tag.zip"
    if ($LASTEXITCODE -ne 0) { Fail "uv could not install MapAnchor $tag." }

    & (Join-Path $bin 'mapanchor.exe') --version *> $null
    if ($LASTEXITCODE -ne 0) { Fail 'MapAnchor was installed but does not start.' }

    Write-Host ''
    Write-Host "MapAnchor $tag is installed." -ForegroundColor Green
    Write-Host 'Close this window, open a new one, and type:  mapanchor app'
    Write-Host 'The first start downloads the place names (about 117 MB) once.'
}

try {
    Install-MapAnchor
} catch {
    if ($_.Exception.Message -ne 'MapAnchor install failed.') { throw }
}
