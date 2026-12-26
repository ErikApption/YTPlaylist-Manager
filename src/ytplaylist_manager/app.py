"""Streamlit UI for the YouTube Playlist Manager.

Run with:
    poetry run streamlit run src/ytplaylist_manager/app.py

Layout:
    * "Browse reference" tab: all videos of the selected reference playlist in a
      virtually scrolled table, with one checkbox column per configured playlist
      to add/remove the video there.
    * One tab per configured playlist: its videos, with per-video removal and a
      "clear entire playlist" action.
"""

from __future__ import annotations

import os
import time

import pandas as pd
import streamlit as st

from ytplaylist_manager.auth import (
    AuthError,
    clear_credentials,
    get_credentials,
    has_cached_credentials,
)
from ytplaylist_manager.config import AppConfig, ConfigError, load_config
from ytplaylist_manager.worker import PlaylistWorker
from ytplaylist_manager.youtube import VideoItem, YouTubeClient, YouTubeError

st.set_page_config(page_title="YT Playlist Manager", page_icon="🎬", layout="wide")

BROWSE_TAB = "Browse reference"
FIXED_COLUMNS = ("Thumbnail", "Title", "Channel", "Open")
# Fixed table column widths in pixels. Title and Channel have no fixed width, so Streamlit
# shares the remaining space between them and the table fits the window without
# horizontal scrolling.
THUMBNAIL_WIDTH = 200
TARGET_WIDTH = 100
CLEAR_ALL = "__all__"  # confirm_clear value for "clear every target playlist"


# --------------------------------------------------------------------------
# Cached resources
# --------------------------------------------------------------------------
@st.cache_resource(show_spinner=False)
def _load_config() -> AppConfig:
    return load_config()


@st.cache_resource(show_spinner="Connecting to YouTube...")
def _get_client() -> YouTubeClient:
    # In Docker there is no browser, so sign-in happens beforehand (README).
    interactive = os.environ.get("YTPLAYLIST_INTERACTIVE_AUTH", "1") != "0"
    return YouTubeClient(get_credentials(interactive=interactive, open_browser=True))


@st.cache_data(show_spinner="Looking up playlists...", ttl=600)
def _resolve_ids(names: tuple[str, ...]) -> dict[str, str]:
    return _get_client().resolve_playlist_ids(list(names))


@st.cache_data(show_spinner="Loading reference playlist...", ttl=300)
def _fetch_reference(playlist_id: str) -> list[VideoItem]:
    """All videos of a reference playlist (first occurrence of each video)."""
    seen: set[str] = set()
    videos: list[VideoItem] = []
    for video in _get_client().list_all_videos(playlist_id):
        if video.video_id not in seen:
            seen.add(video.video_id)
            videos.append(video)
    return videos


def _worker_client() -> YouTubeClient:
    """Create the worker thread's own client from the cached token (no browser)."""
    return YouTubeClient(get_credentials(interactive=False))


def _get_worker() -> PlaylistWorker:
    if "worker" not in st.session_state:
        st.session_state["worker"] = PlaylistWorker(_worker_client)
    return st.session_state["worker"]


# --------------------------------------------------------------------------
# Session state helpers
# --------------------------------------------------------------------------
def _init_state() -> None:
    st.session_state.setdefault("confirm_clear", None)  # playlist id awaiting confirmation
    st.session_state.setdefault("errors", [])  # background failures not yet dismissed
    st.session_state.setdefault("browse_version", 0)  # bumps to rebuild the table
    st.session_state.setdefault("browse_ctx", None)  # what the table currently shows


# --------------------------------------------------------------------------
# Sidebar
# --------------------------------------------------------------------------
def _sidebar(config: AppConfig) -> str:
    """Render the sidebar and return the selected reference playlist name."""
    st.sidebar.header("Reference playlist")
    ref_name = st.sidebar.selectbox("Browse videos from", config.reference_playlists)

    st.sidebar.divider()
    st.sidebar.subheader("Account")
    if has_cached_credentials():
        st.sidebar.success("Authorized")
    else:
        st.sidebar.info("Not yet authorized. The first API call opens a browser.")
    if st.sidebar.button("Sign out / clear token"):
        clear_credentials()
        _get_client.clear()
        st.sidebar.success("Token cleared. Rerun to re-authorize.")

    st.sidebar.caption("Adding or removing a video costs ~50 quota units (10,000/day default).")

    # Streamlit leaves ~6rem of padding under the page content; trim it. The rule lives in
    # the sidebar so it never changes the layout of the main area.
    st.sidebar.markdown(
        "<style>[data-testid='stMainBlockContainer']{padding-bottom:1rem;}</style>",
        unsafe_allow_html=True,
    )
    return ref_name


