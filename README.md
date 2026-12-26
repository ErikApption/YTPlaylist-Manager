# YTPlaylist-Manager

A small [Streamlit](https://streamlit.io/) app to manage YouTube playlists. You
configure a set of **reference** playlists (videos you browse) and a set of
**target** playlists (where you collect videos). The app previews reference
videos with thumbnails in one scrolling table with a checkbox column per target
playlist to add or remove the video, using the **YouTube Data API v3**.

## Features

- YAML-configured reference and target playlists
- Thumbnail previews with channel name and a link to watch
- One virtually scrolled table of the reference playlist, with a checkbox column
  per target playlist (tick to add, untick to remove)
- One tab per target playlist to review it, remove single videos, or clear it
- The whole reference playlist is loaded at once (1 quota unit per 50 videos, cached)
- Changes are applied instantly in the UI and sent to YouTube by a background
  worker (failures are rolled back and shown). Use **Reload** on a playlist tab
  to re-read it from YouTube.
- OAuth token cached locally so you authorize only once

## Requirements

- Python 3.10+
- [Poetry](https://python-poetry.org/) 2.x
- A Google account and a Google Cloud project with the YouTube Data API v3
  enabled

## 1. Install

```bash
poetry install
```

## 2. Create the OAuth credential (one time)

The app changes playlists on your behalf, so it needs an OAuth 2.0 client from
your own Google Cloud project. An API key is not enough. Creating a project and
using the API is free.

> Google renames Cloud Console menus from time to time. If a label below does
> not match, search for it in the console's search bar.

### 2.1 Create a project

1. Open the [Google Cloud Console](https://console.cloud.google.com/) and sign
   in with the Google account that owns the playlists.
2. Click the project picker at the top, then **New project**. Name it, for
   example, `yt-playlist-manager`, and click **Create**.
3. Make sure the new project is selected in the picker.

### 2.2 Enable the YouTube Data API v3

1. Go to **APIs & Services → Library**.
2. Search for **YouTube Data API v3**, open it, and click **Enable**.

### 2.3 Configure the OAuth consent screen

This is called **Google Auth Platform** in newer consoles, and **OAuth consent
screen** in older ones.

1. Open **APIs & Services → OAuth consent screen** and click **Get started**
   (or **Configure consent screen**).
2. App name: anything, for example `YT Playlist Manager`. User support email
   and developer contact email: your own address.
3. Audience / user type: choose **External**. (**Internal** is only available
   inside a Google Workspace organization.)
4. Finish the wizard. Leave the publishing status as **Testing**.
5. Open **Audience** (or **Test users**) and click **Add users**. Add the
   Google account that owns the playlists. Only listed test users can
   authorize the app.
6. Optional: under **Data Access** (or **Scopes**), add
   `https://www.googleapis.com/auth/youtube`. The app requests this scope at
   sign-in either way.

### 2.4 Create the OAuth client

1. Go to **APIs & Services → Credentials**
   (or **Google Auth Platform → Clients**).
2. Click **Create credentials → OAuth client ID** (or **Create client**).
3. Application type: **Desktop app**. Name it anything.
4. Click **Create**, then **Download JSON**.
5. Save the file as `client_secret.json` in the project root, next to
   `pyproject.toml`.

Keep this file private. It is git-ignored, and you should not share it or
commit it.

### 2.5 First sign-in

The first time the app calls the API (or when you run
`poetry run ytplaylist-manager auth`), a browser opens:

1. Choose the account you added as a test user.
2. Google shows **"Google hasn't verified this app"**. This is expected for
   your own project in Testing mode. Click **Advanced → Go to
   YT Playlist Manager (unsafe)**.
3. Allow access to manage your YouTube account.

The resulting token is saved to `token.json` (git-ignored) so you only sign in
once. Delete it with `poetry run ytplaylist-manager logout`.

### Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `Missing OAuth client secrets file` | `client_secret.json` is not in the project root. |
| `Error 403: access_denied` at sign-in | The account is not listed as a test user. Add it under Audience / Test users. |
| `accessNotConfigured` or "API has not been used" | YouTube Data API v3 is not enabled in the project that owns the client. See 2.2. |
| Asked to sign in again after about 7 days | In Testing mode Google expires refresh tokens after 7 days. Sign in again, or publish the app (see below). |
| `quotaExceeded` | The 10,000 units/day quota is used up. It resets at midnight Pacific time. |
| Browser does not open (remote or headless machine) | Run the app on your own machine. The sign-in redirects to `localhost` on the machine that runs it. |

**Avoiding the 7-day expiry:** on the consent screen, change the publishing
status from **Testing** to **In production**. You do not need to submit the app
for verification for personal use. You will keep seeing the "unverified app"
warning, and Google may limit the app to 100 users, which does not matter here.

`client_secret.json`, `token.json`, and `config.yaml` are all git-ignored.

## 3. Configure your playlists

```bash
cp config.example.yaml config.yaml
```

Edit `config.yaml` and list your playlists by **title**. The app looks up the
IDs by listing the playlists of the authorized account (about 1 quota unit per
50 playlists, cached for 10 minutes). Rules:

- Every named playlist must exist on the authorized account.
- Matching ignores letter case. Titles must be unique among your playlists.
- "Watch Later", "Liked videos" and playlists owned by other channels cannot be
  found this way.

You can validate your config at any time:

```bash
poetry run ytplaylist-manager check
```

## 4. Authorize (optional, happens automatically on first use)

```bash
poetry run ytplaylist-manager auth          # opens a browser
poetry run ytplaylist-manager auth --no-browser   # prints the URL; redirect goes to localhost:8080
```

## 5. Run the app

```bash
poetry run ytplaylist-manager run
# or directly:
poetry run streamlit run src/ytplaylist_manager/app.py
```

Pick a reference playlist in the sidebar and scroll its videos in the table. Each
target playlist has a checkbox column: tick a box to add the video there, untick
it to remove it. Each target playlist also has its own tab, with a Remove button per video and a confirmed
**Clear entire playlist** action.

## Run with Docker

Images are published to the GitHub Container Registry by the
`.github/workflows/docker-publish.yml` workflow:

- every push to `main` publishes `ghcr.io/erikapption/ytplaylist-manager:latest`
- a tag such as `v1.2.0` publishes `1.2.0` and `1.2`
- every image also gets a `sha-<commit>` tag
- pull requests only build the image, they do not publish it

Images are built for `linux/amd64` and `linux/arm64`.

The container keeps no secrets. It reads `config.yaml`, `client_secret.json`
and `token.json` from a directory you mount at `/data`.

### 1. Prepare the data directory

```bash
mkdir -p ~/ytplaylist-data
cp config.yaml client_secret.json ~/ytplaylist-data/
# The container runs as UID 1000 and writes token.json there.
sudo chown -R 1000:1000 ~/ytplaylist-data
```

### 2. Sign in once

There is no browser in the container, so the app cannot sign in by itself.
Either copy a `token.json` you already created locally into the data
directory, or run the sign-in from the container:

```bash
docker run --rm -it -p 8080:8080 -v ~/ytplaylist-data:/data \
  ghcr.io/erikapption/ytplaylist-manager:latest auth --no-browser
```

Open the printed URL in a browser on the **same machine** that runs Docker.
Google redirects to `http://localhost:8080`, which reaches the container
through the published port. When it finishes, `token.json` is in the data
directory.

### 3. Run the app

```bash
docker run -d --name ytplaylist-manager -p 8501:8501 \
  -v ~/ytplaylist-data:/data \
  ghcr.io/erikapption/ytplaylist-manager:latest
```

Open http://localhost:8501.

The app has no login of its own: anyone who can reach port 8501 can change your
playlists. Keep it on your machine or a trusted network.

### Docker Compose

Save this as `compose.yaml` in an empty directory:

```yaml
services:
  ytplaylist-manager:
    image: ghcr.io/erikapption/ytplaylist-manager:latest
    restart: unless-stopped
    ports:
      # Only reachable from this machine. The app has no login of its own.
      - "127.0.0.1:8501:8501"
    volumes:
      # Holds config.yaml, client_secret.json and token.json.
      - ./data:/data
```

Then, from that directory:

```bash
mkdir data
cp /path/to/config.yaml /path/to/client_secret.json data/
sudo chown -R 1000:1000 data

# Sign in once (prints a URL; open it in a browser on this machine).
docker compose run --rm -p 127.0.0.1:8080:8080 ytplaylist-manager auth --no-browser

# Start the app in the background, then open http://localhost:8501
docker compose up -d
```

Other useful commands:

```bash
docker compose logs -f                                   # follow the logs
docker compose run --rm ytplaylist-manager check         # validate config.yaml
docker compose pull && docker compose up -d              # update to the latest image
docker compose down                                      # stop and remove the container
```

To reach the app from other devices on your network, change the port line to
`"8501:8501"`. Only do this on a network you trust.

### Build locally

```bash
docker build -t ytplaylist-manager .
```

### Package visibility

The first published image is private. To pull it without logging in, open
the package on GitHub (*your profile → Packages → ytplaylist-manager →
Package settings*) and change its visibility to public. Otherwise run
`docker login ghcr.io` with a token that has the `read:packages` scope.

## CLI commands

| Command                              | Description                                 |
| ------------------------------------ | ------------------------------------------- |
| `ytplaylist-manager run`             | Launch the Streamlit app (default)          |
| `ytplaylist-manager auth`            | Run the OAuth flow and cache a token        |
| `ytplaylist-manager logout`          | Delete the cached token                     |
| `ytplaylist-manager check`           | Validate `config.yaml` and list playlists   |

## API quota

The YouTube Data API grants 10,000 units/day by default. Read/list calls cost
~1 unit; each copy (insert) costs ~50 units. The app caches reads for a few minutes to keep usage low.

## Project layout

```
src/ytplaylist_manager/
  config.py    # Load & validate config.yaml (pydantic)
  auth.py      # OAuth 2.0 flow + token.json caching
  youtube.py   # YouTube Data API v3 wrapper
  app.py       # Streamlit UI
  cli.py       # run / auth / logout / check commands
  worker.py    # background thread for API writes
  paths.py     # data directory (YTPLAYLIST_DATA_DIR)
```
