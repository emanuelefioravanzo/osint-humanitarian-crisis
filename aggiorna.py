<!DOCTYPE html>
<html lang="it">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Humanitarian OSINT Monitor</title>
  <link
    rel="stylesheet"
    href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"
    crossorigin=""
  />
  <style>
    :root {
      --bg: #0b1017;
      --panel: #121a24;
      --panel-2: #182330;
      --border: #263547;
      --text: #e6edf5;
      --muted: #8fa3b8;
      --accent: #38bdf8;
      --sev-1: #38bdf8;
      --sev-2: #34d399;
      --sev-3: #fbbf24;
      --sev-4: #fb923c;
      --sev-5: #ef4444;
    }

    * { box-sizing: border-box; }

    body {
      margin: 0;
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      height: 100vh;
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }

    header {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: 12px 18px;
      background: var(--panel);
      border-bottom: 1px solid var(--border);
    }

    .brand {
      display: flex;
      align-items: baseline;
      gap: 10px;
    }

    .brand h1 {
      margin: 0;
      font-size: 1.05rem;
      letter-spacing: 0.02em;
    }

    .meta {
      font-size: 0.82rem;
      color: var(--muted);
    }

    .controls {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
    }

    input, select, button {
      background: var(--panel-2);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 6px 10px;
      font-size: 0.85rem;
    }

    input { min-width: 210px; }

    button {
      cursor: pointer;
      border-color: #35506d;
    }

    button:hover { background: #223244; }

    .layout {
      flex: 1;
      display: grid;
      grid-template-columns: 1.25fr 1fr;
      min-height: 0;
    }

    #map {
      width: 100%;
      height: 100%;
      background: #090d13;
    }

    .sidebar {
      display: flex;
      flex-direction: column;
      border-left: 1px solid var(--border);
      background: var(--panel);
      min-height: 0;
    }

    .stats {
      display: grid;
      grid-template-columns: repeat(4, 1fr);
      gap: 8px;
      padding: 10px 12px;
      border-bottom: 1px solid var(--border);
      background: var(--panel-2);
    }

    .stat {
      padding: 6px 8px;
      border-radius: 6px;
      background: var(--panel);
      border: 1px solid var(--border);
    }

    .stat .label { font-size: 0.7rem; color: var(--muted); text-transform: uppercase; }
    .stat .val { font-size: 1.15rem; font-weight: 700; margin-top: 2px; }

    .list {
      overflow-y: auto;
      padding: 10px;
      display: flex;
      flex-direction: column;
      gap: 8px;
      flex: 1;
    }

    .card {
      background: var(--panel-2);
      border: 1px solid var(--border);
      border-left: 4px solid var(--sev-3);
      border-radius: 8px;
      padding: 10px 12px;
      cursor: pointer;
      transition: border-color 0.15s, transform 0.1s;
    }

    .card:hover { border-color: var(--accent); }
    .card.active { outline: 1px solid var(--accent); border-color: var(--accent); }

    .card[data-sev="1"] { border-left-color: var(--sev-1); }
    .card[data-sev="2"] { border-left-color: var(--sev-2); }
    .card[data-sev="3"] { border-left-color: var(--sev-3); }
    .card[data-sev="4"] { border-left-color: var(--sev-4); }
    .card[data-sev="5"] { border-left-color: var(--sev-5); }

    .card-top {
      display: flex;
      justify-content: space-between;
      gap: 8px;
      align-items: flex-start;
    }

    .card-title {
      font-weight: 600;
      font-size: 0.92rem;
      line-height: 1.3;
    }

    .badge {
      flex-shrink: 0;
      font-size: 0.72rem;
      padding: 2px 7px;
      border-radius: 999px;
      background: rgba(255,255,255,0.08);
      color: var(--text);
      text-transform: uppercase;
    }

    .card-sub {
      margin-top: 5px;
      font-size: 0.78rem;
      color: var(--muted);
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
    }

    .updates {
      margin-top: 8px;
      padding-top: 8px;
      border-top: 1px solid var(--border);
      display: none;
      flex-direction: column;
      gap: 6px;
      font-size: 0.82rem;
    }

    .card.expanded .updates { display: flex; }

    .upd {
      padding: 6px 8px;
      border-radius: 6px;
      background: rgba(0,0,0,0.22);
    }

    .upd-meta {
      font-size: 0.72rem;
      color: var(--muted);
      margin-bottom: 2px;
      display: flex;
      justify-content: space-between;
      gap: 8px;
    }

    .upd a { color: var(--accent); text-decoration: none; }
    .upd a:hover { text-decoration: underline; }

    .empty {
      padding: 24px;
      text-align: center;
      color: var(--muted);
      font-size: 0.9rem;
    }

    @media (max-width: 900px) {
      body { height: auto; overflow: auto; }
      .layout { grid-template-columns: 1fr; }
      #map { height: 52vh; }
      .sidebar { border-left: none; border-top: 1px solid var(--border); }
    }
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <h1>Humanitarian OSINT Monitor</h1>
      <span id="lastUpdated" class="meta">Caricamento...</span>
    </div>
    <div class="controls">
      <input id="searchInput" type="search" placeholder="Cerca titolo, paese, località..." />
      <select id="categoryFilter">
        <option value="">Tutte le categorie</option>
        <option value="conflict">Conflict</option>
        <option value="disaster">Disaster</option>
        <option value="epidemic">Epidemic</option>
        <option value="displacement">Displacement</option>
        <option value="famine">Famine</option>
      </select>
      <select id="severityFilter">
        <option value="0">Gravità: tutte</option>
        <option value="5">Gravità 5</option>
        <option value="4">Gravità 4+</option>
        <option value="3">Gravità 3+</option>
        <option value="2">Gravità 2+</option>
      </select>
      <button id="reloadBtn" type="button">Aggiorna</button>
    </div>
  </header>

  <div class="layout">
    <div id="map"></div>
    <aside class="sidebar">
      <div class="stats">
        <div class="stat"><div class="label">Attive</div><div id="statTotal" class="val">0</div></div>
        <div class="stat"><div class="label">Critiche (4-5)</div><div id="statCrit" class="val">0</div></div>
        <div class="stat"><div class="label">Paesi</div><div id="statCountries" class="val">0</div></div>
        <div class="stat"><div class="label">Filtrate</div><div id="statShown" class="val">0</div></div>
      </div>
      <div id="eventList" class="list"></div>
    </aside>
  </div>

  <script
    src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"
    crossorigin=""
  ></script>
  <script>
    const JSON_URL = "crisi.json";

    const SEV_COLORS = {
      1: "#38bdf8",
      2: "#34d399",
      3: "#fbbf24",
      4: "#fb923c",
      5: "#ef4444"
    };

    const map = L.map("map", { worldCopyJump: true }).setView([20, 10], 2);
    L.tileLayer("https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png", {
      attribution: "&copy; OpenStreetMap &copy; CARTO",
      maxZoom: 18
    }).addTo(map);

    const markersLayer = L.layerGroup().addTo(map);
    const markersById = new Map();

    let allEvents = [];
    let selectedId = null;

    function escapeHtml(str) {
      return String(str ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
    }

    function getFilteredEvents() {
      const q = document.getElementById("searchInput").value.trim().toLowerCase();
      const cat = document.getElementById("categoryFilter").value;
      const minSev = Number(document.getElementById("severityFilter").value || 0);

      return allEvents.filter((ev) => {
        if (cat && ev.category !== cat) return false;
        if (minSev && Number(ev.severity || 0) < minSev) return false;
        if (q) {
          const hay = [
            ev.title,
            ev.country,
            ev.country_iso,
            ev.location,
            ev.category
          ].join(" ").toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });
    }

    function renderStats(filtered) {
      const countries = new Set(allEvents.map((e) => e.country_iso || e.country).filter(Boolean));
      const critical = allEvents.filter((e) => Number(e.severity) >= 4).length;

      document.getElementById("statTotal").textContent = allEvents.length;
      document.getElementById("statCrit").textContent = critical;
      document.getElementById("statCountries").textContent = countries.size;
      document.getElementById("statShown").textContent = filtered.length;
    }

    function renderMap(filtered) {
      markersLayer.clearLayers();
      markersById.clear();

      for (const ev of filtered) {
        const lat = Number(ev.lat);
        const lon = Number(ev.lon);
        if (!Number.isFinite(lat) || !Number.isFinite(lon) || (lat === 0 && lon === 0)) {
          continue;
        }

        const sev = Math.min(5, Math.max(1, Number(ev.severity) || 3));
        const marker = L.circleMarker([lat, lon], {
          radius: 5 + sev * 2.2,
          color: "#0b1017",
          weight: 1.5,
          fillColor: SEV_COLORS[sev],
          fillOpacity: 0.88
        });

        const safeTitle = escapeHtml(ev.title);
        const safeLoc = escapeHtml(ev.location || ev.country || "");
        marker.bindPopup(
          `<strong>${safeTitle}</strong><br/>` +
          `<span>${safeLoc} (${escapeHtml(ev.country_iso || "")})</span><br/>` +
          `<span>Categoria: ${escapeHtml(ev.category)} · Gravità: ${sev}/5</span>`
        );

        marker.on("click", () => focusEvent(ev.event_id, false));
        marker.addTo(markersLayer);
        markersById.set(ev.event_id, marker);
      }
    }

    function renderList(filtered) {
      const list = document.getElementById("eventList");
      if (!filtered.length) {
        list.innerHTML = `<div class="empty">Nessuna crisi corrisponde ai filtri selezionati.</div>`;
        return;
      }

      list.innerHTML = filtered.map((ev) => {
        const isSelected = ev.event_id === selectedId;
        const sev = Math.min(5, Math.max(1, Number(ev.severity) || 3));
        const updates = Array.isArray(ev.updates) ? ev.updates : [];

        const updatesHtml = updates.length
          ? updates.map((u) => {
              const link = u.url
                ? `<a href="${escapeHtml(u.url)}" target="_blank" rel="noopener noreferrer">Fonte</a>`
                : "";
              return `
                <div class="upd">
                  <div class="upd-meta">
                    <span>${escapeHtml(u.time || "")} · ${escapeHtml(u.source || "")}</span>
                    ${link}
                  </div>
                  <div>${escapeHtml(u.text || "")}</div>
                </div>
              `;
            }).join("")
          : `<div class="upd">Nessun aggiornamento registrato.</div>`;

        return `
          <article class="card ${isSelected ? "active expanded" : ""}" data-id="${escapeHtml(ev.event_id)}" data-sev="${sev}">
            <div class="card-top">
              <div class="card-title">${escapeHtml(ev.title)}</div>
              <span class="badge">${escapeHtml(ev.category)} · S${sev}</span>
            </div>
            <div class="card-sub">
              <span>${escapeHtml(ev.location || ev.country || "N/D")} (${escapeHtml(ev.country_iso || "")})</span>
              <span>Agg.: ${escapeHtml(ev.last_updated || "")}</span>
            </div>
            <div class="updates">${updatesHtml}</div>
          </article>
        `;
      }).join("");

      list.querySelectorAll(".card").forEach((card) => {
        card.addEventListener("click", () => {
          const id = card.dataset.id;
          const toggle = id === selectedId ? !card.classList.contains("expanded") : true;
          focusEvent(id, true, toggle);
        });
      });
    }

    function focusEvent(eventId, panMap = true, expand = true) {
      selectedId = eventId;
      const list = document.getElementById("eventList");
      list.querySelectorAll(".card").forEach((card) => {
        const match = card.dataset.id === eventId;
        card.classList.toggle("active", match);
        card.classList.toggle("expanded", match && expand);
        if (match) card.scrollIntoView({ behavior: "smooth", block: "nearest" });
      });

      const marker = markersById.get(eventId);
      if (marker) {
        if (panMap) {
          map.setView(marker.getLatLng(), Math.max(map.getZoom(), 5), { animate: true });
        }
        marker.openPopup();
      }
    }

    function renderAll() {
      const filtered = getFilteredEvents();
      renderStats(filtered);
      renderMap(filtered);
      renderList(filtered);
    }

    async function loadData() {
      const btn = document.getElementById("reloadBtn");
      btn.disabled = true;
      btn.textContent = "...";
      try {
        const res = await fetch(`${JSON_URL}?t=${Date.now()}`, { cache: "no-store" });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        allEvents = Array.isArray(data.events) ? data.events : [];
        document.getElementById("lastUpdated").textContent =
          `Ultimo aggiornamento: ${data.last_updated || "N/D"} · Attive: ${data.total_active ?? allEvents.length}`;
        renderAll();
      } catch (err) {
        document.getElementById("lastUpdated").textContent = `Errore caricamento ${JSON_URL}: ${err.message}`;
        document.getElementById("eventList").innerHTML =
          `<div class="empty">Impossibile leggere <strong>${escapeHtml(JSON_URL)}</strong>. Avvia un server HTTP locale nella cartella del file.</div>`;
      } finally {
        btn.disabled = false;
        btn.textContent = "Aggiorna";
      }
    }

    document.getElementById("searchInput").addEventListener("input", renderAll);
    document.getElementById("categoryFilter").addEventListener("change", renderAll);
    document.getElementById("severityFilter").addEventListener("change", renderAll);
    document.getElementById("reloadBtn").addEventListener("click", loadData);

    loadData();
  </script>
</body>
</html>
