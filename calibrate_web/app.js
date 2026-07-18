/* PDF ↔ map calibration UI */

const COLORS = [
  "#3d8bfd", "#3dd68c", "#f0b429", "#f07178", "#c678dd",
  "#56b6c2", "#e5c07b", "#98c379", "#d19a66", "#61afef",
];

const state = {
  meta: null,
  page: 1,
  renderZoom: 2,
  pageWidth: 1,
  pageHeight: 1,
  points: [],
  pending: { pdf: null, gps: null },
  viewScale: 1,
  map: null,
  mapMarkers: [],
  pendingMapMarker: null,
};

const el = {
  pdfName: document.getElementById("pdfName"),
  pageSelect: document.getElementById("pageSelect"),
  stepHint: document.getElementById("stepHint"),
  pointName: document.getElementById("pointName"),
  pendingPdf: document.getElementById("pendingPdf"),
  pendingGps: document.getElementById("pendingGps"),
  btnResetPending: document.getElementById("btnResetPending"),
  btnAddPoint: document.getElementById("btnAddPoint"),
  pointList: document.getElementById("pointList"),
  pointCount: document.getElementById("pointCount"),
  accuracyBox: document.getElementById("accuracyBox"),
  btnValidate: document.getElementById("btnValidate"),
  btnSave: document.getElementById("btnSave"),
  btnApply: document.getElementById("btnApply"),
  statusMsg: document.getElementById("statusMsg"),
  pdfImage: document.getElementById("pdfImage"),
  pdfMarkers: document.getElementById("pdfMarkers"),
  pdfStage: document.getElementById("pdfStage"),
  pdfViewport: document.getElementById("pdfViewport"),
  zoomIn: document.getElementById("zoomIn"),
  zoomOut: document.getElementById("zoomOut"),
  zoomReset: document.getElementById("zoomReset"),
  zoomLabel: document.getElementById("zoomLabel"),
  map: document.getElementById("map"),
};

function colorFor(i) {
  return COLORS[i % COLORS.length];
}

function setStatus(msg, kind = "") {
  el.statusMsg.textContent = msg || "";
  el.statusMsg.className = "status" + (kind ? ` ${kind}` : "");
}

function updateStepHint() {
  const { pdf, gps } = state.pending;
  if (!pdf && !gps) {
    el.stepHint.textContent = "Name a point, then click PDF → map";
  } else if (pdf && !gps) {
    el.stepHint.textContent = "PDF set — now click the same place on the map";
  } else if (!pdf && gps) {
    el.stepHint.textContent = "Map set — now click the same place on the PDF";
  } else {
    el.stepHint.textContent = "Both sides set — click Add point";
  }
  el.btnAddPoint.disabled = !(pdf && gps);
  el.pendingPdf.textContent = pdf
    ? `(${pdf.x.toFixed(1)}, ${pdf.y.toFixed(1)})`
    : "—";
  el.pendingGps.textContent = gps
    ? `${gps.lat.toFixed(6)}, ${gps.lng.toFixed(6)}`
    : "—";
}

function applyPdfZoom() {
  el.pdfStage.style.transform = `scale(${state.viewScale})`;
  el.zoomLabel.textContent = `${Math.round(state.viewScale * 100)}%`;
}

async function api(path, options) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options?.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.error || `HTTP ${res.status}`);
  }
  return data;
}

function renderAccuracy(acc) {
  if (!acc || acc.ok === false) {
    el.accuracyBox.innerHTML = `<div class="muted">${
      acc?.error || "Validate to see fit error."
    }</div>`;
    return;
  }
  const cls = acc.warning ? "warn" : "ok";
  const rows = (acc.per_point || [])
    .map(
      (p) =>
        `<div>${escapeHtml(p.name)}: <strong>${p.error_m} m</strong></div>`
    )
    .join("");
  el.accuracyBox.innerHTML = `
    <div class="${cls}">
      mean <strong>${acc.mean_error_m} m</strong> ·
      max <strong>${acc.max_error_m} m</strong> ·
      rmse <strong>${acc.rmse_m} m</strong>
    </div>
    ${acc.warning_message ? `<div class="warn">${escapeHtml(acc.warning_message)}</div>` : ""}
    <div class="point-meta" style="margin-top:0.45rem">${rows}</div>
  `;
}

