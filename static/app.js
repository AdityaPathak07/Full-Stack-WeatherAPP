(() => {
  const state = {
    unit: "celsius",
    lastLocationQuery: "Delhi",
    records: [],
  };

  const ICONS = {
    sun: "☀️",
    "partly-cloudy": "⛅",
    cloud: "☁️",
    fog: "🌫️",
    drizzle: "🌦️",
    rain: "🌧️",
    snow: "❄️",
    thunderstorm: "⛈️",
  };

  const el = (id) => document.getElementById(id);

  function showToast(msg) {
    const toast = el("toast");
    toast.textContent = msg;
    toast.classList.remove("hidden");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => toast.classList.add("hidden"), 3500);
  }

  function showError(boxId, message) {
    const box = el(boxId);
    if (!message) {
      box.classList.add("hidden");
      box.textContent = "";
      return;
    }
    box.textContent = message;
    box.classList.remove("hidden");
  }

  async function apiFetch(url, options = {}) {
    const resp = await fetch(url, options);
    if (!resp.ok) {
      let detail = `Request failed (${resp.status})`;
      try {
        const body = await resp.json();
        if (typeof body.detail === "string") {
          detail = body.detail;
        } else if (Array.isArray(body.detail)) {
          detail = body.detail.map((d) => d.msg || JSON.stringify(d)).join(" | ");
        }
      } catch (_) {}
      throw new Error(detail);
    }
    return resp.json();
  }

  function escapeHtml(text) {
    if (text === null || text === undefined) return "";
    return String(text)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function formatTimePart(isoStr) {
    if (!isoStr || !isoStr.includes("T")) return "—";
    return isoStr.split("T")[1].slice(0, 5);
  }

  function initDefaultDates() {
    const today = new Date();
    const start = new Date(today);
    start.setDate(today.getDate() - 4);
    const end = new Date(today);
    end.setDate(today.getDate() + 2);
    el("rec-start").value = start.toISOString().slice(0, 10);
    el("rec-end").value = end.toISOString().slice(0, 10);
  }

  async function lookupWeather(query) {
    const cleaned = (query || "").trim();
    if (!cleaned) return;
    state.lastLocationQuery = cleaned;
    el("location-input").value = cleaned;

    const btn = el("search-btn");
    btn.disabled = true;
    btn.textContent = "Loading...";
    showError("weather-error", null);

    try {
      const fuzzy = el("fuzzy-toggle").checked;
      const data = await apiFetch(
        `/api/weather/current?location=${encodeURIComponent(cleaned)}&unit=${state.unit}&allow_fuzzy=${fuzzy}`
      );
      renderWeatherResult(data);
    } catch (err) {
      el("weather-result").classList.add("hidden");
      showError("weather-error", err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Get Weather";
    }
  }

  function renderWeatherResult(data) {
    const { location, alternatives, unit_symbol: sym, current, forecast_daily, air_quality, integrations } = data;
    el("weather-result").classList.remove("hidden");

    const altBar = el("alternatives-bar");
    if (alternatives && alternatives.length > 0) {
      altBar.classList.remove("hidden");
      altBar.innerHTML =
        `<span class="muted small">Other matches:</span>` +
        alternatives
          .map(
            (a) =>
              `<button type="button" class="chip alt-chip" data-query="${escapeHtml(a.latitude + ", " + a.longitude)}">${escapeHtml(a.display_name)}</button>`
          )
          .join("");
      altBar.querySelectorAll(".alt-chip").forEach((b) => {
        b.addEventListener("click", () => lookupWeather(b.dataset.query));
      });
    } else {
      altBar.classList.add("hidden");
      altBar.innerHTML = "";
    }

    el("loc-type-badge").textContent = location.location_type || "location";
    el("loc-fuzzy-badge").classList.toggle("hidden", !location.fuzzy_matched);
    el("loc-tz").textContent = `${location.latitude.toFixed(4)}, ${location.longitude.toFixed(4)} · ${location.timezone}`;
    el("loc-name").textContent = location.name;
    el("loc-display").textContent = location.display_name;

    el("cur-icon").textContent = ICONS[current.icon] || "🌤️";
    el("cur-temp").textContent = `${current.temperature}${sym}`;
    el("cur-condition").textContent = current.condition;

    el("m-feels").textContent = current.apparent_temperature !== null ? `${current.apparent_temperature}${sym}` : "—";
    el("m-humidity").textContent = current.humidity !== null ? `${current.humidity}%` : "—";
    el("m-wind").textContent =
      current.wind_speed !== null
        ? `${current.wind_speed} km/h` + (current.wind_gusts !== null ? ` (gusts ${current.wind_gusts})` : "")
        : "—";
    el("m-pressure").textContent = current.pressure_hpa !== null ? `${current.pressure_hpa} hPa` : "—";
    el("m-uv").textContent = current.uv_index !== null ? `${current.uv_index}` : "—";
    el("m-clouds").textContent = current.cloud_cover !== null ? `${current.cloud_cover}%` : "—";
    el("m-sun").textContent = `${formatTimePart(current.sunrise)} / ${formatTimePart(current.sunset)}`;
    el("m-aqi").textContent =
      air_quality && air_quality.us_aqi !== null
        ? `${air_quality.us_aqi} (${air_quality.aqi_category})`
        : "Unavailable";

    const fList = el("forecast-list");
    fList.innerHTML = (forecast_daily || [])
      .map(
        (d) => `
        <div class="forecast-row">
          <strong>${escapeHtml(d.entry_date)}</strong>
          <span class="muted">${escapeHtml(d.condition)}</span>
          <span><strong>${d.temp_max}${sym}</strong> / <span class="muted">${d.temp_min}${sym}</span></span>
        </div>`
      )
      .join("");

    renderIntegrations(integrations || {});
  }

  function renderIntegrations(integrations) {
    const gmaps = integrations.google_maps || {};
    el("gmap-frame").src = gmaps.embed_url || "about:blank";
    const mapLinks = [];
    if (gmaps.map_url) mapLinks.push(`<a class="btn btn-outline btn-xs" href="${escapeHtml(gmaps.map_url)}" target="_blank" rel="noopener noreferrer">Google Maps ↗</a>`);
    if (gmaps.directions_url) mapLinks.push(`<a class="btn btn-ghost btn-xs" href="${escapeHtml(gmaps.directions_url)}" target="_blank" rel="noopener noreferrer">Directions</a>`);
    if (gmaps.street_view_url) mapLinks.push(`<a class="btn btn-ghost btn-xs" href="${escapeHtml(gmaps.street_view_url)}" target="_blank" rel="noopener noreferrer">Street View</a>`);
    el("maps-links").innerHTML = mapLinks.join("");

    const yt = integrations.youtube || {};
    el("yt-note").textContent = yt.note || (yt.mode === "youtube_data_api_v3" ? "Live results from YouTube Data API v3" : "");
    const videos = yt.videos || [];
    el("youtube-list").innerHTML = videos.length
      ? videos
          .map(
            (v) => `
          <div class="yt-item">
            <div>
              <a href="${escapeHtml(v.watch_url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(v.title)}</a>
              <div class="muted small">${escapeHtml(v.channel || "YouTube")}</div>
            </div>
            ${v.thumbnail_url ? `<img class="yt-thumb" src="${escapeHtml(v.thumbnail_url)}" alt="Video thumbnail" />` : `<a class="btn btn-outline btn-xs" href="${escapeHtml(v.watch_url)}" target="_blank" rel="noopener noreferrer">Watch ↗</a>`}
          </div>`
          )
          .join("")
      : `<p class="muted small">No YouTube results available.</p>`;

    const wiki = integrations.wikipedia;
    const wikiBox = el("wiki-box");
    if (wiki && (wiki.summary || (wiki.nearby_points_of_interest && wiki.nearby_points_of_interest.length))) {
      const s = wiki.summary;
      const pois = wiki.nearby_points_of_interest || [];
      wikiBox.innerHTML = `
        ${
          s
            ? `<div class="wiki-header">
                ${s.thumbnail_url ? `<img class="wiki-thumb" src="${escapeHtml(s.thumbnail_url)}" alt="Wikipedia thumbnail" />` : ""}
                <div>
                  <strong>${escapeHtml(s.title)}</strong>
                  ${s.description ? `<div class="muted small">${escapeHtml(s.description)}</div>` : ""}
                </div>
              </div>
              <p>${escapeHtml(s.extract)}</p>
              ${s.article_url ? `<a class="btn btn-ghost btn-xs" href="${escapeHtml(s.article_url)}" target="_blank" rel="noopener noreferrer">Read on Wikipedia ↗</a>` : ""}`
            : ""
        }
        ${
          pois.length
            ? `<div class="poi-list">${pois
                .map(
                  (p) =>
                    `<a class="poi-pill" href="${escapeHtml(p.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(p.title)} (${Math.round(p.distance_m)}m)</a>`
                )
                .join("")}</div>`
            : ""
        }`;
    } else {
      wikiBox.innerHTML = `<p class="muted small">No Wikipedia summary found for this coordinate.</p>`;
    }

    const c = integrations.country_info;
    const cBox = el("country-box");
    if (c) {
      const holidays = (c.upcoming_holidays || [])
        .map((h) => `<li><strong>${escapeHtml(h.date)}</strong> — ${escapeHtml(h.name)}</li>`)
        .join("");
      cBox.innerHTML = `
        <div class="wiki-header">
          ${c.flag_svg ? `<img class="wiki-thumb" src="${escapeHtml(c.flag_svg)}" alt="Country flag" style="height:44px;width:66px;" />` : ""}
          <div>
            <strong>${escapeHtml(c.flag_emoji || "")} ${escapeHtml(c.name || "")}</strong>
            <div class="muted small">${escapeHtml(c.official_name || "")}${c.region ? " · " + escapeHtml(c.region) : ""}</div>
          </div>
        </div>
        <div class="country-grid">
          <div><span class="muted">Code:</span> <strong>${escapeHtml(c.country_code || "—")}</strong></div>
          <div><span class="muted">Borders:</span> <strong>${escapeHtml((c.borders || []).join(", ") || "Island / None")}</strong></div>
        </div>
        ${holidays ? `<div class="muted small" style="margin-top:8px;">Upcoming Public Holidays:</div><ul class="small" style="margin:4px 0 0 18px;padding:0;">${holidays}</ul>` : ""}`;
    } else {
      cBox.innerHTML = `<p class="muted small">Country metadata unavailable.</p>`;
    }
  }

  async function loadRecords() {
    const search = el("filter-search").value.trim();
    const type = el("filter-type").value;
    const sort = el("filter-sort").value;
    const params = new URLSearchParams({ sort, limit: "100" });
    if (search) params.set("search", search);
    if (type) params.set("location_type", type);

    try {
      const data = await apiFetch(`/api/records?${params.toString()}`);
      state.records = data.items || [];
      el("records-count").textContent = `${data.total} record${data.total === 1 ? "" : "s"}`;
      renderRecords();
    } catch (err) {
      showToast(`Failed to load records: ${err.message}`);
    }
  }

  function renderRecords() {
    const container = el("records-list");
    if (!state.records.length) {
      container.innerHTML = `<div class="card muted">No saved weather records yet. Create one above to store location &amp; date-range temperatures in SQLite.</div>`;
      return;
    }

    container.innerHTML = state.records
      .map((r) => {
        const sym = r.temperature_unit === "celsius" ? "°C" : "°F";
        return `
        <article class="card record-card">
          <div class="record-head">
            <div>
              <div class="badge-row">
                <span class="badge">${escapeHtml(r.location_type)}</span>
                <span class="muted small">#${r.id}</span>
              </div>
              <h4>${escapeHtml(r.location_name)}${r.country ? `, ${escapeHtml(r.country)}` : ""}</h4>
              <div class="muted small">${escapeHtml(r.start_date)} → ${escapeHtml(r.end_date)} · ${escapeHtml(r.weather_summary)}</div>
            </div>
          </div>
          <div class="record-stats">
            <div><span>Avg</span><strong>${r.avg_temp}${sym}</strong></div>
            <div><span>Min</span><strong>${r.min_temp}${sym}</strong></div>
            <div><span>Max</span><strong>${r.max_temp}${sym}</strong></div>
          </div>
          ${r.notes ? `<div class="muted small">📝 ${escapeHtml(r.notes)}</div>` : ""}
          <div class="record-actions">
            <button type="button" class="btn btn-secondary btn-xs view-btn" data-id="${r.id}">Details (${r.daily_entries.length}d)</button>
            <button type="button" class="btn btn-ghost btn-xs edit-btn" data-id="${r.id}">Edit</button>
            <a class="btn btn-outline btn-xs" href="/api/records/${r.id}/export?format=json">JSON</a>
            <a class="btn btn-outline btn-xs" href="/api/records/${r.id}/export?format=pdf">PDF</a>
            <button type="button" class="btn btn-danger btn-xs del-btn" data-id="${r.id}">Delete</button>
          </div>
        </article>`;
      })
      .join("");

    container.querySelectorAll(".view-btn").forEach((b) =>
      b.addEventListener("click", () => openDetailModal(Number(b.dataset.id)))
    );
    container.querySelectorAll(".edit-btn").forEach((b) =>
      b.addEventListener("click", () => openEditModal(Number(b.dataset.id)))
    );
    container.querySelectorAll(".del-btn").forEach((b) =>
      b.addEventListener("click", () => handleDeleteRecord(Number(b.dataset.id)))
    );
  }

  function openDetailModal(recordId) {
    const r = state.records.find((item) => item.id === recordId);
    if (!r) return;
    const sym = r.temperature_unit === "celsius" ? "°C" : "°F";
    el("detail-title").textContent = `Record #${r.id}: ${r.location_name}`;
    const gmaps = (r.integrations || {}).google_maps || {};
    const rows = (r.daily_entries || [])
      .map(
        (d) => `
      <tr>
        <td>${escapeHtml(d.entry_date)}</td>
        <td>${d.temp_min}${sym}</td>
        <td>${d.temp_max}${sym}</td>
        <td>${d.temp_mean}${sym}</td>
        <td>${d.precipitation_mm !== null ? d.precipitation_mm + " mm" : "—"}</td>
        <td>${d.wind_speed_max !== null ? d.wind_speed_max + " km/h" : "—"}</td>
        <td>${escapeHtml(d.condition)}</td>
      </tr>`
      )
      .join("");

    el("detail-body").innerHTML = `
      <p class="muted small">${escapeHtml(r.display_name)}</p>
      <p class="small">
        <strong>Coordinates:</strong> ${r.latitude.toFixed(4)}, ${r.longitude.toFixed(4)} (${escapeHtml(r.timezone)}) ·
        <strong>Query:</strong> <code>${escapeHtml(r.raw_query)}</code>
      </p>
      <div class="link-row" style="margin-bottom:10px;">
        ${gmaps.map_url ? `<a class="btn btn-outline btn-xs" href="${escapeHtml(gmaps.map_url)}" target="_blank" rel="noopener noreferrer">Open Google Maps ↗</a>` : ""}
        <a class="btn btn-ghost btn-xs" href="/api/records/${r.id}/export?format=csv">Export CSV</a>
        <a class="btn btn-ghost btn-xs" href="/api/records/${r.id}/export?format=xml">Export XML</a>
        <a class="btn btn-ghost btn-xs" href="/api/records/${r.id}/export?format=markdown">Export MD</a>
        <a class="btn btn-ghost btn-xs" href="/api/records/${r.id}/export?format=pdf">Export PDF</a>
      </div>
      <table class="daily-table">
        <thead>
          <tr><th>Date</th><th>Min</th><th>Max</th><th>Mean</th><th>Precip</th><th>Wind Max</th><th>Condition</th></tr>
        </thead>
        <tbody>${rows}</tbody>
      </table>`;
    el("detail-modal").classList.remove("hidden");
  }

  function openEditModal(recordId) {
    const r = state.records.find((item) => item.id === recordId);
    if (!r) return;
    el("edit-id").value = r.id;
    el("edit-location").value = r.raw_query;
    el("edit-start").value = r.start_date;
    el("edit-end").value = r.end_date;
    el("edit-unit").value = r.temperature_unit;
    el("edit-notes").value = r.notes || "";
    showError("edit-error", null);
    el("edit-modal").classList.remove("hidden");
  }

  async function handleDeleteRecord(recordId) {
    if (!confirm(`Delete weather record #${recordId}?`)) return;
    try {
      await apiFetch(`/api/records/${recordId}`, { method: "DELETE" });
      showToast(`Deleted record #${recordId}`);
      await loadRecords();
    } catch (err) {
      showToast(`Delete failed: ${err.message}`);
    }
  }

  document.querySelectorAll(".unit-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.unit = btn.dataset.unit;
      document.querySelectorAll(".unit-btn").forEach((b) => b.classList.toggle("active", b === btn));
      el("rec-unit").value = state.unit;
      lookupWeather(state.lastLocationQuery);
    });
  });

  el("weather-search-form").addEventListener("submit", (e) => {
    e.preventDefault();
    lookupWeather(el("location-input").value);
  });

  document.querySelectorAll(".chip[data-query]").forEach((chip) => {
    chip.addEventListener("click", () => lookupWeather(chip.dataset.query));
  });

  el("geo-btn").addEventListener("click", () => {
    if (!navigator.geolocation) {
      showToast("Geolocation is not supported in this browser.");
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => lookupWeather(`${pos.coords.latitude.toFixed(4)}, ${pos.coords.longitude.toFixed(4)}`),
      (err) => showToast(`Location access error: ${err.message}`)
    );
  });

  el("prefill-crud-btn").addEventListener("click", () => {
    el("rec-location").value = el("location-input").value.trim() || state.lastLocationQuery;
    el("rec-unit").value = state.unit;
    el("rec-location").scrollIntoView({ behavior: "smooth", block: "center" });
    el("rec-location").focus();
  });

  el("create-record-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    showError("create-error", null);
    const btn = el("create-btn");
    btn.disabled = true;
    btn.textContent = "Saving...";

    const payload = {
      location: el("rec-location").value.trim(),
      start_date: el("rec-start").value,
      end_date: el("rec-end").value,
      temperature_unit: el("rec-unit").value,
      notes: el("rec-notes").value.trim() || null,
      allow_fuzzy: el("rec-fuzzy").checked,
    };

    try {
      const created = await apiFetch("/api/records", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      showToast(`Saved record #${created.id} for ${created.location_name}`);
      el("rec-notes").value = "";
      await loadRecords();
    } catch (err) {
      showError("create-error", err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Save to Database";
    }
  });

  el("edit-record-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    showError("edit-error", null);
    const btn = el("save-edit-btn");
    btn.disabled = true;
    btn.textContent = "Updating...";

    const recordId = el("edit-id").value;
    const payload = {
      location: el("edit-location").value.trim(),
      start_date: el("edit-start").value,
      end_date: el("edit-end").value,
      temperature_unit: el("edit-unit").value,
      notes: el("edit-notes").value.trim() || null,
    };

    try {
      const updated = await apiFetch(`/api/records/${recordId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      el("edit-modal").classList.add("hidden");
      showToast(`Updated record #${updated.id} (${updated.location_name})`);
      await loadRecords();
    } catch (err) {
      showError("edit-error", err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Save Changes";
    }
  });

  document.querySelectorAll("[data-close]").forEach((node) => {
    node.addEventListener("click", () => el(node.dataset.close).classList.add("hidden"));
  });

  let filterTimer;
  el("filter-search").addEventListener("input", () => {
    clearTimeout(filterTimer);
    filterTimer = setTimeout(loadRecords, 240);
  });
  el("filter-type").addEventListener("change", loadRecords);
  el("filter-sort").addEventListener("change", loadRecords);

  document.querySelectorAll(".export-all-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const qs = new URLSearchParams({ format: btn.dataset.format });
      const search = el("filter-search").value.trim();
      if (search) qs.set("search", search);
      window.location.href = `/api/export?${qs.toString()}`;
    });
  });

  initDefaultDates();
  lookupWeather("Delhi");
  loadRecords();
})();
