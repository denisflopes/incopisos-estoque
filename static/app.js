const isStaticMode = () => document.body?.dataset?.mode === "static";

const state = {
  tab: "editorial", // editorial | bento | table
  search: "",
  previsao: "all",
  sortBy: "produto",
  sortDir: "asc",
  status: null,
  lastRunId: null,
  pollTimer: null,
  items: [],
  products: [],
  staticRaw: null,
};

const fmtNum = new Intl.NumberFormat("pt-BR", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

const fmtInt = new Intl.NumberFormat("pt-BR");

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatDateTimeBR(iso) {
  if (!iso) return "--";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "--";
  return d.toLocaleString("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function showToast(msg, duration = 4200) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(el._timer);
  el._timer = setTimeout(() => {
    el.hidden = true;
  }, duration);
}

async function fetchJson(url, opts) {
  const res = await fetch(url, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || data.message || `Erro HTTP ${res.status}`);
  }
  return data;
}

/* ---------- Countdown & Status ---------- */

function updateCountdown() {
  const el = document.getElementById("syncTimes");
  const st = state.status;
  if (!st) return;

  const latest = st.latest_run;
  const lastStr = latest?.finished_at
    ? `Atualizado: ${formatDateTimeBR(latest.finished_at)}`
    : "Sem coleta ainda";

  let nextStr = `Ciclo ${st.interval_minutes}m`;
  if (isStaticMode()) {
    nextStr = `Automático na nuvem · ${st.interval_minutes} min`;
  } else if (st.next_sync_at) {
    const diffMs = new Date(st.next_sync_at).getTime() - Date.now();
    if (diffMs > 0) {
      const totalSec = Math.floor(diffMs / 1000);
      const mm = String(Math.floor(totalSec / 60)).padStart(2, "0");
      const ss = String(totalSec % 60).padStart(2, "0");
      nextStr = `Próxima em ${mm}:${ss}`;
    } else {
      nextStr = "Sincronizando...";
    }
  }
  el.textContent = `${lastStr} · ${nextStr}`;
}

function renderStatus(st) {
  state.status = st;

  const f = st.filters || {};
  const rep = st.latest_run?.representante || "";
  document.getElementById("activeFilters").innerHTML = `
    <span class="stamp">REF: <strong>${esc(f.referencia || "EXTRA")}</strong></span>
    <span class="stamp">TAM: <strong>${esc(f.tamanho || "Todos")}</strong></span>
    <span class="stamp">MARCA: <strong>${esc(f.marca || "INCOPISOS")}</strong></span>
    ${rep ? `<span class="stamp stamp-dark">${esc(rep)}</span>` : ""}
  `;

  const dot = document.getElementById("pulseDot");
  const badge = document.getElementById("statusBadge");
  const btnSync = document.getElementById("btnSync");
  const spinner = document.getElementById("syncSpinner");
  const btnSyncText = document.getElementById("btnSyncText");

  dot.className = "pulse-dot";
  if (isStaticMode()) {
    badge.textContent = `Online · Atualização ${st.interval_minutes} min`;
    btnSync.disabled = false;
    spinner.hidden = true;
    btnSyncText.textContent = "Recarregar Dados";
  } else if (st.is_syncing) {
    dot.classList.add("syncing");
    badge.textContent = "Coletando portal e imagens...";
    btnSync.disabled = true;
    spinner.hidden = false;
    btnSyncText.textContent = "Atualizando...";
  } else {
    btnSync.disabled = false;
    spinner.hidden = true;
    btnSyncText.textContent = "Atualizar Agora";

    if (st.last_attempt?.status === "error") {
      dot.classList.add("error");
      badge.textContent = "Erro na última coleta";
    } else if (st.latest_run?.status === "demo") {
      badge.textContent = "Modo Demonstração";
    } else if (st.latest_run?.status === "success") {
      badge.textContent = "Conectado · Automático 15 min";
    } else {
      badge.textContent = "Aguardando coleta";
    }
  }

  const banners = [];
  if (!st.has_credentials) {
    banners.push(`
      <div class="banner banner-info">
        <div>
          <strong>Modo demonstração ativo:</strong> configure seu usuário e senha do portal Incopisos para ativar a coleta automática a cada ${st.interval_minutes} minutos e baixar as fotos reais dos pisos.
        </div>
        <button class="btn-electric inline" id="btnBannerConfig" type="button">Configurar Login</button>
      </div>
    `);
  }

  if (st.last_attempt?.status === "error" && st.last_attempt?.error_message) {
    banners.push(`
      <div class="banner banner-error">
        <div>
          <strong>Última tentativa falhou (${formatDateTimeBR(st.last_attempt.finished_at)}):</strong>
          ${esc(st.last_attempt.error_message)}
        </div>
      </div>
    `);
  }

  const onlinePill = document.getElementById("onlineLinkPill");
  if (onlinePill) {
    if (!isStaticMode() && st.has_github_publish && st.public_pages_url) {
      onlinePill.href = st.public_pages_url;
      onlinePill.textContent =
        st.last_publish?.status === "error"
          ? "Erro ao publicar online"
          : "Abrir Site Online ↗";
      onlinePill.hidden = false;
    } else {
      onlinePill.hidden = true;
    }
  }

  if (st.last_publish?.status === "error" && st.last_publish?.error) {
    banners.push(`
      <div class="banner banner-error">
        <div>
          <strong>Erro na publicação online (GitHub Pages):</strong>
          ${esc(st.last_publish.error)}
        </div>
      </div>
    `);
  }

  document.getElementById("bannersContainer").innerHTML = banners.join("");
  const btnBannerCfg = document.getElementById("btnBannerConfig");
  if (btnBannerCfg) btnBannerCfg.addEventListener("click", openConfigModal);

  updateCountdown();
}

/* ---------- KPI & Stock Rendering ---------- */

function renderKPIs(run, fsum) {
  if (run) {
    document.getElementById("kpiTotalM2").textContent = `${fmtNum.format(run.total_metragem)} m²`;
    document.getElementById("kpiTotalRows").textContent =
      `${fmtInt.format(run.grouped_rows)} linhas tratadas (de ${fmtInt.format(run.raw_rows)})`;

    document.getElementById("kpiReadyM2").textContent = `${fmtNum.format(run.ready_metragem)} m²`;
    const readyRows = Math.max(0, run.grouped_rows - run.forecast_rows);
    document.getElementById("kpiReadyRows").textContent = `${fmtInt.format(readyRows)} lotes`;

    document.getElementById("kpiForecastM2").textContent = `${fmtNum.format(run.forecast_metragem)} m²`;
    document.getElementById("kpiForecastRows").textContent = `${fmtInt.format(run.forecast_rows)} linhas`;

    document.getElementById("kpiUniqueSkus").textContent = fmtInt.format(run.unique_products ?? 0);
    document.getElementById("kpiMergedInfo").textContent =
      run.merged_duplicates > 0
        ? `${fmtInt.format(run.merged_duplicates)} idênticas somadas`
        : "0 duplicadas idênticas";

    const callout = document.getElementById("forecastCallout");
    if (run.forecast_rows > 0) {
      callout.hidden = false;
      document.getElementById("forecastCalloutMsg").textContent =
        `${fmtInt.format(run.forecast_rows)} lotes (${fmtNum.format(run.forecast_metragem)} m²) possuem data de previsão em destaque.`;
    } else {
      callout.hidden = true;
    }
  }

  document.getElementById("filteredCounter").textContent =
    `${fmtInt.format(fsum.rows || 0)} itens exibidos · ${fmtNum.format(fsum.total_metragem || 0)} m²`;
}

function renderEditorialView(items) {
  const container = document.getElementById("editorialList");
  if (!items.length) {
    container.innerHTML = `<div class="empty-state">Nenhuma cerâmica encontrada com os filtros atuais.</div>`;
    return;
  }

  container.innerHTML = items
    .map((item, idx) => {
      const thumbHtml = item.image_url
        ? `<img src="${esc(item.image_url)}" alt="${esc(item.produto)}" loading="lazy" />`
        : `<span class="tag-thumb-fallback">${esc((item.codigo || "PISO").slice(0, 4))}</span>`;

      const photoHint = item.image_url ? `<span class="photo-hint">● Ver foto</span>` : "";

      const forecastHtml = item.tem_previsao
        ? `<div class="forecast-pill-inline" title="${esc(item.observacao_previsao)}">
             ⚠ PREVISÃO: ${esc(item.previsao_producao)}
             <small>· sujeito a alteração diária</small>
           </div>`
        : `<span class="ready-inline">● Pronta entrega</span>`;

      const mergedHtml =
        item.linhas_agrupadas > 1
          ? `<span class="merged-pill" title="Metragem somada de ${item.linhas_agrupadas} linhas idênticas">∑ ${item.linhas_agrupadas} linhas</span>`
          : "";

      return `
        <article class="ledger-card ${item.tem_previsao ? "is-forecast" : ""}">
          <button
            type="button"
            class="product-tag"
            data-specimen-type="item"
            data-specimen-idx="${idx}"
            title="Passe o mouse para prévia da imagem · Clique para ampliar"
          >
            <div class="tag-thumb">${thumbHtml}</div>
            <div class="tag-copy">
              <div class="tag-top-line">
                <span class="sku-chip">${esc(item.codigo)}</span>
                ${photoHint}
              </div>
              <span class="tag-title">${esc(item.produto)}</span>
            </div>
          </button>

          <div class="ledger-specs">
            <div class="spec-chips">
              ${item.qualidade ? `<span class="spec-pill"><b>REF</b>${esc(item.qualidade)}</span>` : ""}
              ${item.bitola ? `<span class="spec-pill"><b>BIT</b>${esc(item.bitola)}</span>` : ""}
              ${item.tonalidade ? `<span class="spec-pill"><b>TON</b>${esc(item.tonalidade)}</span>` : ""}
              ${item.lote ? `<span class="spec-pill"><b>LOTE</b>${esc(item.lote)}</span>` : ""}
              ${item.ean ? `<span class="spec-pill"><b>EAN</b>${esc(item.ean)}</span>` : ""}
            </div>
            ${forecastHtml}
          </div>

          <div class="ledger-metric">
            <span class="metric-number">${fmtNum.format(item.metragem)}</span>
            <span class="metric-unit">m² em estoque</span>
            ${mergedHtml}
          </div>
        </article>
      `;
    })
    .join("");
}

function renderTableView(items) {
  const tbody = document.getElementById("stockTbody");
  if (!items.length) {
    tbody.innerHTML = `<tr><td colspan="9" class="empty-cell">Nenhum item encontrado com os filtros atuais.</td></tr>`;
    return;
  }

  tbody.innerHTML = items
    .map((item, idx) => {
      const miniImg = item.image_url
        ? `<img class="mini-dot-thumb" src="${esc(item.image_url)}" alt="" loading="lazy" />`
        : "";

      const prevCell = item.tem_previsao
        ? `<span class="forecast-pill-inline" title="${esc(item.observacao_previsao)}">⚠ ${esc(item.previsao_producao)}</span>`
        : `<span class="ready-inline">Pronta entrega</span>`;

      const mergedBadge =
        item.linhas_agrupadas > 1
          ? ` <span class="merged-pill">∑ ${item.linhas_agrupadas}</span>`
          : "";

      return `
        <tr class="${item.tem_previsao ? "row-forecast" : ""}">
          <td class="mono">${esc(item.codigo)}</td>
          <td>
            <button
              type="button"
              class="table-product-trigger"
              data-specimen-type="item"
              data-specimen-idx="${idx}"
            >
              ${miniImg}
              <span>${esc(item.produto)}</span>
            </button>
          </td>
          <td class="mono">${esc(item.ean)}</td>
          <td>${prevCell}</td>
          <td class="center mono">${esc(item.qualidade)}</td>
          <td class="center mono">${esc(item.bitola)}</td>
          <td class="center mono">${esc(item.tonalidade)}</td>
          <td class="mono">${esc(item.lote)}</td>
          <td class="num"><strong>${fmtNum.format(item.metragem)}</strong>${mergedBadge}</td>
        </tr>
      `;
    })
    .join("");
}

function renderBentoView(products) {
  const grid = document.getElementById("bentoGrid");
  if (!products.length) {
    grid.innerHTML = `<div class="empty-state">Nenhum produto encontrado para o filtro atual.</div>`;
    return;
  }

  grid.innerHTML = products
    .map((p, idx) => {
      const hasPrev = p.lotes_com_previsao > 0;
      const mediaHtml = p.image_url
        ? `<img src="${esc(p.image_url)}" alt="${esc(p.produto)}" loading="lazy" />`
        : `<div class="bento-media-empty">SEM IMAGEM EM CACHE</div>`;

      return `
        <article class="bento-card ${hasPrev ? "has-forecast" : ""}">
          <div
            class="bento-media"
            data-specimen-type="product"
            data-specimen-idx="${idx}"
            title="Passe o mouse para prévia · Clique para ampliar"
          >
            ${mediaHtml}
            <span class="bento-sku-badge">${esc(p.codigo)}</span>
            ${hasPrev ? `<span class="bento-forecast-badge">⚠ ${esc(p.datas_previsao[0] || "PREVISÃO")}</span>` : ""}
          </div>
          <div class="bento-body">
            <h3 class="bento-title">${esc(p.produto)}</h3>
            <div class="bento-metrics">
              <span class="bento-total">${fmtNum.format(p.metragem_total)} m²</span>
              <span class="bento-lots">${fmtInt.format(p.qtd_lotes)} lotes</span>
            </div>
            <div class="bento-foot">
              <span class="mono">${hasPrev ? `Prev.: ${fmtNum.format(p.metragem_previsao)} m²` : "100% Pronta entrega"}</span>
              <button class="bento-filter-link" data-filter-sku="${esc(p.codigo)}" type="button">Ver lotes →</button>
            </div>
          </div>
        </article>
      `;
    })
    .join("");
}

/* ---------- Hover Specimen Popover + Rail Preview + Lightbox ---------- */

function getSpecimenRecord(type, idx) {
  if (type === "product") {
    const p = state.products[idx];
    if (!p) return null;
    return {
      codigo: p.codigo,
      produto: p.produto,
      ean: p.ean,
      image_url: p.image_url,
      produto_url: p.produto_url,
      metragem: p.metragem_total,
      tem_previsao: p.lotes_com_previsao > 0,
      previsao_producao: (p.datas_previsao || []).join(", "),
      observacao_previsao:
        p.lotes_com_previsao > 0
          ? `PREVISÃO DE PRODUÇÃO: ${(p.datas_previsao || []).join(", ")} (${fmtNum.format(p.metragem_previsao)} m²)`
          : "",
      qualidade: "",
      bitola: "",
      tonalidade: "",
      lote: `${p.qtd_lotes} lotes`,
    };
  }
  return state.items[idx] || null;
}

function updateRailSpecimen(rec) {
  if (!rec) return;
  const img = document.getElementById("railSpecImg");
  const placeholder = document.getElementById("railSpecPlaceholder");
  document.getElementById("railSpecCode").textContent = rec.codigo || "SKU";
  document.getElementById("railSpecName").textContent = rec.produto || "";
  document.getElementById("railSpecMeta").textContent =
    `${fmtNum.format(rec.metragem)} m² · ${rec.lote ? `Lote ${rec.lote}` : "Estoque"}`;

  if (rec.image_url) {
    img.src = rec.image_url;
    img.alt = rec.produto;
    img.hidden = false;
    placeholder.hidden = true;
  } else {
    img.hidden = true;
    placeholder.hidden = false;
  }
}

function positionHoverCard(clientX, clientY) {
  const card = document.getElementById("hoverSpecimen");
  if (card.hidden) return;
  const pad = 18;
  const rect = card.getBoundingClientRect();
  const w = rect.width || 310;
  const h = rect.height || 340;

  let left = clientX + pad;
  let top = clientY - 24;

  if (left + w + 12 > window.innerWidth) {
    left = clientX - w - pad;
  }
  if (left < 12) left = 12;

  if (top + h + 12 > window.innerHeight) {
    top = window.innerHeight - h - 12;
  }
  if (top < 12) top = 12;

  card.style.left = `${left}px`;
  card.style.top = `${top}px`;
}

function showHoverSpecimen(rec, clientX, clientY) {
  if (!rec) return;
  updateRailSpecimen(rec);

  const card = document.getElementById("hoverSpecimen");
  const img = document.getElementById("hoverSpecImg");
  const empty = document.getElementById("hoverSpecEmpty");

  document.getElementById("hoverSpecSku").textContent = rec.codigo || "";
  document.getElementById("hoverSpecTitle").textContent = rec.produto || "";

  const metaChips = [
    `<span>${fmtNum.format(rec.metragem)} m²</span>`,
    rec.qualidade ? `<span>Ref ${esc(rec.qualidade)}</span>` : "",
    rec.bitola ? `<span>Bit ${esc(rec.bitola)}</span>` : "",
    rec.tonalidade ? `<span>Ton ${esc(rec.tonalidade)}</span>` : "",
    rec.lote ? `<span>Lote ${esc(rec.lote)}</span>` : "",
  ].filter(Boolean);
  document.getElementById("hoverSpecMeta").innerHTML = metaChips.join("");

  const fBox = document.getElementById("hoverSpecForecast");
  if (rec.tem_previsao) {
    fBox.hidden = false;
    fBox.textContent = `⚠ Previsão de Produção: ${rec.previsao_producao}`;
  } else {
    fBox.hidden = true;
  }

  if (rec.image_url) {
    img.src = rec.image_url;
    img.alt = rec.produto;
    img.hidden = false;
    empty.hidden = true;
  } else {
    img.hidden = true;
    empty.hidden = false;
  }

  card.hidden = false;
  positionHoverCard(clientX, clientY);
}

function hideHoverSpecimen() {
  document.getElementById("hoverSpecimen").hidden = true;
}

function openLightbox(rec) {
  if (!rec) return;
  hideHoverSpecimen();
  document.getElementById("lightboxSku").textContent = rec.codigo || "SKU";
  document.getElementById("lightboxTitle").textContent = rec.produto || "Amostra";

  const img = document.getElementById("lightboxImg");
  const noPhoto = document.getElementById("lightboxNoPhoto");
  if (rec.image_url) {
    img.src = rec.image_url;
    img.alt = rec.produto;
    img.hidden = false;
    noPhoto.hidden = true;
  } else {
    img.hidden = true;
    noPhoto.hidden = false;
  }

  const fBox = document.getElementById("lightboxForecast");
  if (rec.tem_previsao) {
    fBox.hidden = false;
    fBox.textContent = rec.observacao_previsao || `⚠ PREVISÃO DE PRODUÇÃO: ${rec.previsao_producao}`;
  } else {
    fBox.hidden = true;
  }

  const specs = [
    ["Metragem", `${fmtNum.format(rec.metragem)} m²`],
    ["Código", rec.codigo || "—"],
    ["EAN", rec.ean || "—"],
    ["Lote", rec.lote || "—"],
    ["Referência", rec.qualidade || "—"],
    ["Bitola / Ton.", [rec.bitola, rec.tonalidade].filter(Boolean).join(" / ") || "—"],
  ];
  document.getElementById("lightboxSpecs").innerHTML = specs
    .map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`)
    .join("");

  const extLink = document.getElementById("lightboxExternalLink");
  if (rec.produto_url) {
    extLink.href = rec.produto_url;
    extLink.hidden = false;
  } else {
    extLink.hidden = true;
  }

  const filterBtn = document.getElementById("lightboxFilterSku");
  filterBtn.dataset.sku = rec.codigo || "";

  document.getElementById("lightboxModal").hidden = false;
}

/* ---------- Client-Side Filtering (Static Cloud Mode) ---------- */

function filterStaticData() {
  const raw = state.staticRaw;
  if (!raw) return;

  const q = state.search.trim().toLowerCase();
  const filteredItems = (raw.items || []).filter((i) => {
    if (state.previsao === "forecast" && !i.tem_previsao) return false;
    if (state.previsao === "ready" && i.tem_previsao) return false;
    if (!q) return true;
    const hay = [
      i.codigo,
      i.produto,
      i.ean,
      i.lote,
      i.tonalidade,
      i.bitola,
      i.previsao_producao,
    ]
      .join(" ")
      .toLowerCase();
    return hay.includes(q);
  });

  const dir = state.sortDir === "desc" ? -1 : 1;
  const col = state.sortBy;
  filteredItems.sort((a, b) => {
    let va;
    let vb;
    if (col === "metragem") {
      va = Number(a.metragem || 0);
      vb = Number(b.metragem || 0);
      return (va - vb) * dir;
    }
    if (col === "previsao_producao") {
      va = a.previsao_iso || "9999-12-31";
      vb = b.previsao_iso || "9999-12-31";
    } else {
      va = String(a[col] || "").toLowerCase();
      vb = String(b[col] || "").toLowerCase();
    }
    if (va < vb) return -1 * dir;
    if (va > vb) return 1 * dir;
    return String(a.codigo || "").localeCompare(String(b.codigo || ""));
  });

  const totalM2 = filteredItems.reduce((acc, i) => acc + Number(i.metragem || 0), 0);
  state.items = filteredItems;
  renderKPIs(raw.run, {
    rows: filteredItems.length,
    total_metragem: Math.round(totalM2 * 100) / 100,
  });

  if (state.tab === "editorial") {
    renderEditorialView(state.items);
  } else if (state.tab === "table") {
    renderTableView(state.items);
  } else if (state.tab === "bento") {
    state.products = (raw.products || []).filter((p) => {
      if (!q) return true;
      return `${p.codigo} ${p.produto} ${p.ean}`.toLowerCase().includes(q);
    });
    renderBentoView(state.products);
  }

  const firstWithImg = state.items.find((i) => i.image_url);
  if (firstWithImg && document.getElementById("railSpecImg").hidden) {
    updateRailSpecimen(firstWithImg);
  }
}

async function loadStaticSnapshot(showFeedback = false) {
  try {
    const raw = await fetchJson(`./data/stock.json?t=${Date.now()}`);
    state.staticRaw = raw;
    renderStatus({
      is_syncing: false,
      has_credentials: true,
      interval_minutes: raw.interval_minutes || 15,
      filters: raw.run?.filters || {},
      latest_run: raw.run,
      last_attempt: raw.run,
    });
    filterStaticData();
    if (showFeedback) {
      showToast("Dados recarregados com a última atualização da nuvem!");
    }
  } catch (err) {
    console.error("Erro ao carregar stock.json:", err);
    showToast(`Erro ao carregar dados: ${err.message}`, 6000);
  } finally {
    clearTimeout(state.pollTimer);
    state.pollTimer = setTimeout(() => loadStaticSnapshot(false), 180000);
  }
}

/* ---------- Data Fetching ---------- */

async function loadData() {
  if (isStaticMode()) {
    filterStaticData();
    return;
  }

  const params = new URLSearchParams({
    search: state.search,
    previsao: state.previsao,
    sort_by: state.sortBy,
    sort_dir: state.sortDir,
  });

  const stockPromise = fetchJson(`/api/stock?${params.toString()}`);
  const prodPromise =
    state.tab === "bento"
      ? fetchJson(`/api/products?${new URLSearchParams({ search: state.search }).toString()}`)
      : Promise.resolve(null);

  const [stockData, prodData] = await Promise.all([stockPromise, prodPromise]);
  state.items = stockData.items || [];
  renderKPIs(stockData.run, stockData.filtered_summary || {});

  if (state.tab === "editorial") {
    renderEditorialView(state.items);
  } else if (state.tab === "table") {
    renderTableView(state.items);
  } else if (state.tab === "bento" && prodData) {
    state.products = prodData.products || [];
    renderBentoView(state.products);
  }

  // Show first item with image in the rail mini-preview by default
  const firstWithImg = state.items.find((i) => i.image_url);
  if (firstWithImg && document.getElementById("railSpecImg").hidden) {
    updateRailSpecimen(firstWithImg);
  }
}

async function refreshAll(forceReloadData = false) {
  try {
    const st = await fetchJson("/api/status");
    const newRunId = st.latest_run?.id ?? null;
    const changed = newRunId !== state.lastRunId;
    renderStatus(st);

    if (forceReloadData || changed) {
      state.lastRunId = newRunId;
      await loadData();
    }

    clearTimeout(state.pollTimer);
    state.pollTimer = setTimeout(
      () => refreshAll(false),
      st.is_syncing ? 2500 : 15000
    );
  } catch (err) {
    console.error("Erro ao consultar status:", err);
    clearTimeout(state.pollTimer);
    state.pollTimer = setTimeout(() => refreshAll(false), 15000);
  }
}

/* ---------- Modals ---------- */

function openConfigModal() {
  const modal = document.getElementById("configModal");
  const userInput = document.getElementById("cfgUser");
  const passInput = document.getElementById("cfgPass");
  const sisSelect = document.getElementById("cfgSistema");
  const ghRepoInput = document.getElementById("cfgGhRepo");
  const ghTokenInput = document.getElementById("cfgGhToken");

  userInput.value = state.status?.portal_user || "";
  passInput.value = "";
  passInput.placeholder = state.status?.has_credentials
    ? "Deixe em branco para manter a senha atual"
    : "Digite sua senha do portal";
  passInput.required = !state.status?.has_credentials;
  sisSelect.value = state.status?.portal_sistema || "PED";

  if (ghRepoInput) {
    ghRepoInput.value = state.status?.gh_repo || "denisflopes/incopisos-estoque";
  }
  if (ghTokenInput) {
    ghTokenInput.value = "";
    ghTokenInput.placeholder = state.status?.has_github_publish
      ? "Token já configurado (deixe em branco para manter)"
      : "Cole seu token github_pat_... para publicar online";
  }

  modal.hidden = false;
  setTimeout(() => userInput.focus(), 50);
}

async function openHistoryModal() {
  const modal = document.getElementById("historyModal");
  const tbody = document.getElementById("historyTbody");
  tbody.innerHTML = `<tr><td colspan="8" class="empty-cell">Carregando histórico...</td></tr>`;
  modal.hidden = false;

  try {
    const data = await fetchJson("/api/history?limit=30");
    const runs = data.runs || [];
    if (!runs.length) {
      tbody.innerHTML = `<tr><td colspan="8" class="empty-cell">Nenhuma execução registrada.</td></tr>`;
      return;
    }
    tbody.innerHTML = runs
      .map((r) => {
        const cls = r.status === "success" ? "ok" : r.status === "error" ? "err" : "";
        const detail =
          r.error_message ||
          (r.status === "demo" ? "Demonstração" : r.representante || "Coleta concluída");
        return `
          <tr>
            <td class="mono">#${r.id}</td>
            <td>${formatDateTimeBR(r.started_at)}</td>
            <td><span class="status-pill-mini ${cls}">${esc(r.status)}</span></td>
            <td class="num">${fmtInt.format(r.raw_rows)}</td>
            <td class="num">${fmtInt.format(r.grouped_rows)}</td>
            <td class="num">${fmtInt.format(r.merged_duplicates)}</td>
            <td class="num">${fmtNum.format(r.total_metragem)}</td>
            <td>${esc(detail)}</td>
          </tr>
        `;
      })
      .join("");
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="8" class="empty-cell">Erro: ${esc(err.message)}</td></tr>`;
  }
}