# --------------------------------------------------------------------------
# Browse tab
# --------------------------------------------------------------------------
def _clear_all_controls(targets: dict[str, str], worker: PlaylistWorker) -> None:
    """Button (with confirmation) that removes every video from every target playlist."""
    counts = {name: len(worker.items(pid)) for name, pid in targets.items()}
    total = sum(counts.values())
    busy = any(worker.playlist_busy(pid) for pid in targets.values())

    if st.session_state["confirm_clear"] == CLEAR_ALL:
        breakdown = ", ".join(f"{name}: {n}" for name, n in counts.items())
        st.warning(
            f"This removes {total} videos currently in your target playlists ({breakdown}), "
            f"about {total * 50} quota units. It cannot be undone."
        )
        yes, no, _ = st.columns([1, 1, 3])
        if yes.button("Yes, clear all", type="primary", key="clear_all_yes"):
            st.session_state["confirm_clear"] = None
            for name, playlist_id in targets.items():
                worker.clear(playlist_id, name)
            st.rerun()
        if no.button("Cancel", key="clear_all_no"):
            st.session_state["confirm_clear"] = None
            st.rerun()
    elif st.button(
        "Remove all videos from all target playlists",
        disabled=busy or total == 0,
        key="clear_all_start",
    ):
        st.session_state["confirm_clear"] = CLEAR_ALL
        st.rerun()


def _target_columns(targets: dict[str, str]) -> dict[str, str]:
    """Map table column label -> playlist id (labels must not clash with fixed columns)."""
    return {
        (name if name not in FIXED_COLUMNS else f"{name} (playlist)"): playlist_id
        for name, playlist_id in targets.items()
    }


def _shown_membership(
    videos: list[VideoItem],
    columns: dict[str, str],
    base: dict[str, set[str]],
    edited_rows: dict,
) -> dict[str, set[str]]:
    """Membership as displayed: the table's base state with the user's edits applied."""
    shown = {playlist_id: set(base[playlist_id]) for playlist_id in columns.values()}
    for row, changes in edited_rows.items():
        video_id = videos[int(row)].video_id
        for label, value in changes.items():
            playlist_id = columns.get(label)
            if playlist_id is None:
                continue
            if value:
                shown[playlist_id].add(video_id)
            else:
                shown[playlist_id].discard(video_id)
    return shown


def _plan_changes(
    videos: list[VideoItem],
    shown: dict[str, set[str]],
    current: dict[str, set[str]],
) -> list[tuple[str, str, VideoItem]]:
    """Differences between what the table shows and the app state: (op, playlist id, video)."""
    plan: list[tuple[str, str, VideoItem]] = []
    for video in videos:
        for playlist_id, wanted in shown.items():
            want, have = video.video_id in wanted, video.video_id in current[playlist_id]
            if want and not have:
                plan.append(("add", playlist_id, video))
            elif have and not want:
                plan.append(("remove", playlist_id, video))
    return plan


def _on_table_edit(editor_key: str) -> None:
    """Callback: send the user's checkbox changes to the background worker."""
    ctx = st.session_state["browse_ctx"]
    if ctx is None:
        return
    worker = _get_worker()
    edited = st.session_state.get(editor_key, {}).get("edited_rows", {})
    shown = _shown_membership(ctx["videos"], ctx["columns"], ctx["base"], edited)
    current = {pid: set(worker.membership(pid)) for pid in ctx["names"]}
    for op, playlist_id, video in _plan_changes(ctx["videos"], shown, current):
        if worker.is_pending(playlist_id, video.video_id):
            continue  # a change for this cell is still in flight; the table resyncs after
        name = ctx["names"][playlist_id]
        if op == "add":
            worker.add(playlist_id, name, video)
        else:
            worker.remove_video(playlist_id, name, video)


