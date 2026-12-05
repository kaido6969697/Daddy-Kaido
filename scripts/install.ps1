# Safe installer for Windows PowerShell (idempotent, no silent FFmpeg install)
Write-Host "Checking Python..."
python --version
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
  Write-Host "FFmpeg not found. Install from https://ffmpeg.org or via winget/choco manually."
} else {
  ffmpeg -version | Select-Object -First 1
}
Write-Host "Installing Daddy Kaido..."
pip install -e ".[studio]"
Write-Host "Done. Run: daddykaido setup; daddykaido studio --open"
