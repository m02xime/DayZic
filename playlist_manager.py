import os
import json
import random
import re
import unicodedata
from collections import Counter
from datetime import date
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

TOKEN_FILE = 'token.json'
CREDENTIALS_FILE = 'credentials.json'
LEARNING_STATE_FILE = 'dayzic_state.json'

class YouTubePlaylistManager:
    def __init__(self, scopes=None):
        self.scopes = scopes or ['https://www.googleapis.com/auth/youtube']
        self.creds = None
        self.service = None

    def _default_learning_state(self):
        return {
            'run_count': 0,
            'videos': {},
            'channels': {},
            'tokens': {},
            'last_run': None,
        }

    def load_learning_state(self):
        state = self._default_learning_state()
        if not os.path.exists(LEARNING_STATE_FILE):
            return state
        try:
            with open(LEARNING_STATE_FILE, 'r', encoding='utf8') as file_handle:
                loaded = json.load(file_handle)
            if isinstance(loaded, dict):
                state.update({key: value for key, value in loaded.items() if key in state})
        except Exception:
            return state
        return state

    def save_learning_state(self, state):
        try:
            with open(LEARNING_STATE_FILE, 'w', encoding='utf8') as file_handle:
                json.dump(state, file_handle, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _normalize_text(self, text):
        normalized = unicodedata.normalize('NFKD', text or '').encode('ascii', 'ignore').decode('ascii').lower()
        return normalized

    def _tokenize(self, text):
        normalized = self._normalize_text(text)
        tokens = re.findall(r"[a-z0-9]+", normalized)
        return [token for token in tokens if len(token) >= 3]

    def _music_keywords(self, text):
        tokens = self._tokenize(text)
        stopwords = {
            'the', 'and', 'for', 'with', 'from', 'this', 'that', 'you', 'your', 'official', 'audio', 'video',
            'music', 'song', 'songs', 'lyrics', 'lyric', 'live', 'remix', 'mix', 'version', 'feat', 'ft', 'best'
        }
        return [token for token in tokens if token not in stopwords]

    def _fetch_video_metadata(self, video_ids):
        if not video_ids:
            return []
        if not self.service:
            self.authenticate()
        items = []
        try:
            for i in range(0, len(video_ids), 50):
                batch = video_ids[i:i + 50]
                resp = self.service.videos().list(part='snippet,contentDetails', id=','.join(batch), maxResults=50).execute()
                items.extend(resp.get('items', []))
        except Exception:
            return []
        return items

    def _is_music_video(self, item):
        snippet = item.get('snippet', {})
        return str(snippet.get('categoryId', '')) == '10'

    def _source_bonus(self, video_id, liked_ids):
        if video_id in liked_ids:
            return 1.0
        return 0.6

    def _duration_score(self, seconds, target_seconds, max_duration_seconds):
        if seconds < 61:
            return 0.0
        upper_bound = max(max_duration_seconds or seconds, target_seconds, 1)
        spread = max(45, min(upper_bound // 2, 180))
        distance = abs(seconds - target_seconds)
        score = 1.0 - min(distance / float(spread), 1.0)
        return max(0.0, score)

    def _score_candidate(self, item, state, liked_ids, config):
        video_id = item.get('id')
        snippet = item.get('snippet', {})
        content_details = item.get('contentDetails', {})
        title = snippet.get('title', '')
        channel_title = snippet.get('channelTitle', '')
        seconds = self._iso8601_to_seconds(content_details.get('duration', 'PT0S'))
        target_seconds = config.get('target_duration_seconds', 240)
        max_duration_seconds = config.get('max_duration_seconds')

        token_score = 0.0
        state_tokens = state.get('tokens', {})
        for token in self._music_keywords(title):
            token_entry = state_tokens.get(token)
            if token_entry:
                token_score += min(token_entry.get('weight', 0.0), 8.0) * 0.12

        channel_entry = state.get('channels', {}).get(channel_title, {})
        channel_score = min(channel_entry.get('weight', 0.0), 12.0) * 0.1

        video_entry = state.get('videos', {}).get(video_id, {})
        selection_count = int(video_entry.get('selection_count', 0) or 0)
        novelty_score = 1.4 if selection_count == 0 else max(0.15, 1.2 / (selection_count + 1))

        recent_run = int(video_entry.get('last_run', 0) or 0)
        run_gap = max(0, int(state.get('run_count', 0)) - recent_run)
        recency_penalty = 1.0
        if run_gap <= 1:
            recency_penalty = 0.25
        elif run_gap <= 3:
            recency_penalty = 0.6
        elif run_gap <= 7:
            recency_penalty = 0.85

        duration_score = self._duration_score(seconds, target_seconds, max_duration_seconds)
        source_score = self._source_bonus(video_id, liked_ids)
        music_bonus = 1.0 if self._is_music_video(item) else 0.0

        total = (
            2.0 * source_score +
            2.5 * novelty_score +
            2.0 * duration_score +
            1.8 * token_score +
            1.0 * channel_score +
            1.5 * music_bonus
        ) * recency_penalty

        return {
            'id': video_id,
            'score': total,
            'novelty': novelty_score,
            'channel': channel_title,
            'title': title,
            'seconds': seconds,
            'item': item,
        }

    def _build_adaptive_queries(self, state, config):
        queries = []
        base_genres = list(config.get('genres', []))
        run_count = int(state.get('run_count', 0) or 0)
        if base_genres:
            rotation = run_count % len(base_genres)
            base_genres = base_genres[rotation:] + base_genres[:rotation]
        for genre in base_genres:
            queries.append(f"{genre} songs")
            queries.append(f"{genre} official audio")
            queries.append(f"best {genre} 2024")

        token_entries = state.get('tokens', {})
        top_tokens = sorted(
            ((token, data.get('weight', 0.0)) for token, data in token_entries.items()),
            key=lambda entry: entry[1],
            reverse=True,
        )
        for token, weight in top_tokens[:6]:
            if weight < 2:
                continue
            queries.append(f"{token} song")
            queries.append(f"{token} music")
        return list(dict.fromkeys(queries))

    def _update_learning_state(self, state, selected_items):
        state['run_count'] = int(state.get('run_count', 0) or 0) + 1
        state['last_run'] = date.today().isoformat()
        videos = state.setdefault('videos', {})
        channels = state.setdefault('channels', {})
        tokens = state.setdefault('tokens', {})

        for item in selected_items:
            video_id = item['id']
            snippet = item.get('snippet', {})
            title = snippet.get('title', '')
            channel_title = snippet.get('channelTitle', '')

            video_entry = videos.get(video_id, {'selection_count': 0, 'last_run': 0})
            video_entry['selection_count'] = int(video_entry.get('selection_count', 0) or 0) + 1
            video_entry['last_run'] = state['run_count']
            video_entry['title'] = title
            video_entry['channel'] = channel_title
            videos[video_id] = video_entry

            channel_entry = channels.get(channel_title, {'weight': 0.0, 'count': 0})
            channel_entry['weight'] = float(channel_entry.get('weight', 0.0) or 0.0) + 1.0
            channel_entry['count'] = int(channel_entry.get('count', 0) or 0) + 1
            channels[channel_title] = channel_entry

            for token in self._music_keywords(title):
                token_entry = tokens.get(token, {'weight': 0.0, 'count': 0})
                token_entry['weight'] = float(token_entry.get('weight', 0.0) or 0.0) + 1.0
                token_entry['count'] = int(token_entry.get('count', 0) or 0) + 1
                tokens[token] = token_entry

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
                resp = self.service.search().list(
                    part='id,snippet',
                    q=q,
                    type='video',
                    videoCategoryId='10',
                    maxResults=per_query,
                    order='relevance'
                ).execute()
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
        if not self.service:
            self.authenticate()

        state = self.load_learning_state()
        max_duration = config.get('max_duration_seconds')
        min_duration = config.get('min_duration_seconds', 61)
        playlist_size = config.get('playlist_size', 40)
        liked_limit = config.get('max_from_liked', 12)
        discovery_limit = config.get('max_from_discovery', playlist_size)

        today_seed = int(date.today().strftime('%Y%m%d'))
        random.seed(today_seed)

        liked = self.fetch_liked_videos(limit=liked_limit, max_duration_seconds=max_duration)
        adaptive_queries = self._build_adaptive_queries(state, config)
        discovered = self.discover_by_queries(adaptive_queries, per_query=6, max_duration_seconds=max_duration)

        candidate_ids = list(dict.fromkeys(liked + discovered))
        metadata_items = self._fetch_video_metadata(candidate_ids)

        liked_ids = set(liked)
        scored_items = []
        for item in metadata_items:
            snippet = item.get('snippet', {})
            content_details = item.get('contentDetails', {})
            seconds = self._iso8601_to_seconds(content_details.get('duration', 'PT0S'))
            if seconds < min_duration:
                continue
            if max_duration and seconds > max_duration:
                continue
            if not self._is_music_video(item):
                continue
            scored_items.append(self._score_candidate(item, state, liked_ids, config))

        scored_items.sort(key=lambda entry: (entry['score'], entry['novelty'], entry['seconds']), reverse=True)

        max_exploration = min(discovery_limit, max(6, int(playlist_size * max(0.20, 0.45 - (int(state.get('run_count', 0) or 0) * 0.01)))))
        selected = []
        selected_ids = set()
        channel_counts = Counter()

        novel_candidates = [entry for entry in scored_items if state.get('videos', {}).get(entry['id'], {}).get('selection_count', 0) == 0]

        for entry in novel_candidates:
            if len(selected) >= max_exploration:
                break
            channel = entry['channel'] or 'unknown'
            if channel_counts[channel] >= 2:
                continue
            selected.append(entry)
            selected_ids.add(entry['id'])
            channel_counts[channel] += 1

        for entry in scored_items:
            if len(selected) >= playlist_size:
                break
            if entry['id'] in selected_ids:
                continue
            channel = entry['channel'] or 'unknown'
            if channel_counts[channel] >= 3:
                continue
            selected.append(entry)
            selected_ids.add(entry['id'])
            channel_counts[channel] += 1

        self._update_learning_state(state, [entry['item'] for entry in selected])
        self.save_learning_state(state)

        return [entry['id'] for entry in selected][: playlist_size]