def _browse_tab(ref_id: str, targets: dict[str, str], worker: PlaylistWorker) -> None:
    with st.container():
        _clear_all_controls(targets, worker)

    if st.button("Reload reference playlist", key="reload_reference"):
        _fetch_reference.clear()
        st.rerun()

    try:
        videos = _fetch_reference(ref_id)
    except (YouTubeError, AuthError) as exc:
        st.error(f"Could not load reference playlist: {exc}")
        return
    if not videos:
        st.info("This playlist has no (accessible) videos.")
        return

    columns = _target_columns(targets)
    names = {playlist_id: name for name, playlist_id in targets.items()}
    video_ids = {v.video_id for v in videos}
    current = {pid: set(worker.membership(pid)) & video_ids for pid in targets.values()}
    order = [v.video_id for v in videos]

    ctx = st.session_state["browse_ctx"]
    editor_key = f"browse_editor_{st.session_state['browse_version']}"

    rebuild = (
        ctx is None
        or ctx["ref_id"] != ref_id
        or ctx["order"] != order
        or ctx["columns"] != columns
    )
    if not rebuild and worker.pending_count == 0:
        # Nothing in flight: if the table disagrees with the app state (a failed change was
        # rolled back, or a video was removed in another tab), rebuild it from the state.
        edited = st.session_state.get(editor_key, {}).get("edited_rows", {})
        shown = _shown_membership(videos, columns, ctx["base"], edited)
        rebuild = any(shown[pid] != current[pid] for pid in targets.values())

    if rebuild:
        st.session_state["browse_version"] += 1
        editor_key = f"browse_editor_{st.session_state['browse_version']}"
        ctx = {
            "ref_id": ref_id,
            "order": order,
            "columns": columns,
            "base": current,
            "videos": videos,
            "names": names,
        }
        st.session_state["browse_ctx"] = ctx

    base = ctx["base"]
    frame = pd.DataFrame(
        {
            "Thumbnail": [v.thumbnail_url for v in videos],
            "Title": [v.title for v in videos],
            "Channel": [v.channel_title for v in videos],
            "Open": [v.watch_url for v in videos],
            **{
                label: [v.video_id in base[playlist_id] for v in videos]
                for label, playlist_id in columns.items()
            },
        }
    )
    st.caption(f"{len(videos)} videos. Tick a playlist column to add the video, untick to remove.")
    st.data_editor(
        frame,
        key=editor_key,
        hide_index=True,
        height=700,
        row_height=112,
        disabled=list(FIXED_COLUMNS),
        column_config={
            "Thumbnail": st.column_config.ImageColumn("Thumbnail", width=THUMBNAIL_WIDTH),
            "Title": st.column_config.TextColumn("Title"),
            "Channel": st.column_config.TextColumn("Channel"),
            "Open": st.column_config.LinkColumn("Open", width=60, display_text="▶"),
            **{
                label: st.column_config.CheckboxColumn(label, width=TARGET_WIDTH)
                for label in columns
            },
        },
        on_change=_on_table_edit,
        args=(editor_key,),
    )


