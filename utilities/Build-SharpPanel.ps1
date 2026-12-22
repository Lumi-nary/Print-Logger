$ErrorActionPreference='Stop'
Push-Location (Split-Path -Parent $PSScriptRoot)
$oldPath=$env:PYTHONPATH
try {
    $python = '.\.venv\Scripts\python.exe'
    if (!(Test-Path 'build\sharp-libs\vncdotool')) {
        & $python -m pip install --target build/sharp-libs -r utilities/requirements-sharp-panel.txt
        if ($LASTEXITCODE) { throw 'Viewer dependencies failed' }
    }
    $env:PYTHONPATH=(Resolve-Path 'build\sharp-libs').Path
    & $python -m PyInstaller --noconfirm --log-level WARN --onedir --windowed --collect-submodules winrt --collect-submodules vncdotool --hidden-import twisted.internet.selectreactor --specpath build/SharpPanel --workpath build/SharpPanel --paths . --name SharpPanel utilities/SharpPanel.py
    if ($LASTEXITCODE) { throw 'SharpPanel build failed' }
} finally {
    $env:PYTHONPATH=$oldPath
    Pop-Location
}
