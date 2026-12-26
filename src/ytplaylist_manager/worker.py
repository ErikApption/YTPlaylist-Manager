"""Background worker that applies playlist changes without blocking the UI.

Why this exists:
    * YouTube write calls take a noticeable moment, and re-reading a playlist
      right after a write often returns stale data (the API is eventually
      consistent).
    * So the UI works on a local copy of each playlist. A change is applied to
      that copy immediately (optimistic update) and queued for a single
      background thread that performs the API calls in order. If a call fails,
      the local change is rolled back and the error is reported.

This module does not import Streamlit, so it is safe to use from a thread.
"""

from __future__ import annotations

import queue
import threading
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import replace

from ytplaylist_manager.youtube import VideoItem, YouTubeClient

PLACEHOLDER_PREFIX = "pending:"


class PlaylistWorker:
    """Holds local playlist contents and applies changes through one thread."""

    def __init__(self, client_factory: Callable[[], YouTubeClient]) -> None:
        self._client_factory = client_factory
        self._client: YouTubeClient | None = None  # created inside the worker thread
        self._lock = threading.RLock()
        self._contents: dict[str, list[VideoItem]] = {}
        self._pending_pairs: set[tuple[str, str]] = set()  # (playlist id, video id)
        self._pending_by_playlist: Counter[str] = Counter()
        self._errors: list[str] = []
        self._queue: queue.Queue[Callable[[], None]] = queue.Queue()
        self._thread: threading.Thread | None = None

    # -- local contents --------------------------------------------------------

    def has(self, playlist_id: str) -> bool:
        with self._lock:
            return playlist_id in self._contents

    def set_contents(self, playlist_id: str, items: list[VideoItem]) -> None:
        with self._lock:
            self._contents[playlist_id] = list(items)

    def drop(self, playlist_id: str) -> None:
        """Forget the local copy so the caller reloads it from YouTube."""
        with self._lock:
            self._contents.pop(playlist_id, None)

    def items(self, playlist_id: str) -> list[VideoItem]:
        with self._lock:
            return list(self._contents.get(playlist_id, []))

    def membership(self, playlist_id: str) -> dict[str, list[str]]:
        """Map video id -> playlist item ids for the local copy of a playlist."""
        result: dict[str, list[str]] = {}
        for item in self.items(playlist_id):
            result.setdefault(item.video_id, []).append(item.playlist_item_id)
        return result

    # -- status ----------------------------------------------------------------

    def is_pending(self, playlist_id: str, video_id: str) -> bool:
        with self._lock:
            return (playlist_id, video_id) in self._pending_pairs

    def playlist_busy(self, playlist_id: str) -> bool:
        with self._lock:
            return self._pending_by_playlist[playlist_id] > 0

    @property
    def pending_count(self) -> int:
        with self._lock:
            return sum(self._pending_by_playlist.values())

    def drain_errors(self) -> list[str]:
        with self._lock:
            errors, self._errors = self._errors, []
        return errors

    # -- changes ---------------------------------------------------------------

    def add(self, playlist_id: str, playlist_name: str, video: VideoItem) -> None:
        """Add a video to a playlist (optimistically, then via the worker)."""
        placeholder = replace(
            video, playlist_item_id=f"{PLACEHOLDER_PREFIX}{uuid.uuid4().hex}", position=0
        )
        with self._lock:
            self._contents.setdefault(playlist_id, []).append(placeholder)

        def job() -> None:
            try:
                new_id = self._api().add_video_to_playlist(playlist_id, video.video_id)
            except Exception as exc:  # noqa: BLE001 - report every failure to the user
                with self._lock:
                    self._contents[playlist_id] = [
                        i
                        for i in self._contents.get(playlist_id, [])
                        if i.playlist_item_id != placeholder.playlist_item_id
                    ]
                self._report(f"Could not add '{video.title}' to '{playlist_name}': {exc}")
                return
            with self._lock:
                self._contents[playlist_id] = [
                    replace(i, playlist_item_id=new_id)
                    if i.playlist_item_id == placeholder.playlist_item_id
                    else i
                    for i in self._contents.get(playlist_id, [])
                ]

        self._submit(playlist_id, video.video_id, job)

    def remove_video(self, playlist_id: str, playlist_name: str, video: VideoItem) -> None:
        """Remove every entry of a video from a playlist."""
        with self._lock:
            current = self._contents.get(playlist_id, [])
            removed = [i for i in current if i.video_id == video.video_id]
            self._contents[playlist_id] = [i for i in current if i.video_id != video.video_id]

        def job() -> None:
            failed: list[VideoItem] = []
            first_error: Exception | None = None
            for item in removed:
                try:
                    self._api().remove_playlist_item(item.playlist_item_id)
                except Exception as exc:  # noqa: BLE001
                    failed.append(item)
                    first_error = first_error or exc
            if failed:
                with self._lock:
                    self._contents.setdefault(playlist_id, []).extend(failed)
                self._report(
                    f"Could not remove '{video.title}' from '{playlist_name}': {first_error}"
                )

        self._submit(playlist_id, video.video_id, job)

    def clear(self, playlist_id: str, playlist_name: str) -> int:
        """Remove the videos the app currently shows in a playlist.

        Only the local copy is used; nothing is re-read from YouTube. Videos
        whose add is still in flight stay in the playlist. Returns how many
        items will be removed.
        """
        with self._lock:
            current = self._contents.get(playlist_id, [])
            doomed = [i for i in current if not i.playlist_item_id.startswith(PLACEHOLDER_PREFIX)]
            self._contents[playlist_id] = [
                i for i in current if i.playlist_item_id.startswith(PLACEHOLDER_PREFIX)
            ]

        def job() -> None:
            removed = 0
            try:
                client = self._api()
                for item in doomed:
                    client.remove_playlist_item(item.playlist_item_id)
                    removed += 1
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    # Restore what was not removed, so the UI matches YouTube.
                    self._contents.setdefault(playlist_id, []).extend(doomed[removed:])
                self._report(
                    f"Clearing '{playlist_name}' stopped after {removed} of {len(doomed)} "
                    f"removals: {exc}"
                )

        self._submit(playlist_id, None, job)
        return len(doomed)

    # -- internals -------------------------------------------------------------

    def _api(self) -> YouTubeClient:
        # Called from the worker thread only, so the client is never shared.
        if self._client is None:
            self._client = self._client_factory()
        return self._client

    def _report(self, message: str) -> None:
        with self._lock:
            self._errors.append(message)

    def _submit(self, playlist_id: str, video_id: str | None, job: Callable[[], None]) -> None:
        with self._lock:
            if video_id is not None:
                self._pending_pairs.add((playlist_id, video_id))
            self._pending_by_playlist[playlist_id] += 1
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="yt-worker", daemon=True)
                self._thread.start()

        def wrapped() -> None:
            try:
                job()
            finally:
                with self._lock:
                    if video_id is not None:
                        self._pending_pairs.discard((playlist_id, video_id))
                    self._pending_by_playlist[playlist_id] -= 1

        self._queue.put(wrapped)

    def _run(self) -> None:
        while True:
            task = self._queue.get()
            try:
                task()
            except Exception as exc:  # noqa: BLE001 - never let the worker thread die
                self._report(f"Unexpected background error: {exc}")
            finally:
                self._queue.task_done()

    def wait_idle(self) -> None:
        """Block until all queued work is done (used by tests)."""
        self._queue.join()
