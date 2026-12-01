import requests
import configparser
from dotenv import load_dotenv
import os


def adduser(name):
    """Add a streamer to streamers.ini.

    Returns 0 on success, 1 if the Twitch user does not exist (or the API call
    failed), 2 if the streamer is already in the list.
    """
    load_dotenv()

    config = configparser.ConfigParser()
    config.read('streamers.ini')

    nam = config['DEFAULT'].get('names', '')
    existing = [n.strip().lower() for n in nam.split(',') if n.strip()]

    if name.lower() in existing:
        return 2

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
    except requests.RequestException as e:
        print(f"Error contacting Twitch: {e}")
        return 1

    if response.status_code != 200 or not response.json().get('data'):
        return 1

    existing.append(name.lower())
    config['DEFAULT']['names'] = ','.join(existing)
    config['DEFAULT'].setdefault('muted', '')

    try:
        with open('streamers.ini', 'w') as configfile:
            config.write(configfile)
    except Exception as e:
        print(f"Error writing to file: {e}")
        return 1

    return 0
