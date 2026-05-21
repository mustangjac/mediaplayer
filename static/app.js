const state = {
  videos: [],
  filtered: [],
  activeId: null,
  activeVideo: null,
  triedFallback: false,
  settings: null,
};

const els = {
  libraryMeta: document.querySelector("#libraryMeta"),
  settingsButton: document.querySelector("#settingsButton"),
  scanButton: document.querySelector("#scanButton"),
  searchInput: document.querySelector("#searchInput"),
  formatFilter: document.querySelector("#formatFilter"),
  ratingFilter: document.querySelector("#ratingFilter"),
  favoriteFilter: document.querySelector("#favoriteFilter"),
  sortSelect: document.querySelector("#sortSelect"),
  orderSelect: document.querySelector("#orderSelect"),
  videoGrid: document.querySelector("#videoGrid"),
  emptyState: document.querySelector("#emptyState"),
  template: document.querySelector("#videoCardTemplate"),
  // Player modal
  playerOverlay: document.querySelector("#playerOverlay"),
  closePlayerButton: document.querySelector("#closePlayerButton"),
  videoPlayer: document.querySelector("#videoPlayer"),
  nowTitle: document.querySelector("#nowTitle"),
  nowMeta: document.querySelector("#nowMeta"),
  nowRating: document.querySelector("#nowRating"),
  nowFavorite: document.querySelector("#nowFavorite"),
  // Settings modal
  settingsOverlay: document.querySelector("#settingsOverlay"),
  closeSettingsButton: document.querySelector("#closeSettingsButton"),
  settingsForm: document.querySelector("#settingsForm"),
  libraryLocationInput: document.querySelector("#libraryLocationInput"),
  settingsStatus: document.querySelector("#settingsStatus"),
  settingsMessage: document.querySelector("#settingsMessage"),
  saveSettingsButton: document.querySelector("#saveSettingsButton"),
  scanFromSettingsButton: document.querySelector("#scanFromSettingsButton"),
};

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!response.ok) {
    throw new Error(await response.text());
  }
  return response.json();
}

async function loadSettings() {
  const data = await api("/api/settings");
  state.settings = data.settings;
  renderSettings();
}

async function loadVideos() {
  const data = await api("/api/videos");
  state.videos = data.videos;
  populateFormats();
  applyFilters();
}

async function scan() {
  els.scanButton.disabled = true;
  els.scanButton.textContent = "Scanning...";
  try {
    const result = await api("/api/scan", { method: "POST" });
    if (result.settings) {
      state.settings = result.settings;
      renderSettings();
    }
    els.libraryMeta.textContent = result.warning || `Indexed ${result.count} movie${result.count === 1 ? "" : "s"}.`;
    await loadVideos();
  } catch (error) {
    els.libraryMeta.textContent = `Scan failed: ${error.message}`;
  } finally {
    els.scanButton.disabled = false;
    els.scanButton.textContent = "Rescan";
  }
}

function renderSettings() {
  if (!state.settings) {
    return;
  }
  els.libraryLocationInput.value = state.settings.libraryLocation || "";
  const type = state.settings.sourceType === "smb" ? "SMB" : "Mounted path";
  els.settingsStatus.textContent = `${type} · ${state.settings.scanPath}`;
  els.settingsMessage.textContent = state.settings.status || "";
}

function openSettings() {
  renderSettings();
  els.settingsOverlay.hidden = false;
  els.libraryLocationInput.focus();
  els.libraryLocationInput.select();
}

function closeSettings() {
  els.settingsOverlay.hidden = true;
}

async function saveSettings({ rescan = false } = {}) {
  const libraryLocation = els.libraryLocationInput.value.trim();
  els.saveSettingsButton.disabled = true;
  els.scanFromSettingsButton.disabled = true;
  els.settingsMessage.textContent = "Saving...";
  try {
    const data = await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({ libraryLocation }),
    });
    state.settings = data.settings;
    renderSettings();
    els.libraryMeta.textContent = data.settings.status;
    if (rescan) {
      await scan();
    }
  } catch (error) {
    els.settingsMessage.textContent = `Save failed: ${error.message}`;
  } finally {
    els.saveSettingsButton.disabled = false;
    els.scanFromSettingsButton.disabled = false;
  }
}

