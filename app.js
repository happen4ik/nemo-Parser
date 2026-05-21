/* ── Theme ── */
(function () {
  // Поддерживаем оба формата: text-кнопка (Parser 2.x) и SVG-иконка (Parser 3.0)
  const saved = localStorage.getItem('nemo-theme') || localStorage.getItem('theme') || 'dark';
  document.documentElement.setAttribute('data-theme', saved);
  const btn = document.getElementById('theme-toggle');
  if (!btn) return;

  const SVG_SUN  = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="5"/><line x1="12" y1="1" x2="12" y2="3"/><line x1="12" y1="21" x2="12" y2="23"/><line x1="4.22" y1="4.22" x2="5.64" y2="5.64"/><line x1="18.36" y1="18.36" x2="19.78" y2="19.78"/><line x1="1" y1="12" x2="3" y2="12"/><line x1="21" y1="12" x2="23" y2="12"/><line x1="4.22" y1="19.78" x2="5.64" y2="18.36"/><line x1="18.36" y1="5.64" x2="19.78" y2="4.22"/></svg>';
  const SVG_MOON = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>';
  const isSvgBtn = !!btn.querySelector('svg');

  const update = (t) => {
    if (isSvgBtn) {
      btn.innerHTML = t === 'dark' ? SVG_SUN : SVG_MOON;
    } else {
      btn.textContent = t === 'dark' ? '☀ Светлая' : '🌙 Тёмная';
    }
  };
  update(saved);
  btn.dataset.themeListenerAttached = '1';
  btn.addEventListener('click', () => {
    const next = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    localStorage.setItem('nemo-theme', next);
    localStorage.setItem('theme', next);
    update(next);
  });
})();

/* ── State ── */
const state = {
  file: null,
  supplierName: '',
  previewData: null,
  search: '',
  selectedSuppliers: new Set(),
  sortBy: 'name',
  sortDir: 'asc',
  page: 1,
  pageSize: 100,
  totalItems: 0,
  suppliersList: [],
  // Конвертер валют
  currencyMode: false,   // false = USD, true = KZT
  usdKzt: null,          // текущий курс
  usdChange: null,       // изменение к предыдущему курсу
};

/* ── Upload Modal ── */
function openUploadModal() {
  document.getElementById('upload-modal').classList.remove('hidden');
  loadSuppliersList();
  refreshDatalist();
}
function closeUploadModal() {
  document.getElementById('upload-modal').classList.add('hidden');
}
// Закрытие по клику на оверлей
document.getElementById('upload-modal')?.addEventListener('click', e => {
  if (e.target === document.getElementById('upload-modal')) closeUploadModal();
});

/* ── Helpers ── */
function toast(msg, isError = false, duration = 3200) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.className = 'show' + (isError ? ' error' : '');
  clearTimeout(el._t);
  el._t = setTimeout(() => { el.className = ''; }, duration);
}

function fmt(val) {
  if (val === null || val === undefined || val === '') return '—';
  return val;
}

function fmtPrice(val) {
  if (val === null || val === undefined) return '—';
  return Number(val).toLocaleString('ru-RU', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function fmtQty(val) {
  if (val === null || val === undefined) return '—';
  const n = Number(val);
  return n % 1 === 0 ? n.toLocaleString('ru-RU') : n.toLocaleString('ru-RU', { maximumFractionDigits: 3 });
}

/* ── Tab switching ── */
function switchToTab(tab, activeBtn) {
  // Поддержка как Parser 2.x (nav button) так и Parser 3.0 (.nav-item в sidebar)
  document.querySelectorAll('nav button, .nav-item').forEach(b => b.classList.remove('active'));
  document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));
  if (activeBtn) activeBtn.classList.add('active');
  const panel = document.getElementById('tab-' + tab);
  if (panel) panel.classList.add('active');
  if (tab === 'main' || tab === 'prices') loadTable();
  if (tab === 'agents') loadAgents();
  if (tab === 'settings') { loadSettings(); loadSettingsCurrency(); loadAgents(); }
}

const gearBtn = document.getElementById('settings-gear-btn');
if (gearBtn) gearBtn.addEventListener('click', () => switchToTab('settings', null));

document.querySelectorAll('nav button').forEach(btn => {
  btn.addEventListener('click', () => switchToTab(btn.dataset.tab, btn));
});

/* ═══════════════════════════════════════
   UPLOAD TAB
═══════════════════════════════════════ */

const dropZone = document.getElementById('drop-zone');
const fileInput = document.getElementById('file-input');
const fileLabel = document.getElementById('file-label');
const uploadBtn = document.getElementById('upload-btn');
const supplierInput = document.getElementById('supplier-input');

dropZone.addEventListener('click', () => fileInput.click());
dropZone.addEventListener('dragover', e => { e.preventDefault(); dropZone.classList.add('drag-over'); });
dropZone.addEventListener('dragleave', () => dropZone.classList.remove('drag-over'));
dropZone.addEventListener('drop', e => {
  e.preventDefault();
  dropZone.classList.remove('drag-over');
  const f = e.dataTransfer.files[0];
  if (f) setFile(f);
});

fileInput.addEventListener('change', () => {
  if (fileInput.files[0]) setFile(fileInput.files[0]);
});

function setFile(f) {
  state.file = f;
  fileLabel.textContent = f.name;
  fileLabel.style.color = 'var(--text)';
  checkUploadReady();
}

supplierInput.addEventListener('input', () => {
  state.supplierName = supplierInput.value.trim();
  checkUploadReady();
});

function checkUploadReady() {
  uploadBtn.disabled = !(state.file && supplierInput.value.trim());
}

uploadBtn.addEventListener('click', doPreview);

async function doPreview() {
  const supplier = supplierInput.value.trim();
  if (!state.file || !supplier) return;

  uploadBtn.disabled = true;
  document.getElementById('upload-progress').classList.add('visible');

  const fd = new FormData();
  fd.append('file', state.file);
  fd.append('supplier', supplier);

  try {
    const res = await fetch('/api/upload/preview', { method: 'POST', body: fd });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || 'Ошибка сервера');
    }
    state.previewData = await res.json(); // { sheets: [...] }
    state.supplierName = supplier;
    openMappingModal();
  } catch (e) {
    toast(e.message, true);
  } finally {
    uploadBtn.disabled = false;
    document.getElementById('upload-progress').classList.remove('visible');
  }
}

/* ── Mapping modal ── */

function buildSelectHTML(columns, selectedVal) {
  return '<option value="">— не выбрано —</option>' +
    columns.map(c => `<option value="${esc(c)}" ${selectedVal === c ? 'selected' : ''}>${esc(c)}</option>`).join('');
}

function buildSampleTable(columns, sample) {
  if (!sample || !sample.length) return '';
  const cols = columns.slice(0, 10);
  return `<table>
    <thead><tr>${cols.map(c => `<th>${esc(c)}</th>`).join('')}</tr></thead>
    <tbody>${sample.map(row =>
      `<tr>${cols.map(c => `<td>${esc(row[c] ?? '')}</td>`).join('')}</tr>`
    ).join('')}</tbody>
  </table>`;
}

