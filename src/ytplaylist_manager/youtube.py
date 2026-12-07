"""Thin wrapper around the YouTube Data API v3 for playlist operations.

Only the handful of operations this app needs are implemented:

* list the items (videos) of a playlist, with paging and thumbnails
* insert a video into a playlist (the "copy" action)
* remove a playlist item
* resolve a playlist's title/metadata

Quota note: read operations (``*.list``) cost ~1 unit each, while writes
(``playlistItems.insert``/``delete``) cost ~50 units each against the default
10,000 units/day project quota.
"""

from __future__ import annotations

from dataclasses import dataclass

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

API_SERVICE_NAME = "youtube"
API_VERSION = "v3"


@dataclass(frozen=True)
class VideoItem:
    """A single video within a playlist."""

    playlist_item_id: str
    """ID of the playlistItem resource (needed to delete it)."""
    video_id: str
    title: str
    channel_title: str
    thumbnail_url: str
    position: int

    @property
    def watch_url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.video_id}"


class YouTubeError(Exception):
    """Raised when a YouTube Data API call fails."""


class YouTubeClient:
    """Convenience wrapper over the googleapiclient YouTube resource."""

    def __init__(self, credentials) -> None:
        self._service = build(
            API_SERVICE_NAME,
            API_VERSION,
            credentials=credentials,
            cache_discovery=False,
        )

    # -- reads ---------------------------------------------------------------

    def list_my_playlists(self) -> list[tuple[str, str]]:
        """Return ``(title, id)`` for every playlist of the authorized account."""
        playlists: list[tuple[str, str]] = []
        page_token: str | None = None
        while True:
            try:
                resp = (
                    self._service.playlists()
                    .list(
                        part="snippet",
                        mine=True,
                        maxResults=50,
                        pageToken=page_token,
                    )
                    .execute()
                )
            except HttpError as exc:
                raise YouTubeError(_format_http_error(exc)) from exc

            for item in resp.get("items", []):
                playlists.append((item["snippet"]["title"], item["id"]))

            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        return playlists

    def resolve_playlist_ids(self, names: list[str]) -> dict[str, str]:
        """Map each configured playlist name to its ID (case-insensitive).

        Raises:
            YouTubeError: If a name is not found, or matches more than one
                playlist on the account.
        """
        by_title: dict[str, list[str]] = {}
        for title, playlist_id in self.list_my_playlists():
            by_title.setdefault(title.strip().casefold(), []).append(playlist_id)

        resolved: dict[str, str] = {}
        problems: list[str] = []
        for name in names:
            matches = by_title.get(name.casefold(), [])
            if not matches:
                problems.append(f"no playlist titled '{name}' on this account")
            elif len(matches) > 1:
                problems.append(
                    f"{len(matches)} playlists are titled '{name}'; rename one so titles are unique"
                )
            else:
                resolved[name] = matches[0]

        if problems:
            raise YouTubeError("Could not resolve playlists: " + "; ".join(problems))
        return resolved

    def list_playlist_videos(
        self,
        playlist_id: str,
        page_size: int = 25,
        page_token: str | None = None,
    ) -> tuple[list[VideoItem], str | None]:
        """Return one page of videos plus the next page token (or None).

        Args:
            playlist_id: The playlist to read.
            page_size: Items per page (1-50, clamped).
            page_token: Opaque token from a previous call for the next page.
        """
        page_size = max(1, min(page_size, 50))
        try:
            resp = (
                self._service.playlistItems()
                .list(
                    part="snippet,contentDetails",
                    playlistId=playlist_id,
                    maxResults=page_size,
                    pageToken=page_token,
                )
                .execute()
            )
        except HttpError as exc:
            raise YouTubeError(_format_http_error(exc)) from exc

        videos: list[VideoItem] = []
        for item in resp.get("items", []):
            snippet = item.get("snippet", {})
            content = item.get("contentDetails", {})
            video_id = content.get("videoId") or snippet.get("resourceId", {}).get(
                "videoId", ""
            )
            # Private/deleted videos may lack a usable snippet; skip them.
            if not video_id:
                continue
            videos.append(
                VideoItem(
                    playlist_item_id=item.get("id", ""),
                    video_id=video_id,
                    title=snippet.get("title", "(untitled)"),
                    channel_title=snippet.get("videoOwnerChannelTitle", "")
                    or snippet.get("channelTitle", ""),
                    thumbnail_url=_best_thumbnail(snippet.get("thumbnails", {})),
                    position=snippet.get("position", 0),
                )
            )

        return videos, resp.get("nextPageToken")

    def list_all_videos(self, playlist_id: str) -> list[VideoItem]:
        """Return every video of a playlist, following all pages."""
        videos: list[VideoItem] = []
        page_token: str | None = None
        while True:
            page, page_token = self.list_playlist_videos(playlist_id, 50, page_token)
            videos.extend(page)
            if not page_token:
                return videos

    def list_all_playlist_item_ids(self, playlist_id: str) -> list[str]:
        """Return the playlistItem ID of every entry, including unavailable videos."""
        item_ids: list[str] = []
        page_token: str | None = None
        while True:
            try:
                resp = (
                    self._service.playlistItems()
                    .list(
                        part="id",
                        playlistId=playlist_id,
                        maxResults=50,
                        pageToken=page_token,
                    )
                    .execute()
                )
            except HttpError as exc:
                raise YouTubeError(_format_http_error(exc)) from exc

            item_ids.extend(item["id"] for item in resp.get("items", []))
            page_token = resp.get("nextPageToken")
            if not page_token:
                return item_ids

    def get_all_video_ids(self, playlist_id: str) -> set[str]:
        """Return the set of all video IDs in a playlist (follows paging).

        Used for duplicate detection before inserting.
        """
        video_ids: set[str] = set()
        page_token: str | None = None
        while True:
            try:
                resp = (
                    self._service.playlistItems()
                    .list(
                        part="contentDetails",
                        playlistId=playlist_id,
                        maxResults=50,
                        pageToken=page_token,
                    )
                    .execute()
                )
            except HttpError as exc:
                raise YouTubeError(_format_http_error(exc)) from exc

            for item in resp.get("items", []):
                vid = item.get("contentDetails", {}).get("videoId")
                if vid:
                    video_ids.add(vid)

            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        return video_ids

    # -- writes --------------------------------------------------------------

    def add_video_to_playlist(self, playlist_id: str, video_id: str) -> str:
        """Insert a video into a playlist. Returns the new playlistItem ID."""
        body = {
            "snippet": {
                "playlistId": playlist_id,
                "resourceId": {"kind": "youtube#video", "videoId": video_id},
            }
        }
        try:
            resp = (
                self._service.playlistItems()
                .insert(part="snippet", body=body)
                .execute()
            )
        except HttpError as exc:
            raise YouTubeError(_format_http_error(exc)) from exc
        return resp.get("id", "")

    def remove_playlist_item(self, playlist_item_id: str) -> None:
        """Delete a playlistItem (removes the video from that playlist)."""
        try:
            self._service.playlistItems().delete(id=playlist_item_id).execute()
        except HttpError as exc:
            raise YouTubeError(_format_http_error(exc)) from exc


def _best_thumbnail(thumbnails: dict) -> str:
    """Pick a reasonable thumbnail URL from the snippet's thumbnails map."""
    for key in ("medium", "high", "standard", "default", "maxres"):
        if key in thumbnails and thumbnails[key].get("url"):
            return thumbnails[key]["url"]
    return ""


def _format_http_error(exc: HttpError) -> str:
    status = getattr(exc.resp, "status", "?")
    detail = ""
    try:
        detail = exc.error_details  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        detail = exc._get_reason() if hasattr(exc, "_get_reason") else str(exc)
    return f"YouTube API error (HTTP {status}): {detail}"