function escapeHtml(s) {
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function renderPointList() {
  el.pointCount.textContent = String(state.points.length);
  el.pointList.innerHTML = "";
  state.points.forEach((p, i) => {
    const li = document.createElement("li");
    li.innerHTML = `
      <span class="swatch" style="background:${colorFor(i)}"></span>
      <div>
        <div>${escapeHtml(p.name || `Point ${i + 1}`)}</div>
        <div class="point-meta">
          PDF (${p.pdf.x.toFixed(1)}, ${p.pdf.y.toFixed(1)}) ·
          ${p.gps.lat.toFixed(6)}, ${p.gps.lng.toFixed(6)}
        </div>
      </div>
      <button type="button" class="btn ghost danger" data-i="${i}">✕</button>
    `;
    li.querySelector("button").addEventListener("click", () => {
      state.points.splice(i, 1);
      renderAllMarkers();
      renderPointList();
      setStatus(`Removed point ${i + 1}`);
    });
    el.pointList.appendChild(li);
  });
}

function clearMapMarkers() {
  state.mapMarkers.forEach((m) => m.remove());
  state.mapMarkers = [];
  if (state.pendingMapMarker) {
    state.pendingMapMarker.remove();
    state.pendingMapMarker = null;
  }
}

function makeDivIcon(label, color, pending = false) {
  return L.divIcon({
    className: "",
    html: `<div class="marker-dot${pending ? " pending" : ""}" style="background:${color};position:relative;margin:0">${label}</div>`,
    iconSize: [18, 18],
    iconAnchor: [9, 9],
  });
}

function renderPdfMarkers() {
  el.pdfMarkers.innerHTML = "";
  const zoom = state.renderZoom;

  state.points.forEach((p, i) => {
    const dot = document.createElement("div");
    dot.className = "marker-dot";
    dot.style.background = colorFor(i);
    dot.style.left = `${p.pdf.x * zoom}px`;
    dot.style.top = `${p.pdf.y * zoom}px`;
    dot.textContent = String(i + 1);
    el.pdfMarkers.appendChild(dot);
  });

  if (state.pending.pdf) {
    const dot = document.createElement("div");
    dot.className = "marker-dot pending";
    dot.style.background = "#ffffff88";
    dot.style.left = `${state.pending.pdf.x * zoom}px`;
    dot.style.top = `${state.pending.pdf.y * zoom}px`;
    dot.textContent = "+";
    el.pdfMarkers.appendChild(dot);
  }
}

function renderMapMarkers() {
  if (!state.map) return;
  clearMapMarkers();

  state.points.forEach((p, i) => {
    const m = L.marker([p.gps.lat, p.gps.lng], {
      icon: makeDivIcon(String(i + 1), colorFor(i)),
      title: p.name,
    }).addTo(state.map);
    m.bindPopup(`<strong>${escapeHtml(p.name)}</strong><br>${p.gps.lat.toFixed(6)}, ${p.gps.lng.toFixed(6)}`);
    state.mapMarkers.push(m);
  });

  if (state.pending.gps) {
    state.pendingMapMarker = L.marker(
      [state.pending.gps.lat, state.pending.gps.lng],
      { icon: makeDivIcon("+", "#888", true) }
    ).addTo(state.map);
  }
}

function renderAllMarkers() {
  renderPdfMarkers();
  renderMapMarkers();
  updateStepHint();
}

function initMap(center, tilesCfg) {
  state.map = L.map(el.map, { zoomControl: true }).setView(
    [center.lat, center.lng],
    16
  );

  // Same basemap options as maps/network_map.html (from map_config.yaml)
  const layers = (tilesCfg && tilesCfg.layers) || [
    {
      name: "OpenStreetMap",
      url: "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
      attribution: "© OpenStreetMap contributors",
    },
  ];
  const defaultName = (tilesCfg && tilesCfg.default) || layers[0].name;
  const baseMaps = {};
  let activeAdded = false;
  layers.forEach((layer) => {
    const tl = L.tileLayer(layer.url, {
      maxZoom: 20,
      attribution: layer.attribution || "",
    });
    baseMaps[layer.name] = tl;
    if (layer.name === defaultName) {
      tl.addTo(state.map);
      activeAdded = true;
    }
  });
  if (!activeAdded) {
    Object.values(baseMaps)[0].addTo(state.map);
  }
  if (Object.keys(baseMaps).length > 1) {
    L.control.layers(baseMaps, null, { position: "topright" }).addTo(state.map);
  }

  state.map.on("click", (e) => {
    state.pending.gps = {
      lat: e.latlng.lat,
      lng: e.latlng.lng,
    };
    renderAllMarkers();
  });

  setTimeout(() => state.map.invalidateSize(), 100);
}

function pdfClickToCoords(evt) {
  const img = el.pdfImage;
  const rect = img.getBoundingClientRect();
  if (!rect.width || !rect.height) return null;
  const relX = (evt.clientX - rect.left) / rect.width;
  const relY = (evt.clientY - rect.top) / rect.height;
  if (relX < 0 || relY < 0 || relX > 1 || relY > 1) return null;
  const imgX = relX * img.naturalWidth;
  const imgY = relY * img.naturalHeight;
  return {
    x: imgX / state.renderZoom,
    y: imgY / state.renderZoom,
  };
}

async function loadPage(pageNum) {
  state.page = pageNum;
  const info = await api(`/api/page/${pageNum}/info`);
  state.renderZoom = info.render_zoom;
  state.pageWidth = info.width;
  state.pageHeight = info.height;

  await new Promise((resolve, reject) => {
    el.pdfImage.onload = resolve;
    el.pdfImage.onerror = () => reject(new Error("Failed to load PDF page image"));
    el.pdfImage.src = `${info.image_url}?t=${Date.now()}`;
  });

  state.viewScale = 1;
  applyPdfZoom();
  renderPdfMarkers();
}

function resetPending() {
  state.pending = { pdf: null, gps: null };
  renderAllMarkers();
}

function addPendingPoint() {
  if (!state.pending.pdf || !state.pending.gps) return;
  const name =
    el.pointName.value.trim() || `Point ${state.points.length + 1}`;
  state.points.push({
    name,
    pdf: { ...state.pending.pdf },
    gps: { ...state.pending.gps },
    query: "manual_ui",
  });
  el.pointName.value = "";
  resetPending();
  renderPointList();
  setStatus(`Added “${name}” (${state.points.length} total)`);
}

async function bootstrap() {
  const meta = await api("/api/meta");
  state.meta = meta;
  state.points = meta.points || [];
  state.renderZoom = meta.render_zoom || 2;

  el.pdfName.textContent = meta.pdf_name || "PDF";
  el.pageSelect.innerHTML = "";
  for (let i = 1; i <= meta.page_count; i++) {
    const opt = document.createElement("option");
    opt.value = String(i);
    opt.textContent = String(i);
    el.pageSelect.appendChild(opt);
  }

  initMap(meta.map_center || { lat: 43.7035, lng: -79.2515 }, meta.tiles);
  renderPointList();
  renderAccuracy(meta.accuracy);
  await loadPage(1);

  if (state.points.length) {
    const bounds = L.latLngBounds(
      state.points.map((p) => [p.gps.lat, p.gps.lng])
    );
    state.map.fitBounds(bounds.pad(0.25));
  }
  renderAllMarkers();
  setStatus(`Loaded ${state.points.length} control point(s)`);
}

el.pdfImage.addEventListener("click", (evt) => {
  const coords = pdfClickToCoords(evt);
  if (!coords) return;
  state.pending.pdf = coords;
  renderAllMarkers();
});

el.pageSelect.addEventListener("change", async () => {
  try {
    await loadPage(Number(el.pageSelect.value));
    setStatus(`Showing page ${state.page}`);
  } catch (err) {
    setStatus(err.message, "error");
  }
});

el.btnResetPending.addEventListener("click", resetPending);
el.btnAddPoint.addEventListener("click", addPendingPoint);

el.zoomIn.addEventListener("click", () => {
  state.viewScale = Math.min(3, state.viewScale + 0.15);
  applyPdfZoom();
});
el.zoomOut.addEventListener("click", () => {
  state.viewScale = Math.max(0.35, state.viewScale - 0.15);
  applyPdfZoom();
});
el.zoomReset.addEventListener("click", () => {
  state.viewScale = 1;
  applyPdfZoom();
  el.pdfViewport.scrollTo(0, 0);
});

el.btnValidate.addEventListener("click", async () => {
  try {
    setStatus("Validating…");
    const acc = await api("/api/validate", {
      method: "POST",
      body: JSON.stringify({ points: state.points }),
    });
    renderAccuracy(acc);
    if (acc.ok === false) {
      setStatus(acc.error || "Validation failed", "error");
    } else {
      setStatus(
        `Fit: mean ${acc.mean_error_m} m, max ${acc.max_error_m} m`,
        acc.warning ? "" : "ok"
      );
    }
  } catch (err) {
    setStatus(err.message, "error");
  }
});

el.btnSave.addEventListener("click", async () => {
  try {
    setStatus("Saving…");
    const data = await api("/api/points", {
      method: "PUT",
      body: JSON.stringify({ points: state.points }),
    });
    state.points = data.points || state.points;
    renderPointList();
    renderAccuracy(data.accuracy);
    renderAllMarkers();
    setStatus("Saved control_points.json", "ok");
  } catch (err) {
    setStatus(err.message, "error");
  }
});

el.btnApply.addEventListener("click", async () => {
  try {
    el.btnApply.disabled = true;
    setStatus("Saving and rebuilding map…");
    const data = await api("/api/apply", {
      method: "POST",
      body: JSON.stringify({ points: state.points }),
    });
    if (!data.ok) {
      setStatus(data.error || "Apply failed", "error");
      if (data.accuracy) renderAccuracy(data.accuracy);
      return;
    }
    renderAccuracy(data.accuracy);
    setStatus(data.message || "Map rebuilt", "ok");
  } catch (err) {
    setStatus(err.message, "error");
  } finally {
    el.btnApply.disabled = false;
  }
});

bootstrap().catch((err) => {
  setStatus(err.message || String(err), "error");
  el.pdfName.textContent = "Failed to load";
});
