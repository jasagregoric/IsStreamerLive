# IsStreamerLive

IsStreamerLive is a Twitch streamer monitoring application built with Python and Tkinter. It checks if specified streamers are live and displays alerts. You can add, delete, mute, and view information about streamers.

## Features

- **Live Status Monitoring**: Checks every 10 seconds which streamers are live, with game, viewer count and uptime. Live streamers are listed first.
- **Live Alerts**: A notification card appears in the top-right corner when a streamer goes live. Click it to open the stream.
- **Streamer Management**: Add, remove, and mute streamers. Muted streamers don't trigger alerts.
- **Streamer Info**: View the current game, stream title, tags, viewers and uptime, or the last stream's details when offline.
- **Dark UI**: Avatars, a right-click menu and keyboard shortcuts.

### Shortcuts

| Action | How |
| --- | --- |
| Add streamer | Type a username and press <kbd>Enter</kbd> |
| Show info | Double-click a row or press <kbd>Enter</kbd> |
| Remove streamer | <kbd>Delete</kbd> |
| More actions | Right-click a row |

## Requirements

- Python 3.7 or higher
- Required Python packages:
  - `requests`
  - `python-dotenv`
  - `Pillow`
  - `configparser`
  - `tkinter` (should be included with Python)

## Setup

1. **Clone the repository**

    ```bash
    git clone https://github.com/jasagregoric/IsStreamerLive.git
    cd IsStreamerLive
    ```

2. **Create a `.env` file**

    ```bash
    touch .env
    ```

    Add your Twitch API credentials to the `.env` file:

    ```env
    client_id=your_twitch_client_id
    api_key=your_twitch_api_key
    ```

## Usage

Run the application:

```bash
python main.py
