"""Streamlit UI for the YouTube Playlist Manager.

Run with:
    poetry run streamlit run src/ytplaylist_manager/app.py
"""

from __future__ import annotations

import streamlit as st

from ytplaylist_manager.auth import (
    AuthError,
    clear_credentials,
    get_credentials,
    has_cached_credentials,
)
from ytplaylist_manager.config import AppConfig, ConfigError, load_config
from ytplaylist_manager.youtube import VideoItem, YouTubeClient, YouTubeError

st.set_page_config(page_title="YT Playlist Manager", page_icon="🎬", layout="wide")


# --------------------------------------------------------------------------
# Cached resources
# --------------------------------------------------------------------------
@st.cache_resource(show_spinner=False)
def _load_config() -> AppConfig:
    return load_config()


@st.cache_resource(show_spinner="Connecting to YouTube...")
def _get_client() -> YouTubeClient:
    creds = get_credentials(interactive=True, open_browser=True)
    return YouTubeClient(creds)


@st.cache_data(show_spinner="Looking up playlists...", ttl=600)
def _resolve_ids(names: tuple[str, ...]) -> dict[str, str]:
    return _get_client().resolve_playlist_ids(list(names))


@st.cache_data(show_spinner=False, ttl=300)
def _fetch_page(
    playlist_id: str, page_size: int, page_token: str | None
) -> tuple[list[VideoItem], str | None]:
    client = _get_client()
    return client.list_playlist_videos(playlist_id, page_size, page_token)


@st.cache_data(show_spinner=False, ttl=300)
def _fetch_target_video_ids(playlist_id: str) -> set[str]:
    client = _get_client()
    return client.get_all_video_ids(playlist_id)


@st.cache_data(show_spinner="Loading target playlist...", ttl=300)
def _fetch_target_videos(playlist_id: str) -> list[VideoItem]:
    return _get_client().list_all_videos(playlist_id)


def _clear_target_caches() -> None:
    _fetch_target_video_ids.clear()
    _fetch_target_videos.clear()


# --------------------------------------------------------------------------
# Session state helpers
# --------------------------------------------------------------------------
def _init_state() -> None:
    st.session_state.setdefault("page_tokens", {})  # ref id -> {page_index: token}
    st.session_state.setdefault("page_index", {})  # ref id -> current page index


def _reset_paging(ref_id: str) -> None:
    st.session_state["page_tokens"][ref_id] = {0: None}
    st.session_state["page_index"][ref_id] = 0


# --------------------------------------------------------------------------
# UI sections
# --------------------------------------------------------------------------
def _sidebar(config: AppConfig) -> tuple[str, str]:
    """Render the sidebar and return the selected (reference, target) names."""
    st.sidebar.header("Playlists")

    if not config.reference_playlists:
        st.sidebar.error("No reference playlists configured.")
        st.stop()
    if not config.target_playlists:
        st.sidebar.error("No target playlists configured.")
        st.stop()

    ref_name = st.sidebar.selectbox("Reference (browse from)", config.reference_playlists)
    target_name = st.sidebar.selectbox("Target (copy into)", config.target_playlists)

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

    st.sidebar.caption("Writes cost ~50 quota units each (10,000/day default).")

    return ref_name, target_name


def _render_video(
    video: VideoItem,
    target_id: str,
    target_existing: set[str],
    skip_duplicates: bool,
) -> None:
    cols = st.columns([1, 3, 1])

    with cols[0]:
        if video.thumbnail_url:
            st.image(video.thumbnail_url, use_container_width=True)

    with cols[1]:
        st.markdown(f"**[{video.title}]({video.watch_url})**")
        if video.channel_title:
            st.caption(video.channel_title)

    with cols[2]:
        already_present = video.video_id in target_existing
        if already_present and skip_duplicates:
            st.button("Already added", key=f"dup_{video.video_id}", disabled=True)
        else:
            label = "Re-add" if already_present else "Copy →"
            if st.button(label, key=f"add_{video.video_id}", type="primary"):
                _do_copy(video, target_id)


def _do_copy(video: VideoItem, target_id: str) -> None:
    client = _get_client()
    try:
        client.add_video_to_playlist(target_id, video.video_id)
    except YouTubeError as exc:
        st.error(f"Failed to copy '{video.title}': {exc}")
        return
    # Invalidate the cached target contents so duplicate detection stays fresh.
    _clear_target_caches()
    st.toast(f"Copied '{video.title}' to target playlist", icon="✅")


def _pager(ref_id: str, next_token: str | None) -> None:
    page_index = st.session_state["page_index"][ref_id]
    tokens = st.session_state["page_tokens"][ref_id]

    col_prev, col_info, col_next = st.columns([1, 2, 1])

    with col_prev:
        if st.button("← Previous", disabled=page_index == 0, key=f"prev_{ref_id}"):
            st.session_state["page_index"][ref_id] = max(0, page_index - 1)
            st.rerun()

    with col_info:
        st.markdown(
            f"<div style='text-align:center'>Page {page_index + 1}</div>",
            unsafe_allow_html=True,
        )

    with col_next:
        if st.button("Next →", disabled=next_token is None, key=f"next_{ref_id}"):
            tokens[page_index + 1] = next_token
            st.session_state["page_index"][ref_id] = page_index + 1
            st.rerun()


