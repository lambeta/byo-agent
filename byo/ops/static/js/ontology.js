// The Ontology view — each Q&A's reasoning pipeline, drawn from the record.
// Mechanism: /api/ontology projects the trajectory's ontology_step events into
// runs; this file only renders them. Each run is one question with its steps on
// a line in the order they ran; clicking a step expands its name, duration,
// thought and the Cypher it ran. The view is a projection: nothing here is a second
// source of truth and a run that never finished says so.
//
// Two more read-only tabs browse the local store: Types lists each object type
// with its properties and link types, Instances searches and pages objects and
// opens one object's properties and links. Nothing here writes.

function ontoStateChip(run) {
  if (run.state === 'complete') return '<span class="chip ok">complete</span>';
  if (run.state === 'failed') return '<span class="chip bad">failed</span>';
  return '<span class="chip">unfinished</span>';
}

function ontoStepDetail(step) {
  const lines = [];
  lines.push('step: ' + esc(step.label || step.node));
  lines.push('node: ' + esc(step.node));
  lines.push('duration: ' + (step.duration_ms == null ? 'not timed' : esc(step.duration_ms) + ' ms'));
  if (step.thought) lines.push('thought: ' + esc(step.thought));
  if (step.cypher) lines.push('cypher: ' + esc(step.cypher));
  return lines.join('\n');
}

function ontoStepLine(run, runIndex) {
  const steps = run.steps || [];
  if (!steps.length) return '<p class="empty">No pipeline steps were recorded for this run.</p>';
  const items = steps.map(function (step, index) {
    const meta = step.duration_ms == null ? '' : formatMs(step.duration_ms);
    return (index ? '<span class="onto-link" aria-hidden="true"></span>' : '') +
      '<button type="button" class="onto-step' + (step.cypher ? ' has-cypher' : '') + '"' +
      ' aria-expanded="false" onclick="ontoToggleStep(this)"' +
      ' data-detail="' + esc(ontoStepDetail(step)) + '">' +
      '<span class="onto-step-label">' + esc(step.label || step.node) + '</span>' +
      (meta ? '<span class="onto-step-meta">' + esc(meta) + '</span>' : '') +
      '</button>';
  }).join('');
  return '<div class="onto-line" role="list" aria-label="Reasoning pipeline for run ' +
    (runIndex + 1) + '">' + items + '</div>' +
    '<pre class="onto-detail mono" hidden></pre>';
}

function ontoToggleStep(button) {
  const host = button.closest('.onto-card');
  const detail = host && host.querySelector('.onto-detail');
  if (!detail) return;
  const wasOpen = button.getAttribute('aria-expanded') === 'true';
  host.querySelectorAll('.onto-step').forEach(function (item) {
    item.setAttribute('aria-expanded', 'false');
  });
  if (wasOpen) {
    detail.hidden = true;
    detail.textContent = '';
    return;
  }
  button.setAttribute('aria-expanded', 'true');
  detail.textContent = button.getAttribute('data-detail') || '';
  detail.hidden = false;
}

function ontoRunCard(run, index) {
  const when = stamp(run.started_at);
  const duration = run.duration_ms == null ? '' : ' · ' + formatMs(run.duration_ms);
  return '<section class="card onto-card">' +
    '<div class="onto-run-head"><div><div class="onto-question">' +
    esc(run.question || '(question not recorded)') + '</div>' +
    '<div class="meta">' + esc(when) + duration + ' · turn ' + esc(run.turn_id || '?') +
    '</div></div>' + ontoStateChip(run) + '</div>' +
    ontoStepLine(run, index) +
    (run.output ? '<details class="onto-output"><summary class="meta">tool output</summary>' +
      '<pre class="mono">' + esc(run.output) + '</pre></details>' : '') +
    '</section>';
}

// -- tabs ------------------------------------------------------------------

let ontoTab = 'runs';
let ontoRunsData = null;
let ontoTypesCache = null;
let ontoInstanceState = { type: '', q: '', page: 1, page_size: 50 };
let ontoInstanceData = null;
let ontoTypeDetail = null;
let ontoTypeObjects = null;