function openMappingModal() {
  const { sheets } = state.previewData;

  const tabsEl = document.getElementById('sheet-tabs');
  const panelsEl = document.getElementById('sheet-panels');
  tabsEl.innerHTML = '';
  panelsEl.innerHTML = '';

  const totalRows = sheets.reduce((s, sh) => s + sh.rows_total, 0);
  document.getElementById('modal-rows-info').textContent =
    `Листов: ${sheets.length} · Строк всего: ${totalRows.toLocaleString('ru-RU')}`;

  sheets.forEach((sh, idx) => {
    const label = sh.sheet || 'Лист';

    // tab button
    const tab = document.createElement('button');
    tab.className = 'sheet-tab' + (idx === 0 ? ' active' : '');
    tab.textContent = label;
    tab.dataset.idx = idx;
    tab.addEventListener('click', () => {
      document.querySelectorAll('.sheet-tab').forEach(t => t.classList.remove('active'));
      document.querySelectorAll('.sheet-panel').forEach(p => p.classList.remove('active'));
      tab.classList.add('active');
      document.getElementById(`sheet-panel-${idx}`).classList.add('active');
    });
    tabsEl.appendChild(tab);

    // panel
    const panel = document.createElement('div');
    panel.className = 'sheet-panel' + (idx === 0 ? ' active' : '');
    panel.id = `sheet-panel-${idx}`;
    panel.innerHTML = `
      <div class="mapping-grid">
        <label>Наименование</label>
        <select id="map-name-${idx}">${buildSelectHTML(sh.columns, sh.detected.name)}</select>
        <label>Артикул</label>
        <select id="map-article-${idx}">${buildSelectHTML(sh.columns, sh.detected.article)}</select>
        <label>Цена</label>
        <select id="map-price-${idx}">${buildSelectHTML(sh.columns, sh.detected.price)}</select>
        <label>РРЦ</label>
        <select id="map-retail-price-${idx}">${buildSelectHTML(sh.columns, sh.detected.retail_price || '')}</select>
        <label>Количество</label>
        <select id="map-quantity-${idx}">${buildSelectHTML(sh.columns, sh.detected.quantity)}</select>
      </div>
      <details>
        <summary style="cursor:pointer;font-size:13px;color:var(--muted);margin-bottom:6px">
          Предпросмотр · ${sh.rows_total.toLocaleString('ru-RU')} строк
        </summary>
        <div class="sample-table-wrap">${buildSampleTable(sh.columns, sh.sample)}</div>
      </details>
    `;
    panelsEl.appendChild(panel);
  });

  document.getElementById('mapping-modal').classList.remove('hidden');
}

function closeMappingModal() {
  document.getElementById('mapping-modal').classList.add('hidden');
}

document.getElementById('modal-close')?.addEventListener('click', closeMappingModal);
document.getElementById('modal-cancel')?.addEventListener('click', closeMappingModal);

document.getElementById('mapping-modal')?.addEventListener('click', e => {
  if (e.target === document.getElementById('mapping-modal')) closeMappingModal();
});

document.getElementById('modal-import')?.addEventListener('click', doImport);

async function doImport() {
  const importBtn = document.getElementById('modal-import');
  importBtn.disabled = true;
  importBtn.textContent = 'Импортирую...';

  const { sheets } = state.previewData;
  const mappings = sheets.map((sh, idx) => ({
    sheet: sh.sheet,
    col_name:         document.getElementById(`map-name-${idx}`).value,
    col_article:      document.getElementById(`map-article-${idx}`).value,
    col_price:        document.getElementById(`map-price-${idx}`).value,
    col_retail_price: document.getElementById(`map-retail-price-${idx}`).value,
    col_quantity:     document.getElementById(`map-quantity-${idx}`).value,
  }));

  const fd = new FormData();
  fd.append('file', state.file);
  fd.append('supplier', state.supplierName);
  fd.append('mappings_json', JSON.stringify(mappings));

  try {
    const res = await fetch('/api/upload/import', { method: 'POST', body: fd });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || 'Ошибка импорта');
    }
    const data = await res.json();
    closeMappingModal();
    closeUploadModal();
    loadTable();
    if (data.imported === 0) {
      // Build diagnostic hint
      let hint = '';
      if (data.diagnostics && data.diagnostics.length) {
        const d = data.diagnostics[0];
        const mapped = Object.entries(d.mapping).filter(([, v]) => v).map(([k, v]) => `${k}="${v}"`).join(', ');
        hint = ` Строк в файле: ${d.rows_in_file}. Маппинг: ${mapped || 'не задан'}. Убедитесь, что колонки "Наименование" и/или "Артикул" заданы верно.`;
      }
      toast(`⚠️ Импортировано 0 позиций.${hint}`, true, 8000);
    } else {
      toast(`✅ Импортировано ${data.imported.toLocaleString('ru-RU')} позиций (${data.suppliers.join(', ')})`);
    }
    state.file = null;
    fileLabel.textContent = 'Файл не выбран';
    fileLabel.style.color = 'var(--muted)';
    fileInput.value = '';
    uploadBtn.disabled = true;
    loadSuppliersList();
    refreshDatalist();
  } catch (e) {
    toast(e.message, true);
  } finally {
    importBtn.disabled = false;
    importBtn.textContent = '⬆ Импортировать';
  }
}

/* ── Suppliers list (upload tab) ── */

async function loadSuppliersList() {
  try {
    const res = await fetch('/api/suppliers');
    state.suppliersList = await res.json();
  } catch {
    state.suppliersList = [];
  }

  const container = document.getElementById('suppliers-list');
  if (!state.suppliersList.length) {
    container.innerHTML = '<span style="color:var(--muted)">Нет данных</span>';
    return;
  }

  container.innerHTML = state.suppliersList.map(s => `
    <div class="supplier-chip">
      <span>${esc(s.name)}</span>
      <span class="count">${s.count.toLocaleString('ru-RU')} поз.</span>
      <button title="Удалить поставщика" onclick="deleteSupplier('${esc(s.name)}')">✕</button>
    </div>
  `).join('');

  refreshDatalist();
  refreshSupplierCheckboxes();

  // Обновляем бейдж "Прайсы" в сайдбаре — количество поставщиков с активными прайсами
  const navCount = document.getElementById('nav-count');
  if (navCount) navCount.textContent = state.suppliersList.length;
}

function refreshDatalist() {
  const dl = document.getElementById('supplier-datalist');
  dl.innerHTML = state.suppliersList.map(s => `<option value="${esc(s.name)}">`).join('');
}

async function deleteSupplier(name) {
  if (!confirm(`Удалить все данные от поставщика «${name}»?`)) return;
  try {
    const res = await fetch(`/api/suppliers/${encodeURIComponent(name)}`, { method: 'DELETE' });
    if (!res.ok) throw new Error('Ошибка удаления');
    toast(`Поставщик «${name}» удалён`);
    loadSuppliersList();
    if (state.selectedSuppliers.has(name)) {
      state.selectedSuppliers.delete(name);
    }
    loadTable();
  } catch (e) {
    toast(e.message, true);
  }
}

/* ═══════════════════════════════════════
   TABLE TAB
═══════════════════════════════════════ */

const searchInput = document.getElementById('search-input');
let searchTimeout;

searchInput.addEventListener('input', () => {
  clearTimeout(searchTimeout);
  searchTimeout = setTimeout(() => {
    state.search = searchInput.value.trim();
    state.page = 1;
    loadTable();
  }, 300);
});

document.getElementById('export-btn').addEventListener('click', doExport);

