const isStaticMode = () => document.body?.dataset?.mode === "static";

const state = {
  tab: "editorial", // editorial | bento | table
  search: "",
  referencia: "all", // all | EXTRA | COMERCIAL
  previsao: "all", // all | ready | forecast
  dimensao: "all", // all | exact dimension label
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

function normalizeRef(ref, qualidade = "") {
  const r = String(ref || "").trim().toUpperCase();
  if (r && r !== "TODOS") {
    if (r.includes("COM") || r.includes("CIAL") || r === "C" || r === "B") return "COMERCIAL";
    if (r.includes("EXTRA") || r === "A") return "EXTRA";
    return r;
  }
  const q = String(qualidade || "").trim().toUpperCase();
  if (q === "A" || q === "EXTRA" || q === "EXT") return "EXTRA";
  if (q === "C" || q === "B" || q.includes("COM") || q.includes("CIAL")) return "COMERCIAL";
  return q;
}

function renderRefBadge(ref, qualidade = "") {
  const norm = normalizeRef(ref, qualidade);
  if (!norm) return "";
  const cls =
    norm === "EXTRA"
      ? "ref-extra"
      : norm === "COMERCIAL"
        ? "ref-comercial"
        : "ref-other";
  const label =
    norm === "EXTRA"
      ? "Extra"
      : norm === "COMERCIAL"
        ? "Comercial"
        : norm;
  return `<span class="ref-badge ${cls}">${esc(label)}</span>`;
}

function renderDimBadge(dimensao) {
  const d = String(dimensao || "").trim();
  if (!d) return "";
  return `<span class="dim-badge" title="Dimensão ${esc(d)}">${esc(d)}</span>`;
}

function parseDimSortKey(dim) {
  const s = String(dim || "").trim();
  if (!s) return [999999, 999999, ""];
  const m = s.match(/(\d+(?:[,.]\d+)?)\s*[xX×]\s*(\d+(?:[,.]\d+)?)/);
  if (!m) return [999998, 999998, s.toLowerCase()];
  const w = parseFloat(m[1].replace(",", ".")) || 0;
  const h = parseFloat(m[2].replace(",", ".")) || 0;
  return [w, h, s.toLowerCase()];
}

function compareDimensoes(a, b) {
  const [aw, ah, as] = parseDimSortKey(a);
  const [bw, bh, bs] = parseDimSortKey(b);
  if (aw !== bw) return aw - bw;
  if (ah !== bh) return ah - bh;
  return as.localeCompare(bs);
}

function buildDimSearchAliases(dimensao) {
  const raw = String(dimensao || "").trim().toLowerCase();
  if (!raw) return "";
  const aliases = new Set([
    raw,
    raw.replace(/\s*[x×]\s*/g, "x"),
    raw.replace(/,/g, "."),
    raw.replace(/,/g, ".").replace(/\s*[x×]\s*/g, "x"),
  ]);
  const m = raw.match(/^(\d+)(?:[,.]\d+)?\s*[x×]\s*(\d+)(?:[,.]\d+)?(?:\s+(.*))?$/);
  if (m) {
    const [, w, h, suffix] = m;
    aliases.add(`${w}x${h}`);
    aliases.add(`${w} x ${h}`);
    if (suffix && suffix.trim()) {
      aliases.add(`${w}x${h} ${suffix.trim()}`);
      aliases.add(`${w} x ${h} ${suffix.trim()}`);
    }
  }
  return Array.from(aliases).join(" ");
}

function tokenizeSearchQuery(query) {
  const normalized = String(query || "")
    .trim()
    .toLowerCase()
    .replace(/(\d+(?:[,.]\d+)?)\s*[x×]\s*(\d+(?:[,.]\d+)?)/g, "$1x$2")
    .replace(/,/g, ".");
  if (!normalized) return [];
  return normalized.split(/\s+/).filter(Boolean);
}

function matchesSmartSearch(haystackText, dimensao, queryTokens) {
  if (!queryTokens.length) return true;
  const hay = `${haystackText} ${buildDimSearchAliases(dimensao)}`
    .toLowerCase()
    .replace(/,/g, ".");
  return queryTokens.every((tok) => hay.includes(tok));
}

function renderDimensionOptions(dimCounts) {
  const sel = document.getElementById("dimensaoSelect");
  if (!sel || !dimCounts) return;
  const entries = Object.entries(dimCounts).sort((a, b) => compareDimensoes(a[0], b[0]));
  const current = state.dimensao || "all";
  const optsHtml = [
    `<option value="all">Todas as dimensões (${fmtInt.format(entries.length)})</option>`,
    ...entries.map(
      ([dim, count]) =>
        `<option value="${esc(dim)}">${esc(dim)} (${fmtInt.format(count)})</option>`
    ),
  ].join("");
  sel.innerHTML = optsHtml;
  if (current !== "all" && entries.some(([dim]) => dim === current)) {
    sel.value = current;
  } else {
    sel.value = "all";
    state.dimensao = "all";
  }
  sel.classList.toggle("active-filter", sel.value !== "all");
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
    ? formatDateTimeBR(latest.finished_at)
    : "Sem coleta";

  let nextStr = `Ciclo ${st.interval_minutes}m`;
  if (isStaticMode()) {
    nextStr = `A cada ${st.interval_minutes} min`;
  } else if (st.next_sync_at) {
    const diffMs = new Date(st.next_sync_at).getTime() - Date.now();
    if (diffMs > 0) {
      const totalSec = Math.floor(diffMs / 1000);
      const mm = String(Math.floor(totalSec / 60)).padStart(2, "0");
      const ss = String(totalSec % 60).padStart(2, "0");
      nextStr = `Próx. ${mm}:${ss}`;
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
  const refText = (f.referencia || "EXTRA,COMERCIAL")
    .split(/[,;]+/)
    .map((s) => s.trim())
    .filter(Boolean)
    .join(" & ");

  document.getElementById("activeFilters").innerHTML = `
    <span>Ref: <strong>${esc(refText)}</strong></span>
    <span aria-hidden="true">·</span>
    <span>Marca: <strong>${esc(f.marca || "INCOPISOS")}</strong></span>
    ${rep ? `<span aria-hidden="true">·</span><span>${esc(rep)}</span>` : ""}
  `;

  const dot = document.getElementById("pulseDot");
  const badge = document.getElementById("statusBadge");
  const btnSync = document.getElementById("btnSync");
  const spinner = document.getElementById("syncSpinner");
  const btnSyncText = document.getElementById("btnSyncText");

  dot.className = "status-dot";
  if (isStaticMode()) {
    badge.textContent = "Online";
    btnSync.disabled = false;
    spinner.hidden = true;
    btnSyncText.textContent = "Recarregar";
  } else if (st.is_syncing) {
    dot.classList.add("syncing");
    badge.textContent = "Coletando portal...";
    btnSync.disabled = true;
    spinner.hidden = false;
    btnSyncText.textContent = "Atualizando...";
  } else {
    btnSync.disabled = false;
    spinner.hidden = true;
    btnSyncText.textContent = "Atualizar";

    if (st.last_attempt?.status === "error") {
      dot.classList.add("error");
      badge.textContent = "Erro na coleta";
    } else if (st.latest_run?.status === "demo") {
      badge.textContent = "Demonstração";
    } else if (st.latest_run?.status === "success") {
      badge.textContent = "Conectado";
    } else {
      badge.textContent = "Aguardando";
    }
  }

  const banners = [];
  if (!st.has_credentials && !isStaticMode()) {
    banners.push(`
      <div class="banner banner-info">
        <div>
          <strong>Modo demonstração:</strong> configure o usuário e senha do portal Incopisos para coletar os dados reais (Extra e Comercial) automaticamente a cada ${st.interval_minutes} minutos.
        </div>
        <button class="btn-primary" id="btnBannerConfig" type="button">Configurar Login</button>
      </div>
    `);
  }

  if (st.last_attempt?.status === "error" && st.last_attempt?.error_message) {
    banners.push(`
      <div class="banner banner-error">
        <div>
          <strong>Última coleta falhou (${formatDateTimeBR(st.last_attempt.finished_at)}):</strong>
          ${esc(st.last_attempt.error_message)}
        </div>
      </div>
    `);
  }

  document.getElementById("bannersContainer").innerHTML = banners.join("");
  const btnBannerCfg = document.getElementById("btnBannerConfig");
  if (btnBannerCfg) btnBannerCfg.addEventListener("click", openConfigModal);

  updateCountdown();
}

/* ---------- KPI & Reference Counts ---------- */

function renderReferenceCounts(counts) {
  if (!counts) return;
  document.getElementById("refCountAll").textContent = fmtInt.format(counts.all ?? 0);
  document.getElementById("refCountExtra").textContent = fmtInt.format(counts.EXTRA ?? 0);
  document.getElementById("refCountComercial").textContent = fmtInt.format(counts.COMERCIAL ?? 0);
}

function plural(n, singular, pluralWord) {
  return `${fmtInt.format(n)} ${n === 1 ? singular : pluralWord}`;
}

function renderKPIs(run, fsum, refCounts, dimCounts) {
  renderReferenceCounts(refCounts);
  if (dimCounts) renderDimensionOptions(dimCounts);

  const isFiltered =
    state.referencia !== "all" ||
    state.previsao !== "all" ||
    state.dimensao !== "all" ||
    state.search.trim() !== "";

  const scopeLabel =
    state.dimensao !== "all"
      ? `Estoque · ${state.dimensao}`
      : state.referencia === "EXTRA"
        ? "Estoque · Extra"
        : state.referencia === "COMERCIAL"
          ? "Estoque · Comercial"
          : "Estoque Total";
  document.getElementById("kpiScopeLabel").textContent = scopeLabel;

  if (isFiltered && fsum) {
    const rows = fsum.rows || 0;
    const forecastRows = fsum.forecast_rows || 0;
    const readyRows = Math.max(0, rows - forecastRows);
    document.getElementById("kpiTotalM2").textContent = `${fmtNum.format(fsum.total_metragem || 0)} m²`;
    document.getElementById("kpiTotalRows").textContent = `${plural(rows, "lote", "lotes")} no filtro`;
    document.getElementById("kpiReadyM2").textContent = `${fmtNum.format(fsum.ready_metragem || 0)} m²`;
    document.getElementById("kpiReadyRows").textContent = plural(readyRows, "lote", "lotes");
    document.getElementById("kpiForecastM2").textContent = `${fmtNum.format(fsum.forecast_metragem || 0)} m²`;
    document.getElementById("kpiForecastRows").textContent = plural(forecastRows, "lote", "lotes");
    document.getElementById("kpiUniqueSkus").textContent = fmtInt.format(fsum.unique_products ?? 0);
    document.getElementById("kpiMergedInfo").textContent =
      state.referencia === "all" ? "Filtro ativo" : `Ref. ${state.referencia}`;
  } else if (run) {
    document.getElementById("kpiTotalM2").textContent = `${fmtNum.format(run.total_metragem)} m²`;
    document.getElementById("kpiTotalRows").textContent =
      `${plural(run.grouped_rows, "lote", "lotes")} (de ${plural(run.raw_rows, "linha", "linhas")})`;

    document.getElementById("kpiReadyM2").textContent = `${fmtNum.format(run.ready_metragem)} m²`;
    const readyRows = Math.max(0, run.grouped_rows - run.forecast_rows);
    document.getElementById("kpiReadyRows").textContent = plural(readyRows, "lote", "lotes");

    document.getElementById("kpiForecastM2").textContent = `${fmtNum.format(run.forecast_metragem)} m²`;
    document.getElementById("kpiForecastRows").textContent = plural(run.forecast_rows, "lote", "lotes");

    document.getElementById("kpiUniqueSkus").textContent = fmtInt.format(run.unique_products ?? 0);
    const extraCount = refCounts?.EXTRA ?? 0;
    const comCount = refCounts?.COMERCIAL ?? 0;
    document.getElementById("kpiMergedInfo").textContent =
      `${fmtInt.format(extraCount)} Extra · ${fmtInt.format(comCount)} Comercial`;
  }

  const forecastRowsForCallout = isFiltered
    ? (fsum?.forecast_rows ?? 0)
    : (run?.forecast_rows ?? 0);
  const forecastM2ForCallout = isFiltered
    ? (fsum?.forecast_metragem ?? 0)
    : (run?.forecast_metragem ?? 0);

  const callout = document.getElementById("forecastCallout");
  if (forecastRowsForCallout > 0) {
    callout.hidden = false;
    document.getElementById("forecastCalloutMsg").textContent =
      `${plural(forecastRowsForCallout, "lote", "lotes")} (${fmtNum.format(forecastM2ForCallout)} m²) com previsão de produção.`;
  } else {
    callout.hidden = true;
  }

  document.getElementById("filteredCounter").textContent =
    `${plural(fsum?.rows || 0, "lote", "lotes")} · ${fmtNum.format(fsum?.total_metragem || 0)} m²`;
}

/* ---------- Views ---------- */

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

      const refBadge = renderRefBadge(item.referencia, item.qualidade);
      const dimBadge = renderDimBadge(item.dimensao);

      const specs = [
        item.bitola ? `<span class="spec-item"><span>Bit</span>${esc(item.bitola)}</span>` : "",
        item.tonalidade ? `<span class="spec-item"><span>Ton</span>${esc(item.tonalidade)}</span>` : "",
        item.lote ? `<span class="spec-item"><span>Lote</span>${esc(item.lote)}</span>` : "",
        item.ean ? `<span class="spec-item"><span>EAN</span>${esc(item.ean)}</span>` : "",
      ].filter(Boolean);

      const statusHtml = item.tem_previsao
        ? `<span class="forecast-pill" title="${esc(item.observacao_previsao)}">Previsão ${esc(item.previsao_producao)}</span>`
        : `<span class="ready-label">Pronta entrega</span>`;

      const mergedHtml =
        item.linhas_agrupadas > 1
          ? `<span class="merged-pill" title="Metragem somada de ${item.linhas_agrupadas} linhas idênticas">∑ ${item.linhas_agrupadas}</span>`
          : "";

      return `
        <article class="ledger-row ${item.tem_previsao ? "is-forecast" : ""}">
          <button
            type="button"
            class="product-trigger"
            data-specimen-type="item"
            data-specimen-idx="${idx}"
            title="Passe o mouse para prévia · Clique para detalhes"
          >
            <div class="tag-thumb">${thumbHtml}</div>
            <div class="tag-copy">
              <div class="tag-top-line">
                <span class="sku-code">${esc(item.codigo)}</span>
                ${refBadge}
                ${dimBadge}
              </div>
              <span class="tag-title">${esc(item.produto)}</span>
            </div>
          </button>

          <div class="ledger-specs">
            <div class="spec-line">${specs.join("")}</div>
            <div class="ledger-status-row">${statusHtml}</div>
          </div>

          <div class="ledger-metric">
            <span class="metric-number">${fmtNum.format(item.metragem)} m²</span>
            ${mergedHtml || `<span class="metric-unit">${esc(item.qualidade ? `Classe ${item.qualidade}` : "em estoque")}</span>`}
          </div>
        </article>
      `;
    })
    .join("");
}