function ontoTabsHtml() {
  const tabs = [['runs', 'Runs'], ['types', 'Types'], ['instances', 'Instances']];
  return '<div class="onto-tabs" role="tablist" aria-label="Ontology views">' +
    tabs.map(function (item) {
      const active = item[0] === ontoTab;
      return '<button type="button" role="tab" class="onto-tab' + (active ? ' is-active' : '') +
        '" aria-selected="' + (active ? 'true' : 'false') + '" data-tab="' + item[0] +
        '" onclick="ontoShowTab(\'' + item[0] + '\')">' + item[1] + '</button>';
    }).join('') + '</div>';
}

function ontoRunsHtml() {
  const data = ontoRunsData;
  const runs = (data && data.runs) || [];
  const window = (data && data.window) || '7d';
  const head = '<div class="section-head"><h2>Questions</h2><span class="meta">' +
    esc(window === 'today' ? 'today' : window === 'all' ? 'all recorded' : '7 days') +
    '</span></div>';
  if (!runs.length) {
    return '<section class="card">' + head +
      '<p class="empty">No ontology questions recorded yet — ask the agent something ' +
      'that needs ontology_ask, and each reasoning step will appear here.</p></section>';
  }
  return head + runs.map(ontoRunCard).join('');
}

function ontoPanelHtml() {
  if (ontoTab === 'types') {
    return '<div class="section-head"><h2>Types</h2><span class="meta">object types, ' +
      'properties and link types</span></div>' +
      '<div id="onto-types-body"><p class="empty">Loading types…</p></div>';
  }
  if (ontoTab === 'instances') {
    return '<div class="section-head"><h2>Instances</h2>' +
      '<span class="meta" id="onto-instance-meta"></span></div>' +
      '<div class="onto-filters">' +
      '<label class="onto-field"><span>Type</span>' +
      '<select id="onto-type-filter"><option value="">All types</option></select></label>' +
      '<label class="onto-field"><span>Search</span>' +
      '<input id="onto-search" type="search" placeholder="label or property text"></label>' +
      '<button type="button" class="onto-search-btn" id="onto-search-btn">Search</button>' +
      '</div>' +
      '<div id="onto-instances-body"><p class="empty">Loading objects…</p></div>' +
      '<div id="onto-object-detail" class="onto-detail"></div>';
  }
  return ontoRunsHtml();
}

function ontologyView(data) {
  if (data !== undefined) ontoRunsData = data;
  const html = '<div class="onto-view">' + ontoTabsHtml() +
    '<div id="onto-panel" class="onto-panel">' + ontoPanelHtml() + '</div></div>';
  // main.js swaps the view's innerHTML: load the active tab's data after the swap.
  setTimeout(ontoHydrate, 0);
  return html;
}

function ontoShowTab(name) {
  if (['runs', 'types', 'instances'].indexOf(name) < 0 || name === ontoTab) return;
  ontoTab = name;
  document.querySelectorAll('.onto-tab').forEach(function (button) {
    const active = button.getAttribute('data-tab') === name;
    button.classList.toggle('is-active', active);
    button.setAttribute('aria-selected', active ? 'true' : 'false');
  });
  const panel = document.getElementById('onto-panel');
  if (!panel) return;
  panel.innerHTML = ontoPanelHtml();
  ontoHydrate();
}

function ontoHydrate() {
  if (ontoTab === 'types') {
    if (ontoTypesCache) ontoRenderTypes();
    else ontoLoadTypes();
    return;
  }
  if (ontoTab !== 'instances') return;
  if (ontoTypesCache) {
    ontoFillTypeFilter();
    if (ontoInstanceData) ontoRenderInstances();
    else ontoLoadInstances();
    return;
  }
  API.get('/api/ontology/types').then(function (data) {
    ontoTypesCache = data || { types: [] };
    ontoFillTypeFilter();
    ontoLoadInstances();
  }).catch(function (error) {
    ontoFail('onto-instances-body', error);
  });
}

function ontoFail(id, error) {
  const body = document.getElementById(id);
  if (!body) return;
  const message = error && error.message ? error.message : String(error);
  body.innerHTML = '<p class="empty">Could not load the ontology: ' + esc(message) + '</p>';
}