/* Палитра цветов для поставщиков — назначается по индексу */
const SUPPLIER_PALETTE = [
  { color: '#3B7BFF', bg: 'rgba(59,123,255,.14)',  border: 'rgba(59,123,255,.35)'  }, // синий
  { color: '#1FD17A', bg: 'rgba(31,209,122,.14)',  border: 'rgba(31,209,122,.35)'  }, // зелёный
  { color: '#F5A524', bg: 'rgba(245,165,36,.14)',  border: 'rgba(245,165,36,.35)'  }, // янтарный
  { color: '#A855F7', bg: 'rgba(168,85,247,.14)',  border: 'rgba(168,85,247,.35)'  }, // фиолетовый
  { color: '#FF5C5C', bg: 'rgba(255,92,92,.14)',   border: 'rgba(255,92,92,.35)'   }, // красный
  { color: '#06B6D4', bg: 'rgba(6,182,212,.14)',   border: 'rgba(6,182,212,.35)'   }, // голубой
  { color: '#F97316', bg: 'rgba(249,115,22,.14)',  border: 'rgba(249,115,22,.35)'  }, // оранжевый
  { color: '#EC4899', bg: 'rgba(236,72,153,.14)',  border: 'rgba(236,72,153,.35)'  }, // розовый
];

/* Кэш: имя поставщика → индекс палитры */
const _supplierColorCache = {};

function getSupplierColor(name) {
  if (_supplierColorCache[name] === undefined) {
    // Берём корневое имя (до " / ") для единого цвета у SDC / Belkin и SDC / Dell
    const root = name.split(' / ')[0].trim();
    if (_supplierColorCache[root] === undefined) {
      const idx = Object.keys(_supplierColorCache).filter(k => !k.includes(' / ')).length;
      _supplierColorCache[root] = idx % SUPPLIER_PALETTE.length;
    }
    _supplierColorCache[name] = _supplierColorCache[root];
  }
  return SUPPLIER_PALETTE[_supplierColorCache[name]];
}

function refreshSupplierCheckboxes() {
  const container = document.getElementById('supplier-checkboxes');
  if (!state.suppliersList.length) {
    container.innerHTML = '<span style="color:var(--muted);font-size:13px">Нет поставщиков</span>';
    return;
  }

  container.innerHTML = state.suppliersList.map(s => {
    const p = getSupplierColor(s.name);
    const active = state.selectedSuppliers.size === 0 || state.selectedSuppliers.has(s.name);
    const inactiveCls = active ? '' : ' inactive';
    return `
    <label class="sup-chip${inactiveCls}" style="background:${p.bg};border-color:${p.border};color:${p.color}"
           onclick="toggleSupplier('${esc(s.name)}', this)">
      <span class="sup-chip-dot" style="background:${p.color}"></span>
      ${esc(s.name)}
      <span style="opacity:.6;font-size:11px;font-weight:500">${s.count.toLocaleString('ru-RU')}</span>
      <input type="checkbox" style="display:none" value="${esc(s.name)}" ${active ? 'checked' : ''}>
    </label>`;
  }).join('');
}

function toggleSupplier(name, labelEl) {
  const cb = labelEl.querySelector('input[type=checkbox]');
  const willCheck = !cb.checked;
  cb.checked = willCheck;
  if (willCheck) {
    state.selectedSuppliers.add(name);
    labelEl.classList.remove('inactive');
  } else {
    state.selectedSuppliers.delete(name);
    labelEl.classList.add('inactive');
  }
  state.page = 1;
  loadTable();
}

// sort by column header click
document.querySelectorAll('#main-table thead th').forEach(th => {
  th.addEventListener('click', () => {
    const col = th.dataset.col;
    if (state.sortBy === col) {
      state.sortDir = state.sortDir === 'asc' ? 'desc' : 'asc';
    } else {
      state.sortBy = col;
      state.sortDir = 'asc';
    }
    state.page = 1;
    loadTable();
  });
});

async function loadTable() {
  // also refresh suppliers list for checkboxes
  try {
    const res = await fetch('/api/suppliers');
    state.suppliersList = await res.json();
    refreshSupplierCheckboxes();
    refreshDatalist();
    // Обновляем KPI поставщиков сразу — до загрузки items
    try { updateKpiCards(state.totalItems || 0, state.totalItems || 0); } catch (_) {}
  } catch {}

  const params = new URLSearchParams({
    search: state.search,
    suppliers: [...state.selectedSuppliers].join(','),
    sort_by: state.sortBy,
    sort_dir: state.sortDir,
    page: state.page,
    page_size: state.pageSize,
  });

  let itemsData = null;
  try {
    const res = await fetch('/api/items?' + params);
    itemsData = await res.json();
  } catch (e) {
    toast('Ошибка загрузки данных', true);
  }

  if (itemsData) {
    state.totalItems = itemsData.total;
    state._lastItems = itemsData.items;
    try { renderTable(itemsData.items); } catch (_) {}
    try { renderPagination(itemsData.total); } catch (_) {}
    try { renderStats(itemsData.total); } catch (_) {}
    try { updateKpiCards(itemsData.total, itemsData.total_all ?? itemsData.total); } catch (_) {}
  }

  // update sort indicators
  document.querySelectorAll('#main-table thead th').forEach(th => {
    th.classList.remove('sorted-asc', 'sorted-desc');
    if (th.dataset.col === state.sortBy) {
      th.classList.add(state.sortDir === 'asc' ? 'sorted-asc' : 'sorted-desc');
    }
  });
}

function convertPrice(val, currency) {
  if (val === null || val === undefined) return null;
  // Конвертируем только USD-цены, если режим конвертации включён и курс установлен
  if (state.currencyMode && currency === 'USD' && state.usdKzt) return val * state.usdKzt;
  return val;
}

function fmtConverted(val, currency) {
  const v = convertPrice(val, currency);
  if (v === null || v === undefined) return '—';
  if (state.currencyMode && currency === 'USD' && state.usdKzt) {
    return Number(v).toLocaleString('ru-RU', { minimumFractionDigits: 0, maximumFractionDigits: 0 }) + ' ₸';
  }
  // Показываем значок валюты если валюта определена
  const formatted = fmtPrice(v);
  if (currency === 'USD') return '<span class="cur-badge cur-usd">$</span>' + formatted;
  if (currency === 'KZT') return formatted + '<span class="cur-badge cur-kzt"> ₸</span>';
  if (currency === 'RUB') return formatted + '<span class="cur-badge cur-rub"> ₽</span>';
  return formatted;
}

function renderTable(items) {
  const tbody = document.getElementById('main-tbody');
  if (!items.length) {
    tbody.innerHTML = '<tr><td colspan="7" class="no-data">Нет данных по текущему фильтру</td></tr>';
    return;
  }
  tbody.innerHTML = items.map(i => `
    <tr>
      <td title="${esc(i.supplier)}">${esc(i.supplier)}</td>
      <td class="cell-name" title="${esc(i.name)}"><span>${esc(i.name) || '<span style="color:var(--muted)">—</span>'}</span></td>
      <td title="${esc(i.article)}">${esc(i.article) || '<span style="color:var(--muted)">—</span>'}</td>
      <td class="price-cell">${fmtConverted(i.price, i.currency)}</td>
      <td class="price-cell">${fmtConverted(i.retail_price, i.currency)}</td>
      <td>${fmtQty(i.quantity)}</td>
      <td style="text-align:center;padding:4px 6px">
        ${i.article
          ? `<button class="btn btn-outline" style="padding:2px 8px;font-size:12px" title="Сравнить цены по артикулу"
               onclick="compareFromTable('${esc(i.article)}')">🔍</button>`
          : ''}
      </td>
    </tr>
  `).join('');
}

function compareFromTable(article) {
  const input = document.getElementById('compare-input');
  input.value = article;
  doCompare();
  document.getElementById('compare-section').scrollIntoView({ behavior: 'smooth', block: 'start' });
}