function renderTableView(items) {
  const tbody = document.getElementById("stockTbody");
  if (!items.length) {
    tbody.innerHTML = `<tr><td colspan="10" class="empty-cell">Nenhum item encontrado com os filtros atuais.</td></tr>`;
    return;
  }

  tbody.innerHTML = items
    .map((item, idx) => {
      const miniImg = item.image_url
        ? `<img class="mini-dot-thumb" src="${esc(item.image_url)}" alt="" loading="lazy" />`
        : "";

      const refBadge = renderRefBadge(item.referencia, item.qualidade);

      const prevCell = item.tem_previsao
        ? `<span class="forecast-pill" title="${esc(item.observacao_previsao)}">${esc(item.previsao_producao)}</span>`
        : `<span class="ready-label">Pronta entrega</span>`;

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
          <td class="mono dim-cell">${esc(item.dimensao || "—")}</td>
          <td class="center">${refBadge || esc(item.qualidade)}</td>
          <td class="mono">${esc(item.ean)}</td>
          <td>${prevCell}</td>
          <td class="center mono">${esc(item.bitola)}</td>
          <td class="center mono">${esc(item.tonalidade)}</td>
          <td class="mono">${esc(item.lote)}</td>
          <td class="num mono"><strong>${fmtNum.format(item.metragem)}</strong>${mergedBadge}</td>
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
        : `<div class="bento-media-empty">Sem imagem em cache</div>`;

      const refBadge = renderRefBadge(p.referencia, p.qualidade);
      const dimBadge = renderDimBadge(p.dimensao);

      return `
        <article class="bento-card">
          <div
            class="bento-media"
            data-specimen-type="product"
            data-specimen-idx="${idx}"
            title="Clique para ampliar detalhes"
          >
            ${mediaHtml}
            <div class="bento-top-badges">
              <span class="bento-sku-badge">${esc(p.codigo)}</span>
              ${hasPrev ? `<span class="forecast-pill">${esc(p.datas_previsao[0] || "Previsão")}</span>` : ""}
            </div>
          </div>
          <div class="bento-body">
            <div class="bento-head-line">
              <div class="bento-head-badges">
                ${refBadge}
                ${dimBadge}
              </div>
              <span class="bento-lots">${fmtInt.format(p.qtd_lotes)} ${p.qtd_lotes === 1 ? "lote" : "lotes"}</span>
            </div>
            <h3 class="bento-title">${esc(p.produto)}</h3>
            <div class="bento-metrics">
              <span class="bento-total">${fmtNum.format(p.metragem_total)} m²</span>
              <button class="bento-filter-link" data-filter-sku="${esc(p.codigo)}" type="button">Ver lotes →</button>
            </div>
            <div class="bento-foot">
              <span class="mono">${hasPrev ? `Prev.: ${fmtNum.format(p.metragem_previsao)} m²` : "Pronta entrega"}</span>
            </div>
          </div>
        </article>
      `;
    })
    .join("");
}