// -- Types tab -------------------------------------------------------------

function ontoLoadTypes() {
  const body = document.getElementById('onto-types-body');
  if (!body) return;
  body.innerHTML = '<p class="empty">Loading types…</p>';
  API.get('/api/ontology/types').then(function (data) {
    ontoTypesCache = data || { types: [] };
    ontoRenderTypes();
  }).catch(function (error) {
    ontoFail('onto-types-body', error);
  });
}

function ontoPropertiesCell(properties) {
  const list = properties || [];
  if (!list.length) return '<span class="meta">none</span>';
  return list.map(function (property) {
    return '<span class="onto-prop"><span class="mono">' + esc(property.name) +
      '</span> <span class="meta">' + esc(property.value_type) + '</span>' +
      (property.is_key ? ' <span class="onto-key">key</span>' : '') + '</span>';
  }).join(' ');
}

function ontoLinkTypesCell(entries) {
  const list = entries || [];
  if (!list.length) return '<span class="meta">none</span>';
  return list.map(function (entry) {
    return '<span class="onto-lt"><span class="mono">' + esc(entry.api_name) + '</span>' +
      '<span class="onto-dir">' + (entry.direction === 'out' ? '→' : '←') + '</span>' +
      '<span class="mono">' + esc(entry.other) + '</span></span>';
  }).join(' ');
}

function ontoAggregatedLinks(types) {
  const seen = {};
  const rows = [];
  (types || []).forEach(function (type) {
    (type.link_types || []).forEach(function (entry) {
      if (seen[entry.api_name]) return;
      seen[entry.api_name] = true;
      rows.push({
        api_name: entry.api_name,
        from: entry.direction === 'out' ? type.api_name : entry.other,
        to: entry.direction === 'out' ? entry.other : type.api_name,
      });
    });
  });
  return rows.sort(function (a, b) {
    return a.api_name.toLowerCase().localeCompare(b.api_name.toLowerCase());
  });
}

function ontoRenderTypes() {
  const body = document.getElementById('onto-types-body');
  if (!body) return;
  const types = (ontoTypesCache && ontoTypesCache.types) || [];
  if (!types.length) {
    body.innerHTML = '<p class="empty">No types yet - create an object type in the chat first.</p>';
    return;
  }
  const rows = types.map(function (type) {
    return '<tr><td><button type="button" class="onto-btn-link" data-onto-type="' +
      esc(type.api_name) + '">' + esc(type.api_name) + '</button></td>' +
      '<td>' + esc(type.display_name || '') + '</td>' +
      '<td>' + ontoPropertiesCell(type.properties) + '</td>' +
      '<td class="onto-count">' + esc(type.object_count) + '</td>' +
      '<td>' + ontoLinkTypesCell(type.link_types) + '</td></tr>';
  }).join('');
  const aggregated = ontoAggregatedLinks(types);
  const linkRows = aggregated.map(function (row) {
    return '<tr><td class="mono">' + esc(row.api_name) + '</td>' +
      '<td class="mono">' + esc(row.from) + '</td>' +
      '<td class="mono">' + esc(row.to) + '</td></tr>';
  }).join('');
  body.innerHTML = '<div class="onto-scroll"><table class="onto-table">' +
    '<thead><tr><th>Type</th><th>Display name</th><th>Properties</th>' +
    '<th>Objects</th><th>Link types</th></tr></thead><tbody>' + rows + '</tbody></table></div>' +
    '<div class="onto-subhead"><h3>Link types</h3>' +
    '<span class="meta">direction shown from the source type</span></div>' +
    (linkRows ?
      '<div class="onto-scroll"><table class="onto-table">' +
      '<thead><tr><th>Link type</th><th>Source</th><th>Target</th></tr></thead>' +
      '<tbody>' + linkRows + '</tbody></table></div>' :
      '<p class="empty">No link types recorded.</p>') +
    '<div id="onto-type-detail" class="onto-detail"></div>';
  body.querySelectorAll('[data-onto-type]').forEach(function (button) {
    button.addEventListener('click', function () {
      ontoShowType(button.getAttribute('data-onto-type'));
    });
  });
}