function renderStats(total) {
  const bar = document.getElementById('table-stats');
  const showing = Math.min(state.page * state.pageSize, total);
  const from = total ? (state.page - 1) * state.pageSize + 1 : 0;
  bar.innerHTML = `Показано <strong>${from}–${showing}</strong> из <strong>${total.toLocaleString('ru-RU')}</strong> позиций`;
}

function updateKpiCards(filtered, totalAll) {
  // Позиций — всего в базе
  const kpiTotal    = document.getElementById('kpi-total');
  const kpiTotalSub = document.getElementById('kpi-total-sub');
  if (kpiTotal) kpiTotal.textContent = totalAll.toLocaleString('ru-RU');
  if (kpiTotalSub) {
    const hasFilter = state.search || state.selectedSuppliers.size > 0;
    kpiTotalSub.textContent = hasFilter
      ? `в выборке: ${filtered.toLocaleString('ru-RU')}`
      : 'всего в базе';
  }

  // Поставщиков — считаем уникальные корневые имена (до " / ")
  const kpiSup    = document.getElementById('kpi-suppliers');
  const kpiSupSub = document.getElementById('kpi-suppliers-sub');
  const rootNames = [...new Set(
    state.suppliersList.map(s => (s.name || s).split(' / ')[0].trim())
  )].sort();
  if (kpiSup) kpiSup.textContent = rootNames.length;
  if (kpiSupSub) {
    const names = rootNames.slice(0, 4).join(' · ');
    const more  = rootNames.length > 4 ? ` +${rootNames.length - 4}` : '';
    kpiSupSub.textContent = names + more;
  }
}

function renderPagination(total) {
  const pages = Math.ceil(total / state.pageSize);
  const pg = document.getElementById('pagination');
  if (pages <= 1) { pg.innerHTML = ''; return; }

  const p = state.page;
  let html = '';

  html += `<button class="btn btn-outline" ${p <= 1 ? 'disabled' : ''} onclick="goPage(${p - 1})">‹ Назад</button>`;
  html += `<span>Стр. ${p} из ${pages}</span>`;
  html += `<button class="btn btn-outline" ${p >= pages ? 'disabled' : ''} onclick="goPage(${p + 1})">Вперёд ›</button>`;

  pg.innerHTML = html;
}