/* ---------- Hover Specimen Popover & Lightbox ---------- */

function getSpecimenRecord(type, idx) {
  if (type === "product") {
    const p = state.products[idx];
    if (!p) return null;
    return {
      codigo: p.codigo,
      produto: p.produto,
      ean: p.ean,
      dimensao: p.dimensao || "",
      referencia: normalizeRef(p.referencia, p.qualidade),
      qualidade: p.qualidade || "",
      image_url: p.image_url,
      produto_url: p.produto_url,
      metragem: p.metragem_total,
      tem_previsao: p.lotes_com_previsao > 0,
      previsao_producao: (p.datas_previsao || []).join(", "),
      observacao_previsao:
        p.lotes_com_previsao > 0
          ? `Previsão de produção: ${(p.datas_previsao || []).join(", ")} (${fmtNum.format(p.metragem_previsao)} m²)`
          : "",
      bitola: "",
      tonalidade: "",
      lote: `${p.qtd_lotes} lotes`,
    };
  }
  return state.items[idx] || null;
}

function positionHoverCard(clientX, clientY) {
  const card = document.getElementById("hoverSpecimen");
  if (card.hidden) return;
  const pad = 18;
  const rect = card.getBoundingClientRect();
  const w = rect.width || 292;
  const h = rect.height || 310;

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

  const card = document.getElementById("hoverSpecimen");
  const img = document.getElementById("hoverSpecImg");
  const empty = document.getElementById("hoverSpecEmpty");

  const refNorm = normalizeRef(rec.referencia, rec.qualidade);
  document.getElementById("hoverSpecSku").textContent = rec.codigo || "";
  document.getElementById("hoverSpecTitle").textContent = rec.produto || "";

  const metaChips = [
    `<span>${fmtNum.format(rec.metragem)} m²</span>`,
    rec.dimensao ? `<span>${esc(rec.dimensao)}</span>` : "",
    refNorm ? `<span>${esc(refNorm)}</span>` : "",
    rec.bitola ? `<span>Bit ${esc(rec.bitola)}</span>` : "",
    rec.tonalidade ? `<span>Ton ${esc(rec.tonalidade)}</span>` : "",
    rec.lote ? `<span>Lote ${esc(rec.lote)}</span>` : "",
  ].filter(Boolean);
  document.getElementById("hoverSpecMeta").innerHTML = metaChips.join("");

  const fBox = document.getElementById("hoverSpecForecast");
  if (rec.tem_previsao) {
    fBox.hidden = false;
    fBox.textContent = `Previsão de produção: ${rec.previsao_producao}`;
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

  const refNorm = normalizeRef(rec.referencia, rec.qualidade);
  document.getElementById("lightboxSku").textContent = rec.codigo || "SKU";
  const lbRef = document.getElementById("lightboxRef");
  if (refNorm) {
    lbRef.hidden = false;
    lbRef.className = `ref-badge ${
      refNorm === "EXTRA" ? "ref-extra" : refNorm === "COMERCIAL" ? "ref-comercial" : "ref-other"
    }`;
    lbRef.textContent = refNorm === "EXTRA" ? "Extra" : refNorm === "COMERCIAL" ? "Comercial" : refNorm;
  } else {
    lbRef.hidden = true;
  }

  const lbDim = document.getElementById("lightboxDim");
  if (lbDim) {
    if (rec.dimensao) {
      lbDim.hidden = false;
      lbDim.textContent = rec.dimensao;
    } else {
      lbDim.hidden = true;
    }
  }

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
    fBox.textContent = rec.observacao_previsao || `Previsão de produção: ${rec.previsao_producao}`;
  } else {
    fBox.hidden = true;
  }

  const specs = [
    ["Metragem", `${fmtNum.format(rec.metragem)} m²`],
    ["Dimensão", rec.dimensao || "—"],
    ["Referência", refNorm ? `${refNorm}${rec.qualidade ? ` (${rec.qualidade})` : ""}` : (rec.qualidade || "—")],
    ["Código", rec.codigo || "—"],
    ["EAN", rec.ean || "—"],
    ["Lote", rec.lote || "—"],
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

function computeRefCounts(allItems) {
  const counts = { all: allItems.length, EXTRA: 0, COMERCIAL: 0 };
  for (const item of allItems) {
    const r = normalizeRef(item.referencia, item.qualidade);
    if (r) counts[r] = (counts[r] || 0) + 1;
  }
  return counts;
}

function computeDimCounts(allItems) {
  const counts = {};
  for (const item of allItems) {
    const d = String(item.dimensao || "").trim();
    if (d) counts[d] = (counts[d] || 0) + 1;
  }
  return counts;
}

function filterStaticData() {
  const raw = state.staticRaw;
  if (!raw) return;

  const allItems = raw.items || [];
  const refCounts = computeRefCounts(allItems);
  const dimCounts = computeDimCounts(allItems);

  const queryTokens = tokenizeSearchQuery(state.search);
  const filteredItems = allItems.filter((i) => {
    const itemRef = normalizeRef(i.referencia, i.qualidade);
    if (state.referencia !== "all" && itemRef !== state.referencia) return false;
    if (state.dimensao !== "all" && String(i.dimensao || "").trim() !== state.dimensao) return false;
    if (state.previsao === "forecast" && !i.tem_previsao) return false;
    if (state.previsao === "ready" && i.tem_previsao) return false;
    if (!queryTokens.length) return true;
    const hay = [
      i.codigo,
      i.produto,
      i.ean,
      itemRef,
      i.qualidade,
      i.lote,
      i.tonalidade,
      i.bitola,
      i.previsao_producao,
    ].join(" ");
    return matchesSmartSearch(hay, i.dimensao, queryTokens);
  });

  const dir = state.sortDir === "desc" ? -1 : 1;
  const col = state.sortBy;
  filteredItems.sort((a, b) => {
    if (col === "metragem") {
      return (Number(a.metragem || 0) - Number(b.metragem || 0)) * dir;
    }
    if (col === "dimensao") {
      const cmp = compareDimensoes(a.dimensao, b.dimensao);
      if (cmp !== 0) return cmp * dir;
      return String(a.produto || "").localeCompare(String(b.produto || ""));
    }
    let va;
    let vb;
    if (col === "previsao_producao") {
      va = a.previsao_iso || "9999-12-31";
      vb = b.previsao_iso || "9999-12-31";
    } else if (col === "referencia") {
      va = normalizeRef(a.referencia, a.qualidade).toLowerCase();
      vb = normalizeRef(b.referencia, b.qualidade).toLowerCase();
    } else {
      va = String(a[col] || "").toLowerCase();
      vb = String(b[col] || "").toLowerCase();
    }
    if (va < vb) return -1 * dir;
    if (va > vb) return 1 * dir;
    return String(a.codigo || "").localeCompare(String(b.codigo || ""));
  });

  const totalM2 = filteredItems.reduce((acc, i) => acc + Number(i.metragem || 0), 0);
  const forecastItems = filteredItems.filter((i) => i.tem_previsao);
  const forecastM2 = forecastItems.reduce((acc, i) => acc + Number(i.metragem || 0), 0);
  const uniqueSkus = new Set(filteredItems.map((i) => i.codigo).filter(Boolean)).size;

  state.items = filteredItems;
  renderKPIs(
    raw.run,
    {
      rows: filteredItems.length,
      unique_products: uniqueSkus,
      total_metragem: Math.round(totalM2 * 100) / 100,
      ready_metragem: Math.round((totalM2 - forecastM2) * 100) / 100,
      forecast_metragem: Math.round(forecastM2 * 100) / 100,
      forecast_rows: forecastItems.length,
    },
    refCounts,
    dimCounts
  );

  if (state.tab === "editorial") {
    renderEditorialView(state.items);
  } else if (state.tab === "table") {
    renderTableView(state.items);
  } else if (state.tab === "bento") {
    state.products = (raw.products || []).filter((p) => {
      const pRef = normalizeRef(p.referencia, p.qualidade);
      if (state.referencia !== "all" && pRef !== state.referencia) return false;
      if (state.dimensao !== "all" && String(p.dimensao || "").trim() !== state.dimensao) return false;
      if (state.previsao === "forecast" && !(p.lotes_com_previsao > 0)) return false;
      if (state.previsao === "ready" && !(p.metragem_pronta > 0)) return false;
      if (!queryTokens.length) return true;
      return matchesSmartSearch(
        `${p.codigo} ${p.produto} ${p.ean} ${pRef}`,
        p.dimensao,
        queryTokens
      );
    });
    renderBentoView(state.products);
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
      showToast("Dados recarregados com a última atualização.");
    }
  } catch (err) {
    console.error("Erro ao carregar stock.json:", err);
    showToast(`Erro ao carregar dados: ${err.message}`, 6000);
  } finally {
    clearTimeout(state.pollTimer);
    state.pollTimer = setTimeout(() => loadStaticSnapshot(false), 180000);
  }
}

/* ---------- Data Fetching (Backend API Mode) ---------- */

async function loadData() {
  if (isStaticMode()) {
    filterStaticData();
    return;
  }

  const params = new URLSearchParams({
    search: state.search,
    referencia: state.referencia,
    previsao: state.previsao,
    dimensao: state.dimensao,
    sort_by: state.sortBy,
    sort_dir: state.sortDir,
  });

  const stockPromise = fetchJson(`/api/stock?${params.toString()}`);
  const prodPromise =
    state.tab === "bento"
      ? fetchJson(
          `/api/products?${new URLSearchParams({
            search: state.search,
            referencia: state.referencia,
            previsao: state.previsao,
            dimensao: state.dimensao,
          }).toString()}`
        )
      : Promise.resolve(null);

  const [stockData, prodData] = await Promise.all([stockPromise, prodPromise]);
  state.items = stockData.items || [];
  renderKPIs(
    stockData.run,
    stockData.filtered_summary || {},
    stockData.reference_counts,
    stockData.dimension_counts
  );

  if (state.tab === "editorial") {
    renderEditorialView(state.items);
  } else if (state.tab === "table") {
    renderTableView(state.items);
  } else if (state.tab === "bento" && prodData) {
    state.products = prodData.products || [];
    renderBentoView(state.products);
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

/* ---------- Modals & Filter Helpers ---------- */

function openConfigModal() {
  const modal = document.getElementById("configModal");
  const userInput = document.getElementById("cfgUser");
  const passInput = document.getElementById("cfgPass");
  const sisSelect = document.getElementById("cfgSistema");

  userInput.value = state.status?.portal_user || "";
  passInput.value = "";
  passInput.placeholder = state.status?.has_credentials
    ? "Deixe em branco para manter a senha atual"
    : "Digite sua senha do portal";
  passInput.required = !state.status?.has_credentials;
  sisSelect.value = state.status?.portal_sistema || "PED";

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
            <td class="num mono">${fmtInt.format(r.raw_rows)}</td>
            <td class="num mono">${fmtInt.format(r.grouped_rows)}</td>
            <td class="num mono">${fmtInt.format(r.merged_duplicates)}</td>
            <td class="num mono">${fmtNum.format(r.total_metragem)}</td>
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
  document.getElementById("sortControlsBar").hidden = tab === "bento";
  hideHoverSpecimen();
  loadData();
}

function setReferenciaFilter(value) {
  state.referencia = value;
  document.querySelectorAll(".seg-btn[data-referencia]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.referencia === value);
  });
  loadData();
}

function setPrevisaoFilter(value) {
  state.previsao = value;
  document.querySelectorAll(".seg-chip[data-previsao]").forEach((btn) => {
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

  // Referência switcher (Todas / Extra / Comercial)
  document.querySelectorAll(".seg-btn[data-referencia]").forEach((btn) => {
    btn.addEventListener("click", () => setReferenciaFilter(btn.dataset.referencia));
  });

  // Search debounce
  let searchTimer = null;
  document.getElementById("searchInput").addEventListener("input", (e) => {
    state.search = e.target.value;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => loadData(), 150);
  });

  // Availability filter pills
  document.querySelectorAll(".seg-chip[data-previsao]").forEach((btn) => {
    btn.addEventListener("click", () => setPrevisaoFilter(btn.dataset.previsao));
  });

  // Dimensão selector
  const dimSelect = document.getElementById("dimensaoSelect");
  if (dimSelect) {
    dimSelect.addEventListener("change", () => {
      state.dimensao = dimSelect.value || "all";
      dimSelect.classList.toggle("active-filter", state.dimensao !== "all");
      loadData();
    });
  }

  const toggleForecast = () => {
    setPrevisaoFilter(state.previsao === "forecast" ? "all" : "forecast");
  };
  document.getElementById("btnFilterForecastQuick").addEventListener("click", toggleForecast);
  document.getElementById("kpiForecastCard").addEventListener("click", toggleForecast);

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

  // Delegated Hover & Click on product triggers across all 3 views
  const mainEl = document.querySelector(".main-container");

  mainEl.addEventListener("mouseover", (e) => {
    const trigger = e.target.closest("[data-specimen-idx]");
    if (!trigger) return;
    const rec = getSpecimenRecord(
      trigger.dataset.specimenType,
      Number(trigger.dataset.specimenIdx)
    );
    showHoverSpecimen(rec, e.clientX, e.clientY);
  });

  mainEl.addEventListener("mousemove", (e) => {
    const trigger = e.target.closest("[data-specimen-idx]");
    if (trigger) {
      positionHoverCard(e.clientX, e.clientY);
    } else {
      hideHoverSpecimen();
    }
  });

  mainEl.addEventListener("mouseleave", hideHoverSpecimen);

  mainEl.addEventListener("click", (e) => {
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

  // Lightbox modal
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
      showToast(res.message || "Sincronização iniciada.");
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
      referencia: state.referencia,
      previsao: state.previsao,
      dimensao: state.dimensao,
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
          sync_now: true,
        }),
      });
      configModal.hidden = true;
      showToast(res.message || "Credenciais salvas.");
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
    document.getElementById("btnConfigLogin").hidden = true;
    document.getElementById("btnHistory").hidden = true;
    bindEvents();
    loadStaticSnapshot(false);
    setInterval(updateCountdown, 30000);
    return;
  }

  bindEvents();
  refreshAll(true);
  setInterval(updateCountdown, 1000);
});