function setActiveTab(tab) {
  state.tab = tab;
  document.querySelectorAll(".view-pill").forEach((b) => {
    const active = b.dataset.tab === tab;
    b.classList.toggle("active", active);
    b.setAttribute("aria-selected", String(active));
  });
  document.getElementById("editorialView").hidden = tab !== "editorial";
  document.getElementById("bentoView").hidden = tab !== "bento";
  document.getElementById("tableView").hidden = tab !== "table";
  document.getElementById("stockControlsBar").hidden = tab === "bento";
  hideHoverSpecimen();
  loadData();
}

function setPrevisaoFilter(value) {
  state.previsao = value;
  document.querySelectorAll(".seg-chip").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.previsao === value);
  });
  loadData();
}

function filterBySku(sku) {
  if (!sku) return;
  state.search = sku;
  document.getElementById("searchInput").value = sku;
  document.getElementById("lightboxModal").hidden = true;
  setActiveTab("editorial");
}

/* ---------- Events ---------- */

function bindEvents() {
  // View switcher
  document.querySelectorAll(".view-pill").forEach((btn) => {
    btn.addEventListener("click", () => setActiveTab(btn.dataset.tab));
  });

  // Search debounce
  let searchTimer = null;
  document.getElementById("searchInput").addEventListener("input", (e) => {
    state.search = e.target.value;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => loadData(), 160);
  });

  // Forecast filter pills
  document.querySelectorAll(".seg-chip").forEach((btn) => {
    btn.addEventListener("click", () => setPrevisaoFilter(btn.dataset.previsao));
  });

  document.getElementById("btnFilterForecastQuick").addEventListener("click", () => {
    if (state.tab === "bento") setActiveTab("editorial");
    setPrevisaoFilter(state.previsao === "forecast" ? "all" : "forecast");
  });

  // Sort controls
  const sortSelect = document.getElementById("sortBySelect");
  const btnSortDir = document.getElementById("btnSortDir");

  sortSelect.addEventListener("change", () => {
    state.sortBy = sortSelect.value;
    if (state.sortBy === "metragem") {
      state.sortDir = "desc";
      btnSortDir.textContent = "↓";
    }
    loadData();
  });

  btnSortDir.addEventListener("click", () => {
    state.sortDir = state.sortDir === "asc" ? "desc" : "asc";
    btnSortDir.textContent = state.sortDir === "asc" ? "↑" : "↓";
    loadData();
  });

  document.querySelectorAll(".sheet-table thead th[data-sort]").forEach((th) => {
    th.addEventListener("click", () => {
      const col = th.dataset.sort;
      if (state.sortBy === col) {
        state.sortDir = state.sortDir === "asc" ? "desc" : "asc";
      } else {
        state.sortBy = col;
        state.sortDir = col === "metragem" ? "desc" : "asc";
      }
      if ([...sortSelect.options].some((o) => o.value === col)) {
        sortSelect.value = col;
      }
      btnSortDir.textContent = state.sortDir === "asc" ? "↑" : "↓";
      loadData();
    });
  });

  // Delegated Hover & Click on ANY product tag across all 3 views
  const stage = document.querySelector(".butter-stage");

  stage.addEventListener("mouseover", (e) => {
    const trigger = e.target.closest("[data-specimen-idx]");
    if (!trigger) return;
    const rec = getSpecimenRecord(
      trigger.dataset.specimenType,
      Number(trigger.dataset.specimenIdx)
    );
    showHoverSpecimen(rec, e.clientX, e.clientY);
  });

  stage.addEventListener("mousemove", (e) => {
    const trigger = e.target.closest("[data-specimen-idx]");
    if (trigger) {
      positionHoverCard(e.clientX, e.clientY);
    } else {
      hideHoverSpecimen();
    }
  });

  stage.addEventListener("mouseleave", hideHoverSpecimen);

  stage.addEventListener("click", (e) => {
    const skuBtn = e.target.closest("[data-filter-sku]");
    if (skuBtn) {
      filterBySku(skuBtn.dataset.filterSku);
      return;
    }
    const trigger = e.target.closest("[data-specimen-idx]");
    if (!trigger) return;
    const rec = getSpecimenRecord(
      trigger.dataset.specimenType,
      Number(trigger.dataset.specimenIdx)
    );
    openLightbox(rec);
  });

  // Lightbox modal close & filter
  const lbModal = document.getElementById("lightboxModal");
  document.getElementById("btnCloseLightbox").addEventListener("click", () => {
    lbModal.hidden = true;
  });
  lbModal.addEventListener("click", (e) => {
    if (e.target === lbModal) lbModal.hidden = true;
  });
  document.getElementById("lightboxFilterSku").addEventListener("click", (e) => {
    filterBySku(e.currentTarget.dataset.sku);
  });

  // Sync Now / Reload Data
  document.getElementById("btnSync").addEventListener("click", async () => {
    if (isStaticMode()) {
      await loadStaticSnapshot(true);
      return;
    }
    try {
      const res = await fetchJson("/api/sync", { method: "POST" });
      showToast(res.message || "Sincronização iniciada!");
      refreshAll(false);
    } catch (err) {
      showToast(err.message, 6000);
    }
  });

  // Exports
  const exportUrl = (fmt) => {
    if (isStaticMode()) {
      window.location.href = `./data/estoque.${fmt}`;
      return;
    }
    const params = new URLSearchParams({
      search: state.search,
      previsao: state.previsao,
    });
    window.location.href = `/api/export/${fmt}?${params.toString()}`;
  };
  document.getElementById("btnExportXlsx").addEventListener("click", () => exportUrl("xlsx"));
  document.getElementById("btnExportCsv").addEventListener("click", () => exportUrl("csv"));

  // Config Login Modal
  const configModal = document.getElementById("configModal");
  document.getElementById("btnConfigLogin").addEventListener("click", openConfigModal);
  document.getElementById("btnCloseConfig").addEventListener("click", () => {
    configModal.hidden = true;
  });
  document.getElementById("btnCancelConfig").addEventListener("click", () => {
    configModal.hidden = true;
  });
  configModal.addEventListener("click", (e) => {
    if (e.target === configModal) configModal.hidden = true;
  });

  document.getElementById("configForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = document.getElementById("btnSaveConfig");
    btn.disabled = true;
    try {
      const res = await fetchJson("/api/credentials", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          portal_user: document.getElementById("cfgUser").value.trim(),
          portal_password: document.getElementById("cfgPass").value,
          portal_sistema: document.getElementById("cfgSistema").value,
          gh_repo: document.getElementById("cfgGhRepo")?.value.trim() || "",
          gh_token: document.getElementById("cfgGhToken")?.value.trim() || "",
          sync_now: true,
        }),
      });
      configModal.hidden = true;
      showToast(res.message || "Credenciais salvas!");
      refreshAll(false);
    } catch (err) {
      showToast(err.message, 6000);
    } finally {
      btn.disabled = false;
    }
  });

  // History Modal
  const historyModal = document.getElementById("historyModal");
  document.getElementById("btnHistory").addEventListener("click", openHistoryModal);
  document.getElementById("btnCloseHistory").addEventListener("click", () => {
    historyModal.hidden = true;
  });
  historyModal.addEventListener("click", (e) => {
    if (e.target === historyModal) historyModal.hidden = true;
  });

  // Escape key closes any open modal
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      lbModal.hidden = true;
      configModal.hidden = true;
      historyModal.hidden = true;
    }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  if (isStaticMode()) {
    // Hide local-only controls (no backend, no credentials on the public site!)
    document.getElementById("btnConfigLogin").hidden = true;
    document.getElementById("btnHistory").hidden = true;
    document.querySelector(".rail-utils").style.gridTemplateColumns = "1fr 1fr";
    bindEvents();
    loadStaticSnapshot(false);
    setInterval(updateCountdown, 30000);
    return;
  }

  bindEvents();
  refreshAll(true);
  setInterval(updateCountdown, 1000);
});
