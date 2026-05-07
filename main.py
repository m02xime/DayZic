import argparse
import json
import os
from playlist_manager import YouTubePlaylistManager
from googleapiclient.errors import HttpError

CONFIG_PATH = os.path.join(os.path.dirname(__file__), 'config.json')


def load_config():
    p = CONFIG_PATH
    if not os.path.exists(p):
        p_example = os.path.join(os.path.dirname(__file__), 'config.example.json')
        with open(p_example, 'r', encoding='utf8') as f:
            return json.load(f)
    with open(p, 'r', encoding='utf8') as f:
        return json.load(f)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--auth', action='store_true', help='Lancer l\'authentification OAuth initiale')
    parser.add_argument('--update', action='store_true', help='Mettre à jour la playlist DayZic')
    args = parser.parse_args()

    config = load_config()
    mgr = YouTubePlaylistManager(scopes=['https://www.googleapis.com/auth/youtube'])

    if args.auth:
        mgr.authenticate(interactive=True)
        print('Authentification terminée. token.json créé.')
        return

    if args.update:
        try:
            mgr.authenticate()
            playlist_id = mgr.get_or_create_playlist(config['playlist_name'])
            candidates = mgr.build_candidate_list(config)
            mgr.replace_playlist_items(playlist_id, candidates)
            state = mgr.load_learning_state()
            playlist_seconds = int(state.get('last_playlist_duration_seconds') or 0)
            playlist_url = f'https://music.youtube.com/playlist?list={playlist_id}'
            if playlist_seconds:
                hours, remainder = divmod(playlist_seconds, 3600)
                minutes = remainder // 60
                duration_text = f"{hours}h{minutes:02d}" if hours else f"{minutes} min"
                print(f"Playlist '{config['playlist_name']}' mise à jour avec {len(candidates)} éléments pour environ {duration_text}.")
            else:
                print(f"Playlist '{config['playlist_name']}' mise à jour avec {len(candidates)} éléments.")
            print(f'URL directe: {playlist_url}')
        except HttpError as error:
            error_text = error.content.decode('utf-8', errors='ignore') if getattr(error, 'content', None) else str(error)
            if 'accessNotConfigured' in error_text or 'YouTube Data API v3 has not been used' in error_text:
                raise SystemExit(
                    'YouTube Data API v3 n\'est pas activée sur ce projet Google Cloud. Activez-la dans APIs et services > Bibliothèque, puis attendez quelques minutes et relancez python main.py --update.'
                ) from error
            if 'quotaExceeded' in error_text or 'youtube.quota' in error_text:
                raise SystemExit(
                    'Quota YouTube API dépassé pour aujourd\'hui. Réduisez le nombre d\'appels, attendez la réinitialisation du quota (généralement le lendemain), puis relancez python main.py --update.'
                ) from error
            raise
        return

    parser.print_help()


if __name__ == '__main__':
    main()
