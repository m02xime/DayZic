# Configuration GitHub Actions pour DayZic

## Prérequis
- Repository Git du projet poussé sur GitHub
- Accès aux Settings du repository GitHub

## Étapes

### 1. Récupérer les secrets locaux

Les fichiers `credentials.json` et `token.json` contiennent les infos d'authentification. Je vais les transformer en secrets GitHub.

**Ouvrir les fichiers localement:**
- `credentials.json` (à la racine du projet)
- `token.json` (généré après `python main.py --auth`)

### 2. Ajouter les secrets sur GitHub

1. Va sur ton repository GitHub: https://github.com/{user}/{repo}
2. Clique sur **Settings** > **Secrets and variables** > **Actions**
3. Clique sur **New repository secret** et ajoute:

#### Secret 1: GOOGLE_CREDENTIALS
- **Name**: `GOOGLE_CREDENTIALS`
- **Value**: Copie-colle le contenu **entier** de `credentials.json` (le fichier JSON complet en une ligne ou plusieurs)

#### Secret 2: GOOGLE_TOKEN
- **Name**: `GOOGLE_TOKEN`
- **Value**: Copie-colle le contenu **entier** de `token.json` (le fichier JSON complet)

⚠️ Attention: Ne commit jamais ces fichiers directement sur GitHub (ajoute les à `.gitignore`).

### 3. Vérifier la configuration

Ajoute les lignes suivantes au `.gitignore` du projet (s'il n'existe pas, crée-le):
```
credentials.json
token.json
*.json
```

### 4. Tester le workflow

1. Va dans l'onglet **Actions** du repository
2. Tu verras le workflow "DayZic daily update"
3. Clique sur **Run workflow** > **Run workflow** pour tester immédiatement
4. Regarde les logs pour vérifier que tout fonctionne

Le workflow s'exécutera maintenant **chaque jour à 08:00 UTC** (tu peux modifier l'heure dans `.github/workflows/daily.yml`, ligne `cron`).

### 5. (Optionnel) Modifier l'heure d'exécution

Édite `.github/workflows/daily.yml` et change la ligne:
```yaml
cron: '0 8 * * *'  # 08:00 UTC
```

Exemples:
- `'0 6 * * *'` → 06:00 UTC
- `'30 19 * * *'` → 19:30 UTC
- Format: `'minute heure jour_du_mois mois jour_de_semaine'`

## Dépannage

**Erreur: "quotaExceeded"**
- Le quota YouTube API est réinitialisé à 00:00 UTC. Si tu dépasses la limite, attends l'heure suivante.

**Erreur: "Token expiré ou absent"**
- Assure-toi que le secret `GOOGLE_TOKEN` contient le JSON correct avec le `refresh_token`.

**Le workflow ne s'exécute pas automatiquement**
- Assure-toi que le repository est public ou que les Actions sont activées dans Settings.

## Notes de sécurité

- Les secrets GitHub sont **masqués** dans les logs
- Ne partage jamais les contenus de `credentials.json` ou `token.json` publiquement
- Si tu revoques l'accès sur le compte Google, génère un nouveau token et mets à jour les secrets
