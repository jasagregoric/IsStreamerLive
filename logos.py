import requests
import configparser
from dotenv import load_dotenv
import os

LOGO_DIR = os.path.join('assets', 'logos')


def logo_path(name):
    return os.path.join(LOGO_DIR, name.lower() + '.jpg')


def download_image(url, save_as):
    response = requests.get(url, timeout=10)
    response.raise_for_status()
    os.makedirs(os.path.dirname(save_as), exist_ok=True)
    with open(save_as, 'wb') as file:
        file.write(response.content)


def get_logo(name):
    """Download the streamer's profile picture. Returns the path, or None on failure."""
    load_dotenv()
    try:
        response = requests.get(
            'https://api.twitch.tv/helix/users',
            params={'login': name},
            headers={
                'Authorization': 'Bearer ' + os.getenv('api_key'),
                'Client-Id': os.getenv('client_id'),
            },
            timeout=10,
        )
        response.raise_for_status()
        users = response.json().get('data', [])
        if not users or not users[0].get('profile_image_url'):
            return None
        save_as = logo_path(name)
        download_image(users[0]['profile_image_url'], save_as)
        return save_as
    except Exception as e:
        print(f"Could not download logo for {name}: {e}")
        return None


def ensure_logo(name):
    """Return the path to the streamer's logo, downloading it if missing."""
    path = logo_path(name)
    if os.path.exists(path):
        return path
    return get_logo(name)


def get_logos():
    config = configparser.ConfigParser()
    config.read('streamers.ini')
    names = config['DEFAULT'].get('names', '')
    for name in [n.strip() for n in names.split(',') if n.strip()]:
        ensure_logo(name)