function populateFormats() {
  const current = els.formatFilter.value;
  const formats = [...new Set(state.videos.map((video) => video.ext).filter(Boolean))].sort();
  els.formatFilter.innerHTML = '<option value="all">All formats</option>';
  for (const format of formats) {
    const option = document.createElement("option");
    option.value = format;
    option.textContent = format.toUpperCase();
    els.formatFilter.append(option);
  }
  els.formatFilter.value = formats.includes(current) ? current : "all";
}

function applyFilters() {
  const query = els.searchInput.value.trim().toLowerCase();
  const format = els.formatFilter.value;
  const minRating = Number(els.ratingFilter.value);
  const favoritesOnly = els.favoriteFilter.checked;
  const sortKey = els.sortSelect.value;
  const direction = els.orderSelect.value === "desc" ? -1 : 1;

  state.filtered = state.videos
    .filter((video) => {
      const haystack = `${video.title} ${video.ext} ${video.codec || ""}`.toLowerCase();
      return !query || haystack.includes(query);
    })
    .filter((video) => format === "all" || video.ext === format)
    .filter((video) => Number(video.rating || 0) >= minRating)
    .filter((video) => !favoritesOnly || video.favorite)
    .sort((a, b) => compareVideos(a, b, sortKey) * direction);

  renderGrid();
}

function compareVideos(a, b, sortKey) {
  if (sortKey === "title") {
    return a.title.localeCompare(b.title, undefined, { sensitivity: "base" });
  }
  const aValue = Number(a[sortKey] || 0);
  const bValue = Number(b[sortKey] || 0);
  if (aValue === bValue) {
    return a.title.localeCompare(b.title, undefined, { sensitivity: "base" });
  }
  return aValue > bValue ? 1 : -1;
}

function renderGrid() {
  els.videoGrid.innerHTML = "";
  els.emptyState.hidden = state.filtered.length > 0;
  els.libraryMeta.textContent = `${state.filtered.length} of ${state.videos.length} movie${state.videos.length === 1 ? "" : "s"} shown.`;

  for (const video of state.filtered) {
    const card = els.template.content.firstElementChild.cloneNode(true);
    card.classList.toggle("is-active", video.id === state.activeId);
    card.querySelector("h3").textContent = video.title;
    card.querySelector(".metadata").textContent = metadataText(video);
    card.querySelector(".duration").textContent = video.durationLabel;

    const img = card.querySelector(".thumbnail");
    const fallback = card.querySelector(".thumbnail-fallback");
    if (video.thumbnailUrl) {
      img.src = video.thumbnailUrl;
      img.alt = `${video.title} thumbnail`;
      fallback.hidden = true;
    } else {
      img.hidden = true;
      fallback.hidden = false;
    }

    card.querySelector(".thumb-button").addEventListener("click", () => playVideo(video));

    const favoriteButton = card.querySelector(".favorite-button");
    favoriteButton.classList.toggle("is-favorite", Boolean(video.favorite));
    favoriteButton.textContent = video.favorite ? "♥" : "♡";
    favoriteButton.addEventListener("click", () => updateRating(video, video.rating, !video.favorite));

    renderRating(card.querySelector(".card-rating"), video, (rating) => updateRating(video, rating, video.favorite));
    els.videoGrid.append(card);
  }
}

function metadataText(video) {
  const resolution = video.width && video.height ? `${video.width}×${video.height}` : "Unknown resolution";
  const mode = video.playback === "native" ? "native" : "transcoded";
  return `${video.ext.toUpperCase()} · ${resolution} · ${video.sizeLabel} · ${mode}`;
}

function renderRating(container, video, onChange) {
  container.innerHTML = "";
  for (let index = 1; index <= 5; index += 1) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "star-button";
    button.classList.toggle("is-on", index <= Number(video.rating || 0));
    button.textContent = "★";
    button.title = `${index} star${index === 1 ? "" : "s"}`;
    button.addEventListener("click", () => onChange(index));
    container.append(button);
  }
}

