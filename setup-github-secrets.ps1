# Script pour copier les secrets dans le clipboard
# Utilisation: .\setup-github-secrets.ps1

Write-Host "DayZic - GitHub Secrets Setup" -ForegroundColor Cyan
Write-Host "=============================" -ForegroundColor Cyan
Write-Host ""

# Vérifier credentials.json
if (Test-Path "credentials.json") {
    Write-Host "[1/2] credentials.json trouvé" -ForegroundColor Green
    $creds_content = Get-Content "credentials.json" -Raw
    $creds_content | Set-Clipboard
    Write-Host "✓ Contenu de credentials.json copié dans le clipboard" -ForegroundColor Green
    Write-Host ""
    Write-Host "Maintenant, va sur https://github.com/{user}/{repo}/settings/secrets/actions" -ForegroundColor Yellow
    Write-Host "1. Clique 'New repository secret'" -ForegroundColor Yellow
    Write-Host "2. Name: GOOGLE_CREDENTIALS" -ForegroundColor Yellow
    Write-Host "3. Value: Colle (Ctrl+V) le contenu du clipboard" -ForegroundColor Yellow
    Write-Host "4. Clique 'Add secret'" -ForegroundColor Yellow
    Write-Host ""
    Read-Host "Appuie sur Entrée quand c'est fait..."
} else {
    Write-Host "✗ credentials.json non trouvé" -ForegroundColor Red
}

Write-Host ""

# Vérifier token.json
if (Test-Path "token.json") {
    Write-Host "[2/2] token.json trouvé" -ForegroundColor Green
    $token_content = Get-Content "token.json" -Raw
    $token_content | Set-Clipboard
    Write-Host "✓ Contenu de token.json copié dans le clipboard" -ForegroundColor Green
    Write-Host ""
    Write-Host "Maintenant, va sur https://github.com/{user}/{repo}/settings/secrets/actions" -ForegroundColor Yellow
    Write-Host "1. Clique 'New repository secret'" -ForegroundColor Yellow
    Write-Host "2. Name: GOOGLE_TOKEN" -ForegroundColor Yellow
    Write-Host "3. Value: Colle (Ctrl+V) le contenu du clipboard" -ForegroundColor Yellow
    Write-Host "4. Clique 'Add secret'" -ForegroundColor Yellow
    Write-Host ""
    Read-Host "Appuie sur Entrée quand c'est fait..."
} else {
    Write-Host "✗ token.json non trouvé" -ForegroundColor Red
    Write-Host "Lance d'abord: python main.py --auth" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "Secrets configurés! 🎉" -ForegroundColor Green
Write-Host ""
Write-Host "Prochaines étapes:" -ForegroundColor Cyan
Write-Host "1. Va dans l'onglet Actions du repository" -ForegroundColor Cyan
Write-Host "2. Clique 'DayZic daily update' > 'Run workflow' pour tester" -ForegroundColor Cyan
Write-Host "3. Le workflow s'exécutera automatiquement chaque jour à 08:00 UTC" -ForegroundColor Cyan
