import os
import json
import random
import re
import unicodedata
import sys
from collections import Counter
from datetime import date, timedelta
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
            'videos': {},              # {video_id: {selection_count, last_run_date, title, channel}}
            'channels': {},            # {channel: {weight, count, last_decay_run}}
            'tokens': {},              # {token: {weight, count, last_decay_run}}
            'styles': {},              # {style: {weight, count, last_decay_run}}
            'last_run': None,
            'state_created_date': None, # Pour tracker la création de l'état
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
        except Exception as e:
            print(f"Erreur lecture {LEARNING_STATE_FILE}: {e}", file=sys.stderr)
            return state
        return state

    def save_learning_state(self, state):
        try:
            tmp = LEARNING_STATE_FILE + '.tmp'
            with open(tmp, 'w', encoding='utf8') as file_handle:
                json.dump(state, file_handle, ensure_ascii=False, indent=2)
            try:
                os.replace(tmp, LEARNING_STATE_FILE)
            except Exception:
                os.rename(tmp, LEARNING_STATE_FILE)
        except Exception as e:
            print(f"Erreur écriture {LEARNING_STATE_FILE}: {e}", file=sys.stderr)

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

    def _canonical_title(self, title):
        """Retourne une version canonique du titre pour éviter les doublons de morceau."""
        normalized = self._normalize_text(title or '')
        normalized = re.sub(r'[\(\[].*?[\)\]]', ' ', normalized)
        normalized = normalized.replace('-', ' ').replace('_', ' ')
        tokens = re.findall(r"[a-z0-9]+", normalized)
        version_noise = {
            'official', 'video', 'audio', 'lyrics', 'lyric', 'remastered', 'remaster', 'hd', 'hq', '4k',
            'live', 'edit', 'version', 'visualizer', 'mv', 'clip', 'uncut', 'extended', 'instrumental',
            'acoustic', 'mono', 'stereo', 'explicit', 'clean', 'topic'
        }
        canonical_tokens = [token for token in tokens if token not in version_noise]
        return ' '.join(canonical_tokens).strip()

    def _style_hints(self, text):
        normalized = self._normalize_text(text)
        style_map = {
            'rap': ['rap', 'hip hop', 'hiphop', 'trap', 'drill', 'rnb', 'fr rap', 'french rap'],
            'rock': ['rock', 'alternative', 'indie', 'punk', 'metal', 'grunge'],
            'shatta': ['shatta', 'dancehall', 'reggae', 'afrobeats', 'afro'],
            'latin': ['latin', 'reggaeton', 'bachata', 'salsa', 'mambo'],
            'ambient': ['ambient', 'lofi', 'chill', 'instrumental', 'study'],
            'soul': ['soul', 'funk', 'gospel', 'blues', 'jazz'],
            'techno': ['tek', 'techno', 'hardstyle', 'hardcore', 'hardtek', 'nightcore'],
        }
        hints = []
        for style, keywords in style_map.items():
            if any(keyword in normalized for keyword in keywords):
                hints.append(style)
        return hints

    def _fetch_video_metadata(self, video_ids):
        if not video_ids:
            return []
        if not self.service:
            self.authenticate()
        items = []
        try:
            for i in range(0, len(video_ids), 50):
                batch = video_ids[i:i + 50]
                resp = self.service.videos().list(part='snippet,contentDetails,statistics', id=','.join(batch), maxResults=50).execute()
                items.extend(resp.get('items', []))
        except Exception:
            return []
        return items

    def _is_music_video(self, item):
        snippet = item.get('snippet', {})
        return str(snippet.get('categoryId', '')) == '10'

    def _popularity_bonus(self, item):
        """Bonus basé sur les statistiques YouTube de la vidéo (vues, tendances)."""
        statistics = item.get('statistics', {})
        view_count = int(statistics.get('viewCount', 0) or 0)
        
        # Bonus progressif par tranche de vues (sans limite de chaîne)
        if view_count >= 10_000_000:
            return 1.0  # Très populaire
        elif view_count >= 1_000_000:
            return 0.8
        elif view_count >= 100_000:
            return 0.6
        elif view_count >= 10_000:
            return 0.4
        else:
            return 0.2  # Très niche

    def _duration_score(self, seconds, target_seconds, max_duration_seconds):
        if seconds < 61:
            return 0.0
        upper_bound = max(max_duration_seconds or seconds, target_seconds, 1)
        spread = max(45, min(upper_bound // 2, 180))
        distance = abs(seconds - target_seconds)
        score = 1.0 - min(distance / float(spread), 1.0)
        return max(0.0, score)

    def _score_candidate(self, item, state, config, is_mainstream=True):
        """Score une vidéo candidate. is_mainstream=True pour 70% populaire, False pour 30% découverte."""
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

        # Cooldown: evite les replays trop proches
        last_run_date = video_entry.get('last_run_date')
        if last_run_date:
            last_date = date.fromisoformat(last_run_date)
            days_since = (date.today() - last_date).days
            cooldown_days = int(config.get('recent_cooldown_days', 10))
            penalty_days = int(config.get('recent_penalty_days', 30))
            if days_since < cooldown_days:
                return None  # Exclusion complète
            elif days_since < penalty_days:
                novelty_score *= 0.2  # Pénalité forte

        duration_score = self._duration_score(seconds, target_seconds, max_duration_seconds)
        popularity_score = self._popularity_bonus(item)  # Basé sur vues YouTube
        music_bonus = 1.0 if self._is_music_video(item) else 0.0

        # Ratio différent selon mainstream vs découverte
        pop_weight_main = float(config.get('popularity_weight_mainstream', 1.2))
        pop_weight_disc = float(config.get('popularity_weight_discovery', 0.6))
        nov_weight_main = float(config.get('novelty_weight_mainstream', 2.6))
        nov_weight_disc = float(config.get('novelty_weight_discovery', 3.4))
        if is_mainstream:
            # Favoriser popularité + harmonie avec les préférences passées
            total = (
                pop_weight_main * popularity_score +
                nov_weight_main * novelty_score +
                2.0 * duration_score +
                1.5 * token_score +
                0.8 * channel_score +
                1.2 * music_bonus
            )
        else:
            # Favoriser la découverte et diversité
            total = (
                pop_weight_disc * popularity_score +
                nov_weight_disc * novelty_score +
                1.8 * duration_score +
                1.2 * token_score +
                0.6 * channel_score +
                1.0 * music_bonus
            )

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
            queries.append(f"{genre} music video")
            queries.append(f"{genre} mix")

        style_entries = state.get('styles', {})
        top_styles = sorted(
            ((style, data.get('weight', 0.0)) for style, data in style_entries.items()),
            key=lambda entry: entry[1],
            reverse=True,
        )
        for style, weight in top_styles[:6]:
            if weight < 1:
                continue
            queries.append(f"{style} songs")
            queries.append(f"{style} official audio")
            queries.append(f"{style} music")
            queries.append(f"{style} mix")

        token_entries = state.get('tokens', {})
        top_tokens = sorted(
            ((token, data.get('weight', 0.0)) for token, data in token_entries.items()),
            key=lambda entry: entry[1],
            reverse=True,
        )
        for token, weight in top_tokens[:10]:
            if weight < 2:
                continue
            queries.append(f"{token} song")
            queries.append(f"{token} music")
            queries.append(f"{token} official audio")
        return list(dict.fromkeys(queries))

    def _build_exploration_queries(self, state, config):
        queries = []
        style_entries = state.get('styles', {})
        top_styles = sorted(
            ((style, data.get('weight', 0.0)) for style, data in style_entries.items()),
            key=lambda entry: entry[1],
            reverse=True,
        )
        for style, weight in top_styles[:4]:
            if weight < 1:
                continue
            queries.extend([
                f"{style} music video",
                f"{style} playlist",
                f"{style} songs 2024",
            ])

        token_entries = state.get('tokens', {})
        top_tokens = sorted(
            ((token, data.get('weight', 0.0)) for token, data in token_entries.items()),
            key=lambda entry: entry[1],
            reverse=True,
        )
        for token, weight in top_tokens[:8]:
            if weight < 2:
                continue
            queries.extend([
                f"{token} playlist",
                f"{token} music video",
                f"{token} songs 2024",
            ])

        generic_templates = ['official audio', 'music video', 'song', 'album track', 'playlist']
        for genre in config.get('genres', [])[:6]:
            for template in generic_templates[:3]:
                queries.append(f"{genre} {template}")
        return list(dict.fromkeys(queries))

    def _limit_queries(self, queries, limit):
        if limit is None or limit <= 0:
            return []
        return queries[:limit]

    def _apply_temporal_decay(self, state, config):
        """Applique un decay temporel aux scores (ancien = moins de poids)."""
        current_run = state.get('run_count', 0)
        decay_factor = config.get('decay_factor', 0.95)  # 5% de déclin par run
        
        for token_entry in state.get('tokens', {}).values():
            last_decay_run = token_entry.get('last_decay_run', current_run)
            runs_elapsed = max(0, current_run - last_decay_run)
            if runs_elapsed > 0:
                token_entry['weight'] = float(token_entry.get('weight', 0.0)) * (decay_factor ** runs_elapsed)
                token_entry['last_decay_run'] = current_run
        
        for channel_entry in state.get('channels', {}).values():
            last_decay_run = channel_entry.get('last_decay_run', current_run)
            runs_elapsed = max(0, current_run - last_decay_run)
            if runs_elapsed > 0:
                channel_entry['weight'] = float(channel_entry.get('weight', 0.0)) * (decay_factor ** runs_elapsed)
                channel_entry['last_decay_run'] = current_run
        
        for style_entry in state.get('styles', {}).values():
            last_decay_run = style_entry.get('last_decay_run', current_run)
            runs_elapsed = max(0, current_run - last_decay_run)
            if runs_elapsed > 0:
                style_entry['weight'] = float(style_entry.get('weight', 0.0)) * (decay_factor ** runs_elapsed)
                style_entry['last_decay_run'] = current_run

    def _update_learning_state(self, state, selected_items):
        state['run_count'] = int(state.get('run_count', 0) or 0) + 1
        state['last_run'] = date.today().isoformat()
        if not state.get('state_created_date'):
            state['state_created_date'] = date.today().isoformat()
        
        videos = state.setdefault('videos', {})
        channels = state.setdefault('channels', {})
        tokens = state.setdefault('tokens', {})

        today_iso = date.today().isoformat()
        
        for item in selected_items:
            video_id = item['id']
            snippet = item.get('snippet', {})
            title = snippet.get('title', '')
            channel_title = snippet.get('channelTitle', '')

            video_entry = videos.get(video_id, {'selection_count': 0, 'last_run_date': None})
            video_entry['selection_count'] = int(video_entry.get('selection_count', 0) or 0) + 1
            video_entry['last_run_date'] = today_iso  # Enregistrer la date exacte
            video_entry['title'] = title
            video_entry['channel'] = channel_title
            videos[video_id] = video_entry

            channel_entry = channels.get(channel_title, {'weight': 0.0, 'count': 0, 'last_decay_run': 0})
            channel_entry['weight'] = float(channel_entry.get('weight', 0.0) or 0.0) + 1.0
            channel_entry['count'] = int(channel_entry.get('count', 0) or 0) + 1
            channels[channel_title] = channel_entry

            for token in self._music_keywords(title):
                token_entry = tokens.get(token, {'weight': 0.0, 'count': 0, 'last_decay_run': 0})
                token_entry['weight'] = float(token_entry.get('weight', 0.0) or 0.0) + 1.0
                token_entry['count'] = int(token_entry.get('count', 0) or 0) + 1
                tokens[token] = token_entry

            styles = state.setdefault('styles', {})
            for style in self._style_hints(title):
                style_entry = styles.get(style, {'weight': 0.0, 'count': 0, 'last_decay_run': 0})
                style_entry['weight'] = float(style_entry.get('weight', 0.0) or 0.0) + 1.0
                style_entry['count'] = int(style_entry.get('count', 0) or 0) + 1
                styles[style] = style_entry

    def authenticate(self, interactive=False):
        if os.path.exists(TOKEN_FILE):
            self.creds = Credentials.from_authorized_user_file(TOKEN_FILE, self.scopes)
        if not self.creds or not self.creds.valid:
            if self.creds and self.creds.expired and self.creds.refresh_token:
                try:
                    self.creds.refresh(Request())
                except Exception as e:
                    if not interactive:
                        raise RuntimeError(f'Token expiré ou révoqué et mode non-interactif: impossible de refaire OAuth. Détail: {str(e)}')
                    print(f"⚠️  Impossible de rafraîchir le token: {str(e)}", file=sys.stderr)
                    print("Relancement du flow OAuth complet...", file=sys.stderr)
                    self.creds = None
            
            if not self.creds:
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
        req = self.service.playlists().list(part='snippet', mine=True, maxResults=50)
        resp = req.execute()
        for pl in resp.get('items', []):
            if pl['snippet']['title'] == title:
                return pl['id']
        body = {
            'snippet': {'title': title, 'description': 'Playlist générée automatiquement par DayZic'},
            'status': {'privacyStatus': 'public'}
        }
        created = self.service.playlists().insert(part='snippet,status', body=body).execute()
        return created['id']

    def clear_playlist(self, playlist_id):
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
            return video_ids
        return filtered

    def fetch_trending_videos(self, query, limit=20, max_duration_seconds=None):
        """Récupère des vidéos tendances par requête (remplace fetch_liked_videos)."""
        if not self.service:
            self.authenticate()
        found = []
        try:
            resp = self.service.search().list(
                part='id,snippet',
                q=query,
                type='video',
                videoCategoryId='10',
                maxResults=limit * 2,
                order='relevance',
                publishedAfter='2023-01-01'  # Éviter trop ancien
            ).execute()
            for it in resp.get('items', []):
                vid = it['id'].get('videoId')
                if vid:
                    found.append(vid)
        except Exception:
            return []
        if max_duration_seconds:
            found = self.filter_by_duration(found, min_duration_seconds=61, max_duration_seconds=max_duration_seconds)
        return found[:limit]

    def discover_by_queries(self, queries, per_query=5, max_duration_seconds=None, target_unique=None):
        if not self.service:
            self.authenticate()
        found = []
        seen = set()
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
                    if vid and vid not in seen:
                        seen.add(vid)
                        found.append(vid)
                        if target_unique and len(found) >= target_unique:
                            break
            except Exception:
                continue
            if target_unique and len(found) >= target_unique:
                break
        uniq = found
        if max_duration_seconds:
            uniq = self.filter_by_duration(uniq, min_duration_seconds=61, max_duration_seconds=max_duration_seconds)
        return uniq

    def build_candidate_list(self, config):
        if not self.service:
            self.authenticate()

        state = self.load_learning_state()
        
        # Appliquer decay temporel avant de commencer
        self._apply_temporal_decay(state, config)
        
        max_duration = config.get('max_duration_seconds')
        min_duration = config.get('min_duration_seconds', 61)
        playlist_size = config.get('playlist_size', 40)
        target_playlist_duration_seconds = config.get('target_playlist_duration_seconds', 7200)
        max_playlist_items = config.get('max_playlist_items', max(playlist_size, 60))
        discovery_limit = config.get('max_from_discovery', playlist_size)
        search_results_per_query = config.get('search_results_per_query', 10)
        query_budget_multiplier = float(config.get('query_budget_multiplier', 2.0))
        hard_max_queries = int(config.get('max_search_queries', 24))

        today_seed = int(date.today().strftime('%Y%m%d'))
        random.seed(today_seed)

        # Utiliser fetch_trending_videos au lieu de fetch_liked_videos
        # Récupérer un petit quota de trending par genre
        trending_videos = []
        max_trending_genres = int(config.get('max_trending_genres', 2))
        trending_per_genre = int(config.get('trending_per_genre', 4))
        for genre in config.get('genres', [])[:max_trending_genres]:
            trending = self.fetch_trending_videos(query=f"{genre} trending", limit=trending_per_genre, max_duration_seconds=max_duration)
            trending_videos.extend(trending)
        
        adaptive_queries = self._build_adaptive_queries(state, config)
        exploration_queries = self._build_exploration_queries(state, config)

        discovered = []
        seen_discovered = set()
        target_pool = max(playlist_size * 2, playlist_size + 20)
        query_budget = max(6, int(playlist_size * query_budget_multiplier))
        query_budget = min(query_budget, hard_max_queries)
        adaptive_budget = max(3, int(query_budget * 0.65))
        exploration_budget = max(2, query_budget - adaptive_budget)
        limited_batches = [
            self._limit_queries(adaptive_queries, adaptive_budget),
            self._limit_queries(exploration_queries, exploration_budget),
        ]
        for query_batch in limited_batches:
            if not query_batch:
                continue
            needed = max(0, target_pool - len(discovered))
            if needed <= 0:
                break
            batch_results = self.discover_by_queries(
                query_batch,
                per_query=search_results_per_query,
                max_duration_seconds=max_duration,
                target_unique=needed
            )
            for vid in batch_results:
                if vid in seen_discovered:
                    continue
                seen_discovered.add(vid)
                discovered.append(vid)
            if len(discovered) >= target_pool:
                break

        if len(discovered) < target_pool:
            fallback_queries = ['official audio', 'music video', 'song']
            fallback_results = self.discover_by_queries(
                fallback_queries,
                per_query=search_results_per_query,
                max_duration_seconds=max_duration,
                target_unique=max(0, target_pool - len(discovered))
            )
            for vid in fallback_results:
                if vid in seen_discovered:
                    continue
                seen_discovered.add(vid)
                discovered.append(vid)
                if len(discovered) >= target_pool:
                    break

        # Combiner trending + discovered
        candidate_ids = list(dict.fromkeys(trending_videos + discovered))
        metadata_items = self._fetch_video_metadata(candidate_ids)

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
            
            # Déterminer si c'est mainstream ou découverte
            mainstream_ratio = float(config.get('mainstream_ratio', 0.5))
            is_mainstream = len(scored_items) < int(playlist_size * mainstream_ratio)
            
            scored = self._score_candidate(item, state, config, is_mainstream=is_mainstream)
            if scored:  # Peut être None si cooldown 2 jours
                scored_items.append(scored)

        scored_items.sort(key=lambda entry: (entry['score'], entry['novelty'], entry['seconds']), reverse=True)

        min_exploration_ratio = float(config.get('min_exploration_ratio', 0.45))
        max_exploration = min(discovery_limit, max(10, int(max_playlist_items * max(0.30, min_exploration_ratio - (int(state.get('run_count', 0) or 0) * 0.01)))))
        selected = []
        selected_ids = set()
        selected_titles = set()
        channel_counts = Counter()
        selected_duration = 0

        novel_candidates = [entry for entry in scored_items if state.get('videos', {}).get(entry['id'], {}).get('selection_count', 0) == 0]

        for entry in novel_candidates:
            if len(selected) >= max_exploration or selected_duration >= target_playlist_duration_seconds:
                break
            channel = entry['channel'] or 'unknown'
            if channel_counts[channel] >= 2:
                continue
            canonical_title = self._canonical_title(entry.get('title', ''))
            if canonical_title and canonical_title in selected_titles:
                continue
            selected.append(entry)
            selected_ids.add(entry['id'])
            if canonical_title:
                selected_titles.add(canonical_title)
            channel_counts[channel] += 1
            selected_duration += entry['seconds']

        for entry in scored_items:
            if len(selected) >= max_playlist_items or selected_duration >= target_playlist_duration_seconds:
                break
            if entry['id'] in selected_ids:
                continue
            channel = entry['channel'] or 'unknown'
            if channel_counts[channel] >= 3:
                continue
            canonical_title = self._canonical_title(entry.get('title', ''))
            if canonical_title and canonical_title in selected_titles:
                continue
            selected.append(entry)
            selected_ids.add(entry['id'])
            if canonical_title:
                selected_titles.add(canonical_title)
            channel_counts[channel] += 1
            selected_duration += entry['seconds']

        state['last_playlist_duration_seconds'] = selected_duration
        state['last_playlist_item_count'] = len(selected)
        state['last_playlist_target_duration_seconds'] = target_playlist_duration_seconds
        self._update_learning_state(state, [entry['item'] for entry in selected])
        self.save_learning_state(state)

        return [entry['id'] for entry in selected]