function ontoShowType(apiName) {
  ontoTypeDetail = null;
  ontoTypeObjects = null;
  const host = document.getElementById('onto-type-detail');
  if (!host) return;
  host.innerHTML = '<p class="empty">Loading ' + esc(apiName) + '…</p>';
  API.get('/api/ontology/types/' + encodeURIComponent(apiName)).then(function (data) {
    ontoTypeDetail = data;
    ontoTypeObjects = {
      type: (data.type || {}).api_name || apiName,
      page: 1,
      page_size: 50,
      items: ((data.objects || {}).items) || [],
      total: ((data.objects || {}).total) || 0,
    };
    ontoRenderTypeDetail();
  }).catch(function (error) {
    const body = document.getElementById('onto-type-detail');
    if (body) body.innerHTML = '<p class="empty">Could not load type: ' +
      esc(error && error.message ? error.message : String(error)) + '</p>';
  });
}

function ontoRenderTypeDetail() {
  const host = document.getElementById('onto-type-detail');
  if (!host || !ontoTypeDetail) return;
  const type = ontoTypeDetail.type || {};
  const links = ontoTypeDetail.links || [];
  const linkRows = links.map(function (link) {
    return '<tr><td class="mono">' + esc(link.api_name) + '</td>' +
      '<td>' + (link.direction === 'out' ? 'out → ' : 'in ← ') +
      '<span class="mono">' + esc(link.other) + '</span></td>' +
      '<td class="onto-count">' + esc(link.count) + '</td></tr>';
  }).join('');
  const objects = ontoTypeObjects || { items: [], total: 0, page: 1, page_size: 50 };
  const pager = ontoPager(objects.total, objects.page, objects.page_size, 'ontoTypeObjectPage');
  host.innerHTML = '<section class="card onto-detail-card">' +
    '<div class="onto-detail-head"><h3>' + esc(type.api_name || '') + '</h3>' +
    '<button type="button" class="onto-close" onclick="ontoCloseDetail()">Close</button></div>' +
    (type.description ? '<p class="meta">' + esc(type.description) + '</p>' : '') +
    '<h4>Properties</h4>' +
    '<table class="onto-props"><thead><tr><th>Name</th><th>Type</th>' +
    '<th>Required</th><th>Key</th></tr></thead><tbody>' +
    ((type.properties || []).map(function (property) {
      return '<tr><td class="mono">' + esc(property.name) + '</td>' +
        '<td>' + esc(property.value_type) + '</td>' +
        '<td>' + (property.required ? 'yes' : 'no') + '</td>' +
        '<td>' + (property.is_key ? 'key' : '') + '</td></tr>';
    }).join('') || '<tr><td colspan="4" class="meta">none</td></tr>') +
    '</tbody></table>' +
    '<h4>Link types</h4>' +
    (linkRows ?
      '<table class="onto-props"><thead><tr><th>Link type</th><th>Direction</th>' +
      '<th>Links</th></tr></thead><tbody>' + linkRows + '</tbody></table>' :
      '<p class="empty">No link types touch this type.</p>') +
    '<h4>Objects <span class="meta">' + esc(objects.total) + ' total</span></h4>' +
    ontoObjectTable(objects.items) + pager +
    '<div id="onto-type-object-detail" class="onto-detail"></div>' +
    '</section>';
  ontoWireObjectButtons(host);
}

function ontoTypeObjectPage(page) {
  const objects = ontoTypeObjects;
  if (!objects || page < 1) return;
  const params = { type: objects.type, page: page, page_size: objects.page_size };
  API.get('/api/ontology/objects' + ontoQuery(params)).then(function (data) {
    ontoTypeObjects = {
      type: objects.type,
      page: data.page || page,
      page_size: data.page_size || objects.page_size,
      items: data.items || [],
      total: data.total || 0,
    };
    ontoRenderTypeDetail();
  }).catch(function (error) {
    ontoFail('onto-type-detail', error);
  });
}

// -- Instances tab ---------------------------------------------------------