# --------------------------------------------------------------------------
# Playlist tabs
# --------------------------------------------------------------------------
def _playlist_tab(name: str, playlist_id: str, worker: PlaylistWorker) -> None:
    items = worker.items(playlist_id)
    busy = worker.playlist_busy(playlist_id)

    top_left, top_right = st.columns([3, 1])
    top_left.markdown(f"**{len(items)} videos**" + ("  ⏳ updating..." if busy else ""))
    if top_right.button("Reload", key=f"reload_{playlist_id}", disabled=busy):
        worker.drop(playlist_id)
        st.rerun()

    if st.session_state["confirm_clear"] == playlist_id:
        st.warning(
            f"This removes all videos from '{name}' "
            f"(about {len(items) * 50} quota units). It cannot be undone."
        )
        yes, no, _ = st.columns([1, 1, 3])
        if yes.button("Yes, clear it", type="primary", key=f"clear_yes_{playlist_id}"):
            st.session_state["confirm_clear"] = None
            worker.clear(playlist_id, name)
            st.rerun()
        if no.button("Cancel", key=f"clear_no_{playlist_id}"):
            st.session_state["confirm_clear"] = None
            st.rerun()
    elif st.button(
        "Clear entire playlist", disabled=busy or not items, key=f"clear_{playlist_id}"
    ):
        st.session_state["confirm_clear"] = playlist_id
        st.rerun()

    st.divider()
    if not items:
        st.info("This playlist is empty.")
    for video in items:
        cols = st.columns([1, 3, 1])
        with cols[0]:
            if video.thumbnail_url:
                st.image(video.thumbnail_url, width="stretch")
        with cols[1]:
            st.markdown(f"**[{video.title}]({video.watch_url})**")
            if video.channel_title:
                st.caption(video.channel_title)
        with cols[2]:
            pending = worker.is_pending(playlist_id, video.video_id)
            if st.button(
                "⏳" if pending else "Remove",
                key=f"rm_{playlist_id}_{video.playlist_item_id}",
                disabled=pending,
            ):
                worker.remove_video(playlist_id, name, video)
                st.rerun()
        st.divider()


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------
def _render_summary(targets: dict[str, str], worker: PlaylistWorker) -> None:
    """One box per target playlist: number of videos and total length in hours."""
    st.subheader("Summary")
    for column, (name, playlist_id) in zip(st.columns(len(targets)), targets.items(), strict=True):
        items = worker.items(playlist_id)
        known = [v.duration_seconds for v in items if v.duration_seconds is not None]
        unknown = len(items) - len(known)
        hours = sum(known) / 3600
        note = f"{unknown} video(s) with unknown length are not counted." if unknown else None
        with column:
            st.metric(name, f"{len(items)} videos · {hours:.1f} h", border=True, help=note)


def _show_background_errors(worker: PlaylistWorker, slot) -> None:
    """Render errors inside a fixed container so other elements never shift position."""
    st.session_state["errors"].extend(worker.drain_errors())
    with slot:
        if st.session_state["errors"]:
            for message in st.session_state["errors"]:
                st.error(message)
            if st.button("Dismiss errors"):
                st.session_state["errors"] = []
                st.rerun()


def main() -> None:
    _init_state()
    st.title("🎬 YouTube Playlist Manager")

    try:
        config = _load_config()
    except ConfigError as exc:
        st.error(str(exc))
        st.stop()

    if not config.reference_playlists:
        st.error("No reference playlists configured.")
        st.stop()
    if not config.target_playlists:
        st.error("No playlists configured under 'target_playlists'.")
        st.stop()

    ref_name = _sidebar(config)

    try:
        ids = _resolve_ids(tuple(config.all_playlist_names))
    except (YouTubeError, AuthError) as exc:
        st.error(str(exc))
        if st.button("Retry lookup"):
            _resolve_ids.clear()
            st.rerun()
        st.stop()

    ids_by_key = {name.casefold(): pid for name, pid in ids.items()}
    ref_id = ids_by_key[ref_name.casefold()]
    targets = {name: ids_by_key[name.casefold()] for name in config.target_playlists}

    worker = _get_worker()

    # Load playlists that have no local copy yet (first run, or after Reload).
    try:
        for playlist_id in targets.values():
            if not worker.has(playlist_id):
                with st.spinner("Loading playlists..."):
                    worker.set_contents(playlist_id, _get_client().list_all_videos(playlist_id))
    except (YouTubeError, AuthError) as exc:
        st.error(f"Could not load playlist contents: {exc}")
        st.stop()

    # These two slots always exist, so the tabs below keep the same position in the page.
    # Elements that appear or disappear above the table make Streamlit rebuild it, which
    # resets its scroll position.
    status_slot = st.empty()
    errors_slot = st.container()
    _show_background_errors(worker, errors_slot)
    if worker.pending_count:
        status_slot.caption(f"⏳ {worker.pending_count} change(s) being sent to YouTube...")

    # key + on_change keep the selected tab across reruns (otherwise it resets to the first).
    tabs = st.tabs([BROWSE_TAB, *targets], key="main_tabs", on_change="rerun")
    with tabs[0]:
        _browse_tab(ref_id, targets, worker)
    for tab, (name, playlist_id) in zip(tabs[1:], targets.items(), strict=True):
        with tab:
            _playlist_tab(name, playlist_id, worker)

    _render_summary(targets, worker)

    # Poll while changes are in flight so the UI settles without user input.
    if worker.pending_count:
        time.sleep(0.7)
        st.rerun()


if __name__ == "__main__":
    main()