def _do_remove(video: VideoItem) -> None:
    try:
        _get_client().remove_playlist_item(video.playlist_item_id)
    except YouTubeError as exc:
        st.error(f"Failed to remove '{video.title}': {exc}")
        _clear_target_caches()
        return
    _clear_target_caches()
    st.toast(f"Removed '{video.title}'", icon="🗑️")
    st.rerun()


def _do_clear(target_id: str) -> None:
    """Delete every item of the target playlist, reporting partial progress."""
    client = _get_client()
    try:
        item_ids = client.list_all_playlist_item_ids(target_id)
    except (YouTubeError, AuthError) as exc:
        st.error(f"Could not read the playlist: {exc}")
        return

    progress = st.progress(0.0, text=f"Removing 0 of {len(item_ids)}...")
    removed = 0
    try:
        for item_id in item_ids:
            client.remove_playlist_item(item_id)
            removed += 1
            progress.progress(
                removed / len(item_ids), text=f"Removing {removed} of {len(item_ids)}..."
            )
    except YouTubeError as exc:
        _clear_target_caches()
        st.error(f"Stopped after removing {removed} of {len(item_ids)} items: {exc}")
        return
    _clear_target_caches()
    st.session_state["confirm_clear"] = None
    st.toast(f"Cleared playlist ({removed} items removed)", icon="🧹")
    st.rerun()


def _edit_tab(target_name: str, target_id: str) -> None:
    st.subheader(f"Edit target: {target_name}")
    st.caption(
        "You can remove single videos or clear the whole playlist. "
        "Each removal costs ~50 quota units. Removing a video here does not delete it from YouTube."
    )

    try:
        items = _fetch_target_videos(target_id)
    except (YouTubeError, AuthError) as exc:
        st.error(f"Could not load target playlist: {exc}")
        return

    top_left, top_right = st.columns([3, 1])
    top_left.markdown(f"**{len(items)} videos**")
    if top_right.button("Reload", key="reload_target"):
        _clear_target_caches()
        st.rerun()

    if st.session_state.get("confirm_clear") == target_id:
        st.warning(
            f"This removes all videos from '{target_name}' "
            f"(about {len(items) * 50} quota units). It cannot be undone."
        )
        yes, no, _ = st.columns([1, 1, 3])
        if yes.button("Yes, clear it", type="primary", key="clear_yes"):
            _do_clear(target_id)
        if no.button("Cancel", key="clear_no"):
            st.session_state["confirm_clear"] = None
            st.rerun()
    elif st.button("Clear entire playlist", disabled=not items, key="clear_start"):
        st.session_state["confirm_clear"] = target_id
        st.rerun()

    st.divider()
    if not items:
        st.info("The target playlist is empty.")
    for video in items:
        cols = st.columns([1, 3, 1])
        with cols[0]:
            if video.thumbnail_url:
                st.image(video.thumbnail_url, use_container_width=True)
        with cols[1]:
            st.markdown(f"**[{video.title}]({video.watch_url})**")
            if video.channel_title:
                st.caption(video.channel_title)
        with cols[2]:
            if st.button("Remove", key=f"rm_{video.playlist_item_id}"):
                _do_remove(video)
        st.divider()


def main() -> None:
    _init_state()
    st.title("🎬 YouTube Playlist Manager")

    try:
        config = _load_config()
    except ConfigError as exc:
        st.error(str(exc))
        st.stop()

    ref_name, target_name = _sidebar(config)

    try:
        ids = _resolve_ids(tuple(config.all_playlist_names))
    except (YouTubeError, AuthError) as exc:
        st.error(str(exc))
        if st.button("Retry lookup"):
            _resolve_ids.clear()
            st.rerun()
        st.stop()

    ids_by_key = {name.casefold(): pid for name, pid in ids.items()}
    ref_id, target_id = ids_by_key[ref_name.casefold()], ids_by_key[target_name.casefold()]

    # Reset paging if the selected reference playlist changed.
    if st.session_state.get("active_ref") != ref_id:
        st.session_state["active_ref"] = ref_id
        _reset_paging(ref_id)

    page_index = st.session_state["page_index"].get(ref_id, 0)
    page_token = st.session_state["page_tokens"].get(ref_id, {}).get(page_index)

    try:
        videos, next_token = _fetch_page(ref_id, config.settings.page_size, page_token)
    except (YouTubeError, AuthError) as exc:
        st.error(f"Could not load reference playlist: {exc}")
        st.stop()

    try:
        target_existing = (
            _fetch_target_video_ids(target_id)
            if config.settings.skip_duplicates
            else set()
        )
    except (YouTubeError, AuthError) as exc:
        st.warning(f"Duplicate check unavailable: {exc}")
        target_existing = set()

    browse_tab, edit_tab = st.tabs(["Browse reference", "Edit target"])
    with browse_tab:
        st.subheader("Reference videos")
        if not videos:
            st.info("This playlist has no (accessible) videos on this page.")
        for video in videos:
            _render_video(
                video, target_id, target_existing, config.settings.skip_duplicates
            )
            st.divider()

        _pager(ref_id, next_token)
    with edit_tab:
        _edit_tab(target_name, target_id)


if __name__ == "__main__":
    main()