function ontoQuery(params) {
  const parts = [];
  Object.keys(params).forEach(function (key) {
    const value = params[key];
    if (value === null || value === undefined || value === '') return;
    parts.push(encodeURIComponent(key) + '=' + encodeURIComponent(value));
  });
  return parts.length ? '?' + parts.join('&') : '';
}

function ontoFillTypeFilter() {
  const select = document.getElementById('onto-type-filter');
  if (!select) return;
  const types = (ontoTypesCache && ontoTypesCache.types) || [];
  select.innerHTML = '<option value="">All types</option>' + types.map(function (type) {
    return '<option value="' + esc(type.api_name) + '">' + esc(type.api_name) + '</option>';
  }).join('');
  select.value = ontoInstanceState.type || '';
  select.onchange = function () {
    ontoInstanceState.type = select.value;
    ontoInstanceState.page = 1;
    ontoInstanceData = null;
    ontoLoadInstances();
  };
  const search = document.getElementById('onto-search');
  if (search) {
    search.value = ontoInstanceState.q || '';
    search.onkeydown = function (event) {
      if (event.key === 'Enter') ontoSearchInstances();
    };
  }
  const button = document.getElementById('onto-search-btn');
  if (button) button.onclick = ontoSearchInstances;
}

function ontoSearchInstances() {
  const input = document.getElementById('onto-search');
  ontoInstanceState.q = input ? input.value.trim() : '';
  ontoInstanceState.page = 1;
  ontoInstanceData = null;
  ontoLoadInstances();
}

function ontoLoadInstances() {
  const body = document.getElementById('onto-instances-body');
  if (!body) return;
  body.innerHTML = '<p class="empty">Loading objects…</p>';
  const state = ontoInstanceState;
  const params = {
    type: state.type,
    q: state.q,
    page: state.page,
    page_size: state.page_size,
  };
  API.get('/api/ontology/objects' + ontoQuery(params)).then(function (data) {
    ontoInstanceData = data;
    ontoRenderInstances();
  }).catch(function (error) {
    ontoFail('onto-instances-body', error);
  });
}

function ontoRenderInstances() {
  const body = document.getElementById('onto-instances-body');
  if (!body || !ontoInstanceData) return;
  const data = ontoInstanceData;
  const items = data.items || [];
  const meta = document.getElementById('onto-instance-meta');
  if (meta) {
    const filtered = ontoInstanceState.type || ontoInstanceState.q;
    meta.textContent = data.total + (filtered ? ' matching' : '') + ' objects';
  }
  if (!items.length) {
    const filtered = ontoInstanceState.type || ontoInstanceState.q;
    body.innerHTML = '<p class="empty">' + (filtered ?
      'No objects match this filter.' : 'No objects yet - create one in the chat first.') + '</p>';
    return;
  }
  body.innerHTML = ontoObjectTable(items) +
    ontoPager(data.total, data.page, data.page_size, 'ontoInstancesPage');
  ontoWireObjectButtons(body);
}

function ontoInstancesPage(page) {
  if (page < 1) return;
  ontoInstanceState.page = page;
  ontoInstanceData = null;
  ontoLoadInstances();
}

// -- shared object table and detail ---------------------------------------

function ontoObjectTable(items) {
  const list = items || [];
  if (!list.length) return '<p class="empty">No objects on this page.</p>';
  const rows = list.map(function (item) {
    const props = item.props || {};
    const preview = Object.keys(props).slice(0, 3).map(function (key) {
      return esc(key) + ': ' + esc(props[key]);
    }).join(' · ');
    return '<tr><td><button type="button" class="onto-btn-link" data-onto-object="' +
      esc(item.id) + '">' + esc(item.label || '(no label)') + '</button></td>' +
      '<td class="mono">' + esc(item.type) + '</td>' +
      '<td class="meta">' + preview + '</td></tr>';
  }).join('');
  return '<div class="onto-scroll"><table class="onto-table">' +
    '<thead><tr><th>Label</th><th>Type</th><th>Properties</th></tr></thead>' +
    '<tbody>' + rows + '</tbody></table></div>';
}

