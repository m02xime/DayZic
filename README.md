# DayZic — Gestion automatique de la playlist YouTube Music

But: gérer automatiquement une playlist YouTube nommée "DayZic" qui se renouvelle chaque jour avec un mélange de découvertes et de favoris.

Prérequis:

- Compte Google avec accès YouTube.
- Activer l'API YouTube Data v3 dans Google Cloud Console pour le projet utilisé par DayZic.
- Créer des identifiants OAuth 2.0 de type "Desktop app" et télécharger `credentials.json`.
- Un fichier OAuth de type "Web" provoquera une erreur `redirect_uri_mismatch` avec le flux local du script.

Installation:

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Configuration:

- Copier `config.example.json` en `config.json` et modifier si besoin (nom de playlist, tailles).
- Placer `credentials.json` (OAuth client Desktop app) à la racine du projet.
- Paramètres dans `config.json`:
  - `playlist_name`: nom de la playlist (défaut: "DayZic").
  - `playlist_size`: nombre de morceaux par jour (défaut: 40).
  - `max_playlist_items`: plafond de sécurité sur le nombre total de titres générés (défaut: 60).
  - `min_duration_seconds`: durée minimale des vidéos en secondes (défaut: 61 pour exclure les Shorts).
  - `max_duration_seconds`: durée maximale des vidéos en secondes (défaut: 300 = 5 min).
  - `target_duration_seconds`: durée cible privilégiée par le score interne (défaut: 240 = 4 min).
  - `target_playlist_duration_seconds`: durée totale visée pour la playlist (défaut: 7200 = environ 2 h).
  - `search_results_per_query`: nombre de résultats récupérés par requête de recherche (défaut: 10).
  - `genres`: liste des styles musicaux à chercher (ex: "rap fr", "pop", "nirvana", "radiohead").

Authentification initiale:
Lancer:

```bash
python main.py --auth
```

Cela lancera le flux OAuth (ouverra une URL) et créera `token.json`.

Si vous recevez une erreur `accessNotConfigured`, cela signifie que YouTube Data API v3 n'est pas encore activée ou que l'activation n'a pas encore propagé.

Exécution manuelle (mise à jour de la playlist):

```bash
python main.py --update
```

Automatisation:

- **GitHub Actions** (recommandé, pas besoin de PC allumé):

  1. Push le projet sur GitHub
  2. Suis le guide [GITHUB_ACTIONS_SETUP.md](GITHUB_ACTIONS_SETUP.md)
  3. Ou exécute: `.\setup-github-secrets.ps1` (PowerShell, Windows)
  4. Le workflow met à jour la playlist automatiquement **chaque jour à 08:00 UTC**
- **Windows Task Scheduler** (alternative locale):
  Crée une tâche qui lance `python d:\games\Dayzic\main.py --update` chaque jour à l'heure souhaitée.

Fichiers principaux:

- `main.py` : point d'entrée.
- `playlist_manager.py` : logique YouTube API et algorithme de sélection.
- `config.json` : paramètres (taille playlist, nom, genres, durée max).
- `.github/workflows/daily.yml` : workflow GitHub Actions pour automatisation quotidienne.
- `GITHUB_ACTIONS_SETUP.md` : guide de configuration pour GitHub Actions.
- `setup-github-secrets.ps1` : script PowerShell pour extraire et configurer les secrets GitHub.

Notes:

- L'API YouTube impose des quotas; adapter la fréquence et le nombre d'appels si nécessaire.
- Le script garde un état d'apprentissage local dans `dayzic_state.json` pour renforcer les titres, canaux, mots-clés et styles qui reviennent souvent dans les playlists générées.
- Le moteur privilégie désormais les vidéos de catégorie Musique, applique une durée minimale pour écarter les Shorts, lance des passes de découverte progressives pour faire évoluer les genres au fil du temps et remplit la playlist jusqu'à environ 2 heures.