async function updateRating(video, rating, favorite) {
  const previous = { rating: video.rating, favorite: video.favorite };
  video.rating = rating;
  video.favorite = favorite ? 1 : 0;
  applyFilters();
  refreshNowPlayingControls();

  try {
    const updated = await api(`/api/videos/${video.id}/rating`, {
      method: "POST",
      body: JSON.stringify({ rating: video.rating, favorite: Boolean(video.favorite) }),
    });
    const stored = state.videos.find((item) => item.id === video.id);
    if (stored) {
      stored.rating = updated.rating;
      stored.favorite = updated.favorite;
    }
  } catch (error) {
    video.rating = previous.rating;
    video.favorite = previous.favorite;
    applyFilters();
    els.libraryMeta.textContent = `Rating failed: ${error.message}`;
  }
}

function openPlayer() {
  els.playerOverlay.hidden = false;
  document.body.style.overflow = "hidden";
}

function closePlayer() {
  els.playerOverlay.hidden = true;
  document.body.style.overflow = "";
  els.videoPlayer.pause();
  els.videoPlayer.src = "";
  state.activeId = null;
  state.activeVideo = null;
  renderGrid();
}

function playVideo(video) {
  state.activeId = video.id;
  state.activeVideo = video;
  state.triedFallback = false;
  const src = video.playback === "native" ? video.url : video.transcodeUrl;
  els.videoPlayer.src = src;
  els.videoPlayer.play().catch(() => {});
  els.nowTitle.textContent = video.title;
  els.nowMeta.textContent = `${video.durationLabel} · ${metadataText(video)}`;
  refreshNowPlayingControls();
  openPlayer();
  renderGrid();
}

function refreshNowPlayingControls() {
  const active = state.videos.find((video) => video.id === state.activeId);
  els.nowRating.innerHTML = "";
  if (!active) {
    els.nowFavorite.textContent = "♡";
    els.nowFavorite.classList.remove("is-favorite");
    return;
  }
  renderRating(els.nowRating, active, (rating) => updateRating(active, rating, active.favorite));
  const isFav = Boolean(active.favorite);
  els.nowFavorite.textContent = isFav ? "♥" : "♡";
  els.nowFavorite.classList.toggle("is-favorite", isFav);
}

for (const input of [
  els.searchInput,
  els.formatFilter,
  els.ratingFilter,
  els.favoriteFilter,
  els.sortSelect,
  els.orderSelect,
]) {
  input.addEventListener("input", applyFilters);
  input.addEventListener("change", applyFilters);
}

els.scanButton.addEventListener("click", scan);
els.settingsButton.addEventListener("click", openSettings);
els.closeSettingsButton.addEventListener("click", closeSettings);
els.settingsOverlay.addEventListener("click", (event) => {
  if (event.target === els.settingsOverlay) closeSettings();
});
els.settingsForm.addEventListener("submit", (event) => {
  event.preventDefault();
  saveSettings();
});
els.scanFromSettingsButton.addEventListener("click", () => saveSettings({ rescan: true }));

els.closePlayerButton.addEventListener("click", closePlayer);
els.playerOverlay.addEventListener("click", (event) => {
  if (event.target === els.playerOverlay) closePlayer();
});
els.nowFavorite.addEventListener("click", () => {
  const active = state.videos.find((video) => video.id === state.activeId);
  if (active) updateRating(active, active.rating, !active.favorite);
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    if (!els.playerOverlay.hidden) closePlayer();
    else if (!els.settingsOverlay.hidden) closeSettings();
  }
});

els.videoPlayer.addEventListener("error", () => {
  if (!state.activeVideo || state.activeVideo.playback !== "native" || state.triedFallback) {
    return;
  }
  state.triedFallback = true;
  els.nowMeta.textContent = `${state.activeVideo.durationLabel} · ${metadataText(state.activeVideo)} · fallback`;
  els.videoPlayer.src = state.activeVideo.transcodeUrl;
  els.videoPlayer.play().catch(() => {});
});

Promise.all([loadSettings(), loadVideos()]).catch((error) => {
  els.libraryMeta.textContent = `Could not load library: ${error.message}`;
});