function ontoPager(total, page, pageSize, handler) {
  const pages = Math.max(1, Math.ceil((total || 0) / (pageSize || 50)));
  const current = Math.min(Math.max(1, page || 1), pages);
  const prev = current > 1 ?
    '<button type="button" data-page="' + (current - 1) + '">← Prev</button>' : '';
  const next = current < pages ?
    '<button type="button" data-page="' + (current + 1) + '">Next →</button>' : '';
  return '<div class="onto-pager" data-handler="' + handler + '">' +
    '<span class="meta">page ' + current + ' of ' + pages + ' · ' + (total || 0) + ' total</span>' +
    prev + next + '</div>';
}

function ontoWireObjectButtons(root) {
  root.querySelectorAll('[data-onto-object]').forEach(function (button) {
    button.addEventListener('click', function () {
      ontoShowObject(Number(button.getAttribute('data-onto-object')));
    });
  });
  root.querySelectorAll('.onto-pager').forEach(function (pager) {
    const handler = pager.getAttribute('data-handler');
    pager.querySelectorAll('[data-page]').forEach(function (button) {
      button.addEventListener('click', function () {
        const page = Number(button.getAttribute('data-page'));
        if (handler === 'ontoTypeObjectPage') ontoTypeObjectPage(page);
        else ontoInstancesPage(page);
      });
    });
  });
}

function ontoDetailHost() {
  return document.getElementById('onto-object-detail') ||
    document.getElementById('onto-type-object-detail');
}

function ontoShowObject(objectId) {
  const host = ontoDetailHost();
  if (!host) return;
  host.innerHTML = '<p class="empty">Loading object…</p>';
  API.get('/api/ontology/objects/' + encodeURIComponent(objectId)).then(function (data) {
    ontoRenderObjectDetail(data, host);
  }).catch(function (error) {
    const target = ontoDetailHost();
    if (target) target.innerHTML = '<p class="empty">Could not load object: ' +
      esc(error && error.message ? error.message : String(error)) + '</p>';
  });
}

function ontoLinksList(links, direction) {
  const subset = (links || []).filter(function (link) {
    return link.direction === direction;
  });
  if (!subset.length) {
    return '<p class="empty">No ' + (direction === 'out' ? 'outgoing' : 'incoming') +
      ' links.</p>';
  }
  return '<ul class="onto-link-list">' + subset.map(function (link) {
    return '<li><span class="mono">' + esc(link.api_name) + '</span> ' +
      (direction === 'out' ? '→' : '←') + ' <button type="button" class="onto-btn-link" ' +
      'data-onto-object="' + esc(link.other.id) + '">' +
      esc(link.other.label || '(no label)') + '</button> ' +
      '<span class="meta">' + esc(link.other.type) + '</span></li>';
  }).join('') + '</ul>';
}

function ontoRenderObjectDetail(data, host) {
  const object = data.object || {};
  const props = object.props || {};
  const propRows = Object.keys(props).map(function (key) {
    return '<tr><td class="mono">' + esc(key) + '</td><td>' + esc(props[key]) + '</td></tr>';
  }).join('');
  host.innerHTML = '<section class="card onto-detail-card">' +
    '<div class="onto-detail-head"><h3><span class="mono">' + esc(object.type) + '</span>' +
    ' · ' + esc(object.label || '(no label)') + '</h3>' +
    '<button type="button" class="onto-close" onclick="ontoCloseDetail()">Close</button></div>' +
    '<h4>Properties</h4>' +
    (propRows ? '<table class="onto-props"><tbody>' + propRows + '</tbody></table>' :
      '<p class="empty">No properties.</p>') +
    '<h4>Outgoing links</h4>' + ontoLinksList(data.links, 'out') +
    '<h4>Incoming links</h4>' + ontoLinksList(data.links, 'in') +
    '</section>';
  ontoWireObjectButtons(host);
}

function ontoCloseDetail() {
  ['onto-object-detail', 'onto-type-object-detail', 'onto-type-detail'].forEach(function (id) {
    const host = document.getElementById(id);
    if (host) host.innerHTML = '';
  });
}