function goPage(p) {
  state.page = p;
  loadTable();
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

function doExport() {
  const params = new URLSearchParams({
    search: state.search,
    suppliers: [...state.selectedSuppliers].join(','),
    sort_by: state.sortBy,
    sort_dir: state.sortDir,
  });
  window.location = '/api/export?' + params;
}

/* ═══════════════════════════════════════
   COMPARE TAB
═══════════════════════════════════════ */

document.getElementById('compare-btn').addEventListener('click', doCompare);
document.getElementById('compare-input').addEventListener('keydown', e => {
  if (e.key === 'Enter') doCompare();
});

async function doCompare() {
  const article = document.getElementById('compare-input').value.trim();
  if (!article) return;

  const container = document.getElementById('compare-results');
  container.innerHTML = '<p style="color:var(--muted)">Загрузка...</p>';

  try {
    const res = await fetch('/api/compare?' + new URLSearchParams({ article }));
    const rows = await res.json();

    if (!rows.length) {
      container.innerHTML = '<p style="color:var(--muted)">Ничего не найдено по артикулу «' + esc(article) + '»</p>';
      return;
    }

    const prices = rows.map(r => r.price).filter(p => p !== null && p !== undefined);
    const minPrice = prices.length ? Math.min(...prices) : null;

    container.innerHTML = `
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Поставщик</th>
              <th>Наименование</th>
              <th>Артикул</th>
              <th>Цена</th>
              <th>РРЦ</th>
              <th>Количество</th>
            </tr>
          </thead>
          <tbody>
            ${rows.map(r => {
              const isMin = minPrice !== null && r.price === minPrice;
              return `<tr class="${isMin ? 'min-price' : ''}">
                <td>${esc(r.supplier)}</td>
                <td>${esc(r.name) || '—'}</td>
                <td>${esc(r.article) || '—'}</td>
                <td class="price-cell">${fmtConverted(r.price, r.currency)}${isMin ? ' ✓' : ''}</td>
                <td class="price-cell">${fmtConverted(r.retail_price, r.currency)}</td>
                <td>${fmtQty(r.quantity)}</td>
              </tr>`;
            }).join('')}
          </tbody>
        </table>
      </div>
      <p style="margin-top:10px;font-size:12px;color:var(--muted)">
        Найдено у ${rows.length} поставщик(ов). Зелёным выделена минимальная цена.
      </p>
    `;
  } catch (e) {
    container.innerHTML = '<p style="color:var(--danger)">Ошибка: ' + esc(e.message) + '</p>';
  }
}

/* ── XSS-safe escaping ── */
function esc(str) {
  if (str === null || str === undefined) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/* ═══════════════════════════════════════
   AGENT STATUS
═══════════════════════════════════════ */


/* ═══════════════════════════════════════
   USERS MANAGEMENT
═══════════════════════════════════════ */

async function loadUsers() {
  const wrap = document.getElementById('users-wrap');
  if (!wrap) return;

  // Скрываем раздел для не-админов
  if (!window._isAdmin) {
    wrap.style.display = 'none';
    return;
  }

  try {
    const res = await fetch('/api/users');
    if (res.status === 403) { wrap.style.display = 'none'; return; }
    const users = await res.json();

    const pending  = users.filter(u => u.status === 'pending');
    const active   = users.filter(u => u.status !== 'pending');

    let html = '';

    // ── Заявки на регистрацию ──
    html += `<h3 style="font-size:14px;font-weight:600;margin-bottom:12px">
      Заявки на регистрацию
      ${pending.length ? `<span style="display:inline-block;background:var(--danger);color:#fff;border-radius:10px;font-size:11px;padding:1px 7px;margin-left:6px">${pending.length}</span>` : ''}
    </h3>`;

    if (!pending.length) {
      html += `<p style="color:var(--muted);font-size:13px;margin-bottom:20px">Новых заявок нет.</p>`;
    } else {
      html += `<div class="table-wrap" style="margin-bottom:20px">
        <table>
          <thead><tr><th>Логин</th><th>Имя</th><th>Действия</th></tr></thead>
          <tbody>
            ${pending.map(u => `
              <tr id="user-row-${esc(u.username)}">
                <td><strong>${esc(u.username)}</strong></td>
                <td>${esc(u.display_name)}</td>
                <td style="display:flex;gap:8px;padding:6px 14px">
                  <button class="btn btn-success" style="padding:4px 14px;font-size:12px"
                    onclick="approveUser('${esc(u.username)}')">✓ Одобрить</button>
                  <button class="btn btn-danger" style="padding:4px 14px;font-size:12px"
                    onclick="rejectUser('${esc(u.username)}')">✗ Отклонить</button>
                </td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      </div>`;
    }

    // ── Активные пользователи — только для superadmin ──
    if (window._isSuperadmin) {
      html += `<h3 style="font-size:14px;font-weight:600;margin-bottom:12px">Пользователи</h3>`;

      if (!active.length) {
        html += `<p style="color:var(--muted);font-size:13px">Нет активных пользователей.</p>`;
      } else {
        const roleLabel = r => ({ superadmin: '👑 Супер-админ', admin: '🔑 Администратор', user: 'Пользователь' }[r] || r);
        const roleColor = r => ({ superadmin: 'var(--danger)', admin: 'var(--primary)', user: 'var(--muted)' }[r] || 'var(--muted)');

        html += `<div class="table-wrap">
          <table>
            <thead><tr><th>Email</th><th>Имя</th><th>Роль</th><th>Статус</th></tr></thead>
            <tbody>
              ${active.map(u => `
                <tr>
                  <td style="font-size:12px">${esc(u.username)}</td>
                  <td>${esc(u.display_name)}</td>
                  <td>
                    ${u.username !== window._myUsername
                      ? `<select
                          data-uname="${esc(u.username)}"
                          onchange="changeRole(this)"
                          style="padding:3px 8px;border:1px solid var(--border);border-radius:6px;background:var(--surface);color:var(--text);font-size:12px;cursor:pointer">
                          <option value="superadmin" ${u.role==='superadmin'?'selected':''}>👑 Супер-админ</option>
                          <option value="admin"      ${u.role==='admin'     ?'selected':''}>🔑 Администратор</option>
                          <option value="user"       ${u.role==='user'      ?'selected':''}>Пользователь</option>
                        </select>`
                      : `<span style="color:${roleColor(u.role)};font-size:12px;font-weight:600">${roleLabel(u.role)} (вы)</span>`
                    }
                  </td>
                  <td><span style="color:var(--success);font-size:12px;font-weight:600">● Активен</span></td>
                </tr>
              `).join('')}
            </tbody>
          </table>
        </div>`;
      }
    }

    wrap.innerHTML = html;

  } catch (e) {
    wrap.innerHTML = `<span style="color:var(--danger)">Ошибка: ${esc(e.message)}</span>`;
  }
}

async function changeRole(select) {
  const username = select.dataset.uname;
  const newRole  = select.value;
  const labels   = { superadmin: 'Супер-админ', admin: 'Администратор', user: 'Пользователь' };

  try {
    const res = await fetch(`/api/users/${encodeURIComponent(username)}/role`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ role: newRole }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || 'Ошибка');
    }
    toast(`Роль «${username}» изменена на «${labels[newRole]}»`);
  } catch (e) {
    toast(e.message, true);
    loadUsers(); // откатываем UI
  }
}

async function approveUser(username) {
  try {
    const res = await fetch(`/api/users/${encodeURIComponent(username)}/approve`, { method: 'POST' });
    if (!res.ok) throw new Error('Ошибка');
    toast(`Пользователь «${username}» одобрен`);
    loadUsers();
    updatePendingBadge();
  } catch (e) {
    toast(e.message, true);
  }
}

async function rejectUser(username) {
  if (!confirm(`Отклонить и удалить заявку «${username}»?`)) return;
  try {
    const res = await fetch(`/api/users/${encodeURIComponent(username)}/reject`, { method: 'POST' });
    if (!res.ok) throw new Error('Ошибка');
    toast(`Заявка «${username}» отклонена`);
    loadUsers();
    updatePendingBadge();
  } catch (e) {
    toast(e.message, true);
  }
}

async function updatePendingBadge() {
  if (!window._isAdmin) return;
  try {
    const res = await fetch('/api/users/pending');
    if (!res.ok) return;
    const pending = await res.json();
    const badge = document.getElementById('pending-badge');
    if (!badge) return;
    if (pending.length) {
      badge.textContent = pending.length;
      badge.style.display = 'inline-block';
    } else {
      badge.style.display = 'none';
    }
  } catch (_) {}
}

/* ═══════════════════════════════════════
   SETTINGS TAB
═══════════════════════════════════════ */

async function loadSettings() {
  const wrap = document.getElementById('settings-table-wrap');
  wrap.innerHTML = '<span style="color:var(--muted)">Загрузка...</span>';
  loadUsers();

  try {
    const res = await fetch('/api/settings');
    const rows = await res.json();

    if (!rows.length) {
      wrap.innerHTML = '<span style="color:var(--muted)">Нет поставщиков. Загрузите прайсы во вкладке «Загрузка».</span>';
      return;
    }

    wrap.innerHTML = `
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Поставщик</th>
              <th>Колонка цены</th>
              <th>Колонка РРЦ</th>
              <th>Колонка артикула</th>
              <th>Колонка наименования</th>
              <th>Наценка %</th>
            </tr>
          </thead>
          <tbody>
            ${rows.map(r => `
              <tr>
                <td>
                  <div style="display:flex;align-items:center;gap:6px">
                    <input
                      type="text"
                      value="${esc(r.supplier)}"
                      data-original="${esc(r.supplier)}"
                      style="flex:1;min-width:160px;padding:2px 8px;border:1px solid var(--border);border-radius:4px;background:var(--surface);color:var(--text);font-size:13px"
                      onblur="renameSupplier(this)"
                      onkeydown="if(event.key==='Enter')this.blur();if(event.key==='Escape'){this.value=this.dataset.original;this.blur()}"
                      title="Нажмите Enter или кликните в другое место для сохранения. Escape — отмена"
                    />
                    <span style="color:var(--muted);font-size:11px;cursor:default" title="Редактируемое название поставщика">✏</span>
                  </div>
                </td>
                <td>${esc(r.col_price) || '<span style="color:var(--muted)">—</span>'}</td>
                <td>${esc(r.col_retail_price) || '<span style="color:var(--muted)">—</span>'}</td>
                <td>${esc(r.col_article) || '<span style="color:var(--muted)">—</span>'}</td>
                <td>${esc(r.col_name) || '<span style="color:var(--muted)">—</span>'}</td>
                <td>
                  <input
                    type="number"
                    step="0.01"
                    min="0"
                    placeholder="—"
                    value="${r.markup_percent !== null && r.markup_percent !== undefined ? r.markup_percent : ''}"
                    style="width:80px;padding:2px 6px;border:1px solid var(--border);border-radius:4px;background:var(--surface);color:var(--text)"
                    data-supplier="${esc(r.supplier)}"
                    onblur="saveMarkup(this)"
                    onkeydown="if(event.key==='Enter')this.blur()"
                  />
                </td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      </div>
    `;
  } catch (e) {
    wrap.innerHTML = '<span style="color:var(--danger)">Ошибка загрузки настроек: ' + esc(e.message) + '</span>';
  }
}

async function renameSupplier(input) {
  const oldName = input.dataset.original;
  const newName = input.value.trim();

  if (!newName || newName === oldName) {
    input.value = oldName; // откатываем если пусто
    return;
  }

  try {
    const res = await fetch(`/api/suppliers/${encodeURIComponent(oldName)}/rename`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ new_name: newName }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || 'Ошибка переименования');
    }
    // Обновляем data-original и data-supplier у кнопок наценки в этой строке
    input.dataset.original = newName;
    const row = input.closest('tr');
    if (row) {
      const markupInput = row.querySelector('input[data-supplier]');
      if (markupInput) markupInput.dataset.supplier = newName;
    }
    toast(`Поставщик переименован: «${oldName}» → «${newName}»`);
  } catch (e) {
    input.value = oldName; // откатываем при ошибке
    toast(e.message, true);
  }
}

async function saveMarkup(input) {
  const supplier = input.dataset.supplier;
  const val = input.value.trim();
  const markup_percent = val === '' ? null : parseFloat(val);

  try {
    const res = await fetch(`/api/settings/${encodeURIComponent(supplier)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ markup_percent }),
    });
    if (!res.ok) throw new Error('Ошибка сохранения');
    toast(`Наценка для «${supplier}» сохранена`);
  } catch (e) {
    toast(e.message, true);
  }
}

/* ── Current user ── */
(async function loadCurrentUser() {
  try {
    const res = await fetch('/api/me');
    if (res.status === 401) { location.href = '/login'; return; }
    const data = await res.json();
    const el = document.getElementById('user-display');
    if (el) {
      const icons = { superadmin: ' 👑', admin: ' 🔑', user: '' };
      const titles = { superadmin: 'Супер-админ', admin: 'Администратор', user: 'Пользователь' };
      el.textContent = '👤 ' + (data.display_name || data.username) + (icons[data.role] || '');
      el.title = titles[data.role] || '';
    }
    window._isAdmin      = data.is_admin;
    window._isSuperadmin = data.is_superadmin;
    window._myUsername   = data.username;
    if (data.is_admin) {
      const gear = document.getElementById('settings-gear-btn');
      if (gear) gear.style.display = '';
      const cgear = document.getElementById('currency-nav-gear');
      if (cgear) cgear.style.display = '';
    }
  } catch (_) {}
})();

/* ── Email Notifications ── */
let _notifOpen = false;

async function loadNotifications() {
  try {
    const res = await fetch('/api/notifications');
    if (!res.ok) return;
    const data = await res.json();

    const wrap  = document.getElementById('notif-wrap');
    const badge = document.getElementById('notif-badge');
    const list  = document.getElementById('notif-list');
    const empty = document.getElementById('notif-empty');

    if (!wrap) return;

    // Бейдж
    if (data.unread > 0) {
      badge.textContent = data.unread > 99 ? '99+' : data.unread;
      badge.style.display = '';
    } else {
      badge.style.display = 'none';
    }

    // Список писем
    list.innerHTML = '';
    if (data.items.length === 0) {
      empty.style.display = '';
    } else {
      empty.style.display = 'none';
      data.items.forEach(n => {
        const d = document.createElement('div');
        d.style.cssText = 'padding:10px 14px;border-bottom:1px solid var(--border);cursor:pointer;transition:background .15s';
        d.onmouseover = () => d.style.background = 'var(--surface2)';
        d.onmouseout  = () => d.style.background = '';

        const time = new Date(n.received_at).toLocaleString('ru-RU', {day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'});
        d.innerHTML = `
          <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px">
            <div style="min-width:0">
              <div style="font-size:12px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${escHtml(n.from_addr)}</div>
              <div style="font-size:13px;font-weight:600;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${escHtml(n.subject)}</div>
            </div>
            <div style="font-size:11px;color:var(--muted);white-space:nowrap;flex-shrink:0">${time}</div>
          </div>`;
        d.onclick = () => markRead(n.id, d);
        list.appendChild(d);
      });
    }
  } catch (_) {}
}

function escHtml(s) {
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}

function toggleNotifDropdown() {
  _notifOpen = !_notifOpen;
  const dd = document.getElementById('notif-dropdown');
  if (dd) dd.style.display = _notifOpen ? '' : 'none';
  if (_notifOpen) loadNotifications();
}

// Закрывать дропдаун при клике вне
document.addEventListener('click', e => {
  if (!document.getElementById('notif-wrap')?.contains(e.target)) {
    _notifOpen = false;
    const dd = document.getElementById('notif-dropdown');
    if (dd) dd.style.display = 'none';
  }
});

async function markRead(id, el) {
  await fetch(`/api/notifications/${id}/read`, { method: 'POST' });
  if (el) el.style.opacity = '0.4';
  loadNotifications();
}

async function markAllRead() {
  await fetch('/api/notifications/read-all', { method: 'POST' });
  toggleNotifDropdown();
  loadNotifications();
}

// Поллинг каждые 30 секунд
setInterval(loadNotifications, 30000);

/* ── Currency ── */
async function loadCurrencyRate() {
  try {
    const res = await fetch('/api/currency');
    const data = await res.json();
    state.usdKzt    = data.usd_kzt  || null;
    state.usdChange = data.change ?? null;
    state._currencyUpdatedAt = data.updated_at || null;
    updateCurrencyDisplay();
    if (!state.usdKzt) refreshCurrencyRate();
  } catch (_) {}
}

function updateCurrencyDisplay() {
  // Nav bar rate
  const navDisplay = document.getElementById('currency-nav-display');
  if (navDisplay) {
    navDisplay.textContent = state.usdKzt ? `1$ = ${state.usdKzt} ₸` : '— ₸';
  }
  const changeEl = document.getElementById('currency-nav-change');
  if (changeEl) {
    const ch = state.usdChange;
    if (ch !== null && ch !== undefined && ch !== 0) {
      const up = ch > 0;
      changeEl.textContent = (up ? '▲' : '▼') + Math.abs(ch).toFixed(2);
      changeEl.style.color = up ? 'var(--danger)' : 'var(--success)';
      changeEl.style.display = '';
    } else {
      changeEl.style.display = 'none';
    }
  }
  // Sidebar + KPI card: rate value
  const rateStr = state.usdKzt ? `${state.usdKzt} ₸` : '— ₸';
  const kpiRate = document.getElementById('kpi-rate');
  if (kpiRate) kpiRate.textContent = rateStr;
  const sidebarRate = document.getElementById('currency-sidebar');
  if (sidebarRate) sidebarRate.textContent = rateStr;

  // Sidebar + KPI card: change
  const ch = state.usdChange;
  const chSidebar = document.getElementById('currency-change-sidebar');
  const chKpi     = document.getElementById('kpi-rate-change');
  if (ch !== null && ch !== undefined && ch !== 0) {
    const up = ch > 0;
    const sign = up ? '+' : '';
    const cls  = up ? 'up' : 'down';
    const icon = up ? '▲' : '▼';
    if (chSidebar) { chSidebar.textContent = `${sign}${ch.toFixed(2)}`; chSidebar.className = `currency-change ${cls}`; }
    if (chKpi)     { chKpi.textContent = `${icon} ${sign}${ch.toFixed(2)} ₸`; chKpi.className = cls; }
  } else {
    if (chSidebar) { chSidebar.textContent = ''; chSidebar.className = 'currency-change'; }
    if (chKpi)     { chKpi.textContent = ''; chKpi.className = ''; }
  }
  // KPI card: updated time
  const kpiTime = document.getElementById('kpi-updated-time');
  const kpiSub  = document.getElementById('kpi-updated-sub');
  if (kpiTime) {
    if (state._currencyUpdatedAt) {
      const d = new Date(state._currencyUpdatedAt);
      const hh = d.getHours().toString().padStart(2,'0');
      const mm = d.getMinutes().toString().padStart(2,'0');
      kpiTime.textContent = `${hh}:${mm}`;
      const today = new Date();
      const isToday = d.toDateString() === today.toDateString();
      if (kpiSub) kpiSub.textContent = isToday ? 'сегодня · всё актуально' : d.toLocaleDateString('ru-RU', {day:'2-digit',month:'2-digit'});
    } else {
      kpiTime.textContent = '—';
      if (kpiSub) kpiSub.textContent = 'данные не загружены';
    }
  }
}

async function loadSettingsCurrency() {
  await loadCurrencyRate();
}

async function refreshCurrencyRate() {
  const btn = document.getElementById('currency-nav-gear');
  if (btn) { btn.disabled = true; btn.textContent = '⏳'; }
  try {
    const res = await fetch('/api/currency/refresh', { method: 'POST' });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || 'Ошибка');
    }
    const data = await res.json();
    state.usdKzt    = data.usd_kzt;
    state.usdChange = data.change ?? null;
    updateCurrencyDisplay();
    toast(`✅ Курс НБК: 1$ = ${data.usd_kzt} ₸`);
  } catch (e) {
    toast('Не удалось получить курс: ' + e.message, true);
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '🔄'; }
  }
}

/* ── Init ── */
loadTable();
loadCurrencyRate();
loadAgents();
loadNotifications();
updatePendingBadge();

// Проверяем новые заявки каждые 30 секунд
setInterval(updatePendingBadge, 30_000);


/* ═══════════════════════════════════════
   AGENTS TAB
═══════════════════════════════════════ */

let _agents = [];
let _agentEditId = null;
let _agentPreviewSheets = [];

// Show/hide add button based on admin role
document.addEventListener('DOMContentLoaded', () => {
  fetch('/api/me').then(r => r.json()).then(me => {
    if (me.is_admin) {
      const btn = document.getElementById('agent-add-btn');
      if (btn) btn.style.display = '';
    }
  }).catch(() => {});
});

async function loadAgents() {
  const wrap = document.getElementById('agents-list');
  if (!wrap) return;
  wrap.innerHTML = '<span style="color:var(--muted)">Загрузка...</span>';
  try {
    const r = await fetch('/api/agents');
    _agents = await r.json();
    renderAgents();
  } catch (e) {
    wrap.innerHTML = '<span style="color:var(--danger)">Ошибка загрузки агентов</span>';
  }
}

function renderAgents() {
  const wrap = document.getElementById('agents-list');
  if (!_agents.length) {
    wrap.innerHTML = '<p style="color:var(--muted);text-align:center;padding:24px">Нет настроенных агентов. Нажмите «+ Добавить агента».</p>';
    return;
  }
  wrap.innerHTML = _agents.map(a => agentCard(a)).join('');
}

function agentStatusBadge(status, failCount) {
  const map = {
    never:   ['#6b7280','⏸','Не запускался'],
    running: ['#2563eb','⟳','Выполняется'],
    ok:      ['#059669','✓','OK'],
    error:   ['#dc2626','✗','Ошибка'],
  };
  const [color, icon, label] = map[status] || ['#6b7280','?',status];
  const warn = failCount >= 3 ? ' ⚠️' : '';
  return `<span style="display:inline-flex;align-items:center;gap:4px;background:${color}22;color:${color};border:1px solid ${color}44;border-radius:12px;padding:2px 10px;font-size:12px;font-weight:600">${icon} ${label}${warn}</span>`;
}

function agentSourceLabel(src) {
  const m = {url_excel:'Excel',url_csv:'CSV',url_zip:'ZIP',url_yml:'YML',url_json:'JSON',custom_script:'Скрипт'};
  return m[src] || src;
}

function agentCard(a) {
  const lastRun = a.last_run_at
    ? new Date(a.last_run_at).toLocaleString('ru', {day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'})
    : 'Никогда';
  const msgHtml = a.last_message
    ? `<div style="font-size:11px;color:var(--muted);margin-top:4px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:400px" title="${a.last_message.replace(/"/g,'&quot;')}">${a.last_message}</div>`
    : '';
  const toggleIcon = a.active ? '⏸' : '▶';
  const toggleTitle = a.active ? 'Отключить' : 'Включить';
  const activeStyle = a.active ? '' : 'opacity:0.55';

  return `<div class="agent-row" style="${activeStyle}">
    <div class="agent-row-info">
      <div style="font-weight:600;font-size:14px">${escHtml(a.supplier_name)}</div>
      <div style="display:flex;align-items:center;gap:8px;margin-top:4px;flex-wrap:wrap">
        ${agentStatusBadge(a.last_status, a.fail_count)}
        <span style="font-size:12px;color:var(--muted)">${agentSourceLabel(a.source_type)}</span>
        <span style="font-size:12px;color:var(--muted)">каждые ${a.interval_min} мин</span>
        <span style="font-size:12px;color:var(--muted)">последний: ${lastRun}</span>
      </div>
      ${msgHtml}
    </div>
    <div class="agent-row-actions" id="agent-actions-${a.id}">
      <button class="btn btn-sm btn-outline" title="Запустить сейчас" onclick="runAgentNow(${a.id})">▶ Сейчас</button>
      <button class="btn btn-sm btn-outline" title="${toggleTitle}" onclick="toggleAgent(${a.id})">${toggleIcon}</button>
      <button class="btn btn-sm btn-outline" title="Редактировать" onclick="openAgentModal(${a.id})">✏️</button>
      <button class="btn btn-sm btn-danger-outline" title="Удалить" onclick="deleteAgent(${a.id})">🗑</button>
    </div>
  </div>`;
}

function escHtml(s) {
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

async function runAgentNow(id) {
  const btns = document.getElementById('agent-actions-' + id);
  if (btns) btns.style.opacity = '0.5';
  try {
    await fetch('/api/agents/' + id + '/run', {method:'POST'});
    toast('Агент запущен');
    setTimeout(loadAgents, 2000);
  } catch(e) {
    toast('Ошибка запуска');
  } finally {
    if (btns) btns.style.opacity = '';
  }
}

async function toggleAgent(id) {
  try {
    const r = await fetch('/api/agents/' + id + '/toggle', {method:'POST'});
    const d = await r.json();
    toast(d.active ? 'Агент включён' : 'Агент отключён');
    loadAgents();
  } catch(e) {
    toast('Ошибка');
  }
}

async function deleteAgent(id) {
  const a = _agents.find(x => x.id === id);
  if (!a || !confirm(`Удалить агента «${a.supplier_name}»?`)) return;
  try {
    await fetch('/api/agents/' + id, {method:'DELETE'});
    toast('Агент удалён');
    loadAgents();
  } catch(e) {
    toast('Ошибка удаления');
  }
}

/* ── Agent modal ── */

function openAgentModal(id) {
  _agentEditId = id;
  _agentPreviewSheets = [];
  document.getElementById('agent-modal').classList.remove('hidden');
  document.getElementById('am-error').textContent = '';
  document.getElementById('am-preview-result').style.display = 'none';
  document.getElementById('am-mapping-form').innerHTML = '';
  document.getElementById('am-sheet-tabs').innerHTML = '';

  if (id) {
    const a = _agents.find(x => x.id === id);
    document.getElementById('agent-modal-title').textContent = 'Редактировать агента';
    document.getElementById('am-supplier').value = a.supplier_name;
    document.getElementById('am-source').value = a.source_type;
    document.getElementById('am-url').value = a.url || '';
    document.getElementById('am-script').value = a.script_name || '';
    document.getElementById('am-interval').value = a.interval_min || 30;
    document.getElementById('am-auth-type').value = a.auth_type || 'none';
    document.getElementById('am-login').value = a.auth_login || '';
    document.getElementById('am-token').value = a.auth_token || '';
    document.getElementById('am-currency').value = a.default_currency || '';
  } else {
    document.getElementById('agent-modal-title').textContent = 'Новый агент';
    document.getElementById('am-supplier').value = '';
    document.getElementById('am-source').value = 'url_excel';
    document.getElementById('am-url').value = '';
    document.getElementById('am-script').value = '';
    document.getElementById('am-interval').value = 30;
    document.getElementById('am-auth-type').value = 'none';
    document.getElementById('am-login').value = '';
    document.getElementById('am-token').value = '';
    document.getElementById('am-currency').value = '';
  }
  onAgentSourceChange();
  onAgentAuthChange();
}

function closeAgentModal() {
  document.getElementById('agent-modal').classList.add('hidden');
}

function onAgentSourceChange() {
  const src = document.getElementById('am-source').value;
  document.getElementById('am-url-block').style.display = src === 'custom_script' ? 'none' : '';
  document.getElementById('am-script-block').style.display = src === 'custom_script' ? '' : 'none';
  document.getElementById('am-preview-result').style.display = 'none';
}

function onAgentAuthChange() {
  const t = document.getElementById('am-auth-type').value;
  const basicBlock = document.getElementById('am-auth-basic');
  const bearerBlock = document.getElementById('am-auth-bearer');
  basicBlock.style.display = t === 'basic' ? 'grid' : 'none';
  bearerBlock.style.display = t === 'bearer' ? '' : 'none';
}

async function agentPreview() {
  const url = document.getElementById('am-url').value.trim();
  const src = document.getElementById('am-source').value;
  if (!url) { document.getElementById('am-error').textContent = 'Введите URL'; return; }

  const btn = document.getElementById('am-preview-btn');
  btn.textContent = '⟳ Проверяю...'; btn.disabled = true;
  document.getElementById('am-error').textContent = '';

  try {
    const r = await fetch('/api/agents/preview', {
      method: 'POST',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify({
        url, source_type: src,
        auth_type:  document.getElementById('am-auth-type').value,
        auth_login: document.getElementById('am-login').value,
        auth_pass:  document.getElementById('am-pass') ? document.getElementById('am-pass').value : '',
        auth_token: document.getElementById('am-token').value,
      })
    });
    const d = await r.json();
    if (!r.ok) { document.getElementById('am-error').textContent = d.detail || 'Ошибка'; return; }

    _agentPreviewSheets = d.sheets || [];
    if (d.yml_offers !== undefined) {
      document.getElementById('am-preview-result').style.display = '';
      document.getElementById('am-mapping-form').innerHTML =
        `<p style="color:var(--success);font-size:13px">✓ YML-фид: ${d.yml_offers} офферов. Колонки настраиваются автоматически.</p>`;
      document.getElementById('am-sheet-tabs').innerHTML = '';
      return;
    }
    renderAgentMappingForm();
    document.getElementById('am-preview-result').style.display = '';
    toast('✓ Файл доступен — ' + d.filename);
  } catch(e) {
    document.getElementById('am-error').textContent = 'Ошибка соединения: ' + e.message;
  } finally {
    btn.textContent = '🔍 Проверить'; btn.disabled = false;
  }
}

let _amActiveSheet = 0;

function renderAgentMappingForm() {
  const tabsEl = document.getElementById('am-sheet-tabs');
  const formEl = document.getElementById('am-mapping-form');
  const sheets = _agentPreviewSheets;
  if (!sheets.length) { formEl.innerHTML = '<p style="color:var(--muted)">Нет листов</p>'; return; }

  _amActiveSheet = 0;
  tabsEl.innerHTML = sheets.map((s, i) =>
    `<button class="sheet-tab${i===0?' active':''}" onclick="switchAmSheet(${i})" type="button">${s.sheet || 'Лист'}</button>`
  ).join('');

  formEl.innerHTML = sheets.map((s, i) => `
    <div id="am-sheet-${i}" style="${i===0?'':'display:none'}">
      <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:10px;margin-bottom:12px">
        ${['name','article','price','retail_price','quantity'].map(field => {
          const labels = {name:'Наименование',article:'Артикул',price:'Цена',retail_price:'РРЦ',quantity:'Количество'};
          const detected = s.detected ? (s.detected[field] || '') : '';
          const opts = ['', ...s.columns].map(c =>
            `<option value="${escHtml(c)}"${c===detected?' selected':''}>${escHtml(c) || '— не выбрано —'}</option>`
          ).join('');
          return `<div>
            <label style="font-size:11px;color:var(--muted);display:block;margin-bottom:3px">${labels[field]}</label>
            <select class="form-select" style="font-size:12px;padding:4px 6px" id="am-col-${i}-${field}">${opts}</select>
          </div>`;
        }).join('')}
      </div>
      ${s.sample && s.sample.length ? `
        <div style="overflow-x:auto;max-height:140px;overflow-y:auto;border:1px solid var(--border);border-radius:6px">
          <table style="width:100%;font-size:11px;border-collapse:collapse">
            <thead><tr style="background:var(--surface-2)">${s.columns.map(c=>`<th style="padding:3px 6px;text-align:left;white-space:nowrap;border-bottom:1px solid var(--border)">${escHtml(c)}</th>`).join('')}</tr></thead>
            <tbody>${s.sample.map(row=>`<tr>${s.columns.map(c=>`<td style="padding:2px 6px;border-bottom:1px solid var(--border);white-space:nowrap">${escHtml(row[c]??'')}</td>`).join('')}</tr>`).join('')}</tbody>
          </table>
        </div>` : ''}
    </div>`).join('');
}

function switchAmSheet(idx) {
  _agentPreviewSheets.forEach((_, i) => {
    const el = document.getElementById('am-sheet-' + i);
    const btn = document.querySelectorAll('#am-sheet-tabs .sheet-tab')[i];
    if (el) el.style.display = i === idx ? '' : 'none';
    if (btn) btn.classList.toggle('active', i === idx);
  });
  _amActiveSheet = idx;
}

async function saveAgent() {
  const btn = document.getElementById('am-save-btn');
  const errEl = document.getElementById('am-error');
  errEl.textContent = '';

  const supplierName = document.getElementById('am-supplier').value.trim();
  if (!supplierName) { errEl.textContent = 'Введите название поставщика'; return; }

  const src = document.getElementById('am-source').value;
  const url = document.getElementById('am-url').value.trim();
  if (src !== 'custom_script' && !url) { errEl.textContent = 'Введите URL'; return; }

  // Gather column mapping (first sheet)
  function getCol(field) {
    const el = document.getElementById('am-col-0-' + field);
    return el ? el.value : '';
  }

  const body = {
    supplier_name:    supplierName,
    source_type:      src,
    url:              url,
    script_name:      document.getElementById('am-script').value.trim(),
    interval_min:     parseInt(document.getElementById('am-interval').value) || 30,
    auth_type:        document.getElementById('am-auth-type').value,
    auth_login:       document.getElementById('am-login').value.trim(),
    auth_pass:        document.getElementById('am-pass') ? document.getElementById('am-pass').value : '',
    auth_token:       document.getElementById('am-token').value.trim(),
    col_name:         getCol('name'),
    col_article:      getCol('article'),
    col_price:        getCol('price'),
    col_retail_price: getCol('retail_price'),
    col_quantity:     getCol('quantity'),
    default_currency: (document.getElementById('am-currency') || {}).value || '',
    active:           true,
  };

  btn.disabled = true; btn.textContent = 'Сохранение...';
  try {
    const method = _agentEditId ? 'PUT' : 'POST';
    const apiUrl = _agentEditId ? '/api/agents/' + _agentEditId : '/api/agents';
    const r = await fetch(apiUrl, {
      method, headers: {'Content-Type':'application/json'}, body: JSON.stringify(body)
    });
    if (!r.ok) {
      const d = await r.json();
      errEl.textContent = d.detail || 'Ошибка сохранения';
      return;
    }
    closeAgentModal();
    toast(_agentEditId ? 'Агент обновлён' : 'Агент создан и запускается...');
    loadAgents();
  } catch(e) {
    errEl.textContent = 'Ошибка: ' + e.message;
  } finally {
    btn.disabled = false; btn.textContent = 'Сохранить';
  }
}

// Auto-refresh agents status every 15s when on agents tab
setInterval(() => {
  const panel = document.getElementById('tab-agents');
  if (panel && panel.classList.contains('active')) {
    loadAgents();
  }
}, 15_000);
