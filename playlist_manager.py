import os
import json
import random
from datetime import date
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

TOKEN_FILE = 'token.json'
CREDENTIALS_FILE = 'credentials.json'

class YouTubePlaylistManager:
    def __init__(self, scopes=None):
        self.scopes = scopes or ['https://www.googleapis.com/auth/youtube']
        self.creds = None
        self.service = None

    def authenticate(self, interactive=False):
        if os.path.exists(TOKEN_FILE):
            self.creds = Credentials.from_authorized_user_file(TOKEN_FILE, self.scopes)
        if not self.creds or not self.creds.valid:
            if self.creds and self.creds.expired and self.creds.refresh_token:
                self.creds.refresh(Request())
            else:
                if not os.path.exists(CREDENTIALS_FILE):
                    raise FileNotFoundError('Placez votre credentials.json (OAuth client) à la racine du projet')
                with open(CREDENTIALS_FILE, 'r', encoding='utf8') as file_handle:
                    client_data = json.load(file_handle)
                if 'web' in client_data and 'installed' not in client_data:
                    raise ValueError(
                        'Le fichier credentials.json est de type Web. Créez plutôt des identifiants OAuth de type Desktop app dans Google Cloud Console, puis remplacez le fichier à la racine du projet.'
                    )
                if not interactive:
                    raise RuntimeError('Token expiré ou absent et mode non-interactif: impossible de refaire OAuth. Vérifiez que token.json existe et est valide.')
                flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, self.scopes)
                self.creds = flow.run_local_server(port=0)
            with open(TOKEN_FILE, 'w', encoding='utf8') as token:
                token.write(self.creds.to_json())
        self.service = build('youtube', 'v3', credentials=self.creds)
        return self.service

    def get_or_create_playlist(self, title):
        if not self.service:
            self.authenticate()
        # chercher parmi les playlists du channel
        req = self.service.playlists().list(part='snippet', mine=True, maxResults=50)
        resp = req.execute()
        for pl in resp.get('items', []):
            if pl['snippet']['title'] == title:
                return pl['id']
        # créer
        body = {
            'snippet': {'title': title, 'description': 'Playlist générée automatiquement par DayZic'},
            'status': {'privacyStatus': 'public'}
        }
        created = self.service.playlists().insert(part='snippet,status', body=body).execute()
        return created['id']

    def clear_playlist(self, playlist_id):
        # supprimer tous les items de la playlist
        if not self.service:
            self.authenticate()
        nextPageToken = None
        to_delete = []
        while True:
            resp = self.service.playlistItems().list(part='id,snippet', playlistId=playlist_id, maxResults=50, pageToken=nextPageToken).execute()
            for it in resp.get('items', []):
                to_delete.append(it['id'])
            nextPageToken = resp.get('nextPageToken')
            if not nextPageToken:
                break
        for item_id in to_delete:
            try:
                self.service.playlistItems().delete(id=item_id).execute()
            except Exception:
                pass

    def replace_playlist_items(self, playlist_id, video_ids):
        # vide la playlist puis ajoute les nouveaux items (ordre donné)
        self.clear_playlist(playlist_id)
        for vid in video_ids:
            body = {'snippet': {'playlistId': playlist_id, 'resourceId': {'kind': 'youtube#video', 'videoId': vid}}}
            try:
                self.service.playlistItems().insert(part='snippet', body=body).execute()
            except Exception:
                continue

    def _iso8601_to_seconds(self, duration_str):
        """Convertir une durée ISO 8601 (ex: PT5M30S) en secondes."""
        import re
        pattern = r'PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?'
        match = re.match(pattern, duration_str)
        if not match:
            return 0
        hours = int(match.group(1) or 0)
        minutes = int(match.group(2) or 0)
        seconds = int(match.group(3) or 0)
        return hours * 3600 + minutes * 60 + seconds

    def filter_by_duration(self, video_ids, min_duration_seconds=None, max_duration_seconds=None):
        """Filtrer les vidéos par durée (en secondes)."""
        if not video_ids or not self.service:
            return video_ids
        filtered = []
        try:
            # traiter par batch de 50 (limite API)
            for i in range(0, len(video_ids), 50):
                batch = video_ids[i:i+50]
                resp = self.service.videos().list(part='contentDetails', id=','.join(batch), maxResults=50).execute()
                for item in resp.get('items', []):
                    duration_str = item.get('contentDetails', {}).get('duration', 'PT0S')
                    seconds = self._iso8601_to_seconds(duration_str)
                    if min_duration_seconds is not None and seconds < min_duration_seconds:
                        continue
                    if max_duration_seconds is not None and seconds > max_duration_seconds:
                        continue
                    filtered.append(item['id'])
        except Exception:
            return video_ids  # si erreur, retourner tout
        return filtered

    def fetch_liked_videos(self, limit=20, max_duration_seconds=None):
        # essaye de lire la playlist spéciale "Liked videos" (id 'LL')
        if not self.service:
            self.authenticate()
        liked = []
        try:
            nextPageToken = None
            # récupérer plus que nécessaire pour compenser le filtrage par durée
            fetch_limit = limit * 3 if max_duration_seconds else limit
            while len(liked) < fetch_limit:
                resp = self.service.playlistItems().list(part='snippet', playlistId='LL', maxResults=50, pageToken=nextPageToken).execute()
                for it in resp.get('items', []):
                    vid = it['snippet']['resourceId'].get('videoId')
                    if vid:
                        liked.append(vid)
                        if len(liked) >= fetch_limit:
                            break
                nextPageToken = resp.get('nextPageToken')
                if not nextPageToken:
                    break
        except Exception:
            # accès possible non autorisé; retourner vide
            return []
        # filtrer par durée si spécifié
        if max_duration_seconds:
            liked = self.filter_by_duration(liked, min_duration_seconds=61, max_duration_seconds=max_duration_seconds)
        return liked[:limit]

    def discover_by_queries(self, queries, per_query=5, max_duration_seconds=None):
        if not self.service:
            self.authenticate()
        found = []
        for q in queries:
            try:
                resp = self.service.search().list(part='id,snippet', q=q, type='video', maxResults=per_query, order='relevance').execute()
                for it in resp.get('items', []):
                    vid = it['id'].get('videoId')
                    if vid:
                        found.append(vid)
            except Exception:
                continue
        # garder uniques
        uniq = list(dict.fromkeys(found))
        # filtrer par durée si spécifié
        if max_duration_seconds:
            uniq = self.filter_by_duration(uniq, min_duration_seconds=61, max_duration_seconds=max_duration_seconds)
        return uniq

    def build_candidate_list(self, config):
        # stratégie simple: prendre un bloc depuis les favoris puis compléter par découvertes
        max_duration = config.get('max_duration_seconds')
        today_seed = int(date.today().strftime('%Y%m%d'))
        random.seed(today_seed)
        liked = self.fetch_liked_videos(limit=config.get('max_from_liked', 12), max_duration_seconds=max_duration)
        # créer des requêtes pour découverte: mélanger genres + mots aléatoires
        genres = config.get('genres', [])
        if genres:
            rotation = today_seed % len(genres)
            genres = genres[rotation:] + genres[:rotation]
        queries = []
        for g in genres:
            queries.append(f"{g} songs")
            queries.append(f"best {g} 2024")
            queries.append(f"{g} mix today")
        # si on a des liked, extraire quelques mots-clés des titres via API minimal (ici on recherche par id -> titre)
        extra_q = []
        try:
            if liked:
                resp = self.service.videos().list(part='snippet', id=','.join(liked[:5])).execute()
                for it in resp.get('items', []):
                    title = it['snippet'].get('title','')
                    words = [w for w in title.split() if len(w) > 3]
                    if words:
                        extra_q.append(' '.join(words[:2]))
        except Exception:
            pass
        queries.extend(extra_q)
        random.shuffle(queries)
        discovered = self.discover_by_queries(queries, per_query=6, max_duration_seconds=max_duration)
        # mélange final
        candidates = []
        # Inclure un sous-ensemble de liked (si présent)
        if liked:
            random.shuffle(liked)
            take_liked = liked[: config.get('max_from_liked', 12)]
            candidates.extend(take_liked)
        # compléter par découvertes uniques
        for vid in discovered:
            if vid not in candidates:
                candidates.append(vid)
        # couper au maximum souhaité
        max_size = config.get('playlist_size', 40)
        return candidates[: max_size * 2]
