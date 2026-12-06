// The Ontology view — each Q&A's reasoning pipeline, drawn from the record.
// Mechanism: /api/ontology projects the trajectory's ontology_step events into
// runs; this file only renders them. Each run is one question with its steps on
// a line in the order they ran; clicking a step expands its name, duration,
// thought and the Cypher it ran. The view is a projection: nothing here is a second
// source of truth and a run that never finished says so.
//
// Three more read-only tabs browse the local store: Graph draws object types as
// nodes and link types as arrows, Types lists each object type with its properties
// and link types, Instances searches and pages objects and opens one object's
// properties and links. Nothing here writes.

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

let ontoTab = 'graph';
let ontoRunsData = null;
let ontoTypesCache = null;
let ontoInstanceState = { type: '', q: '', page: 1, page_size: 50 };
let ontoInstanceData = null;
let ontoTypeDetail = null;
let ontoTypeObjects = null;

// Graph view state: the deterministic layout is computed once per data load;
// zoom/pan are view-only, and the selection survives a tab switch.
const ONTO_GRAPH_W = 1200;
const ONTO_GRAPH_H = 800;
const ONTO_GRAPH_ITERATIONS = 160;
let ontoGraphModelCache = null;
let ontoGraphLayoutCache = null;
let ontoGraphSelected = null;
let ontoGraphZoom = 1;
let ontoGraphPan = { x: 0, y: 0 };
let ontoGraphDrag = null;
let ontoGraphSuppressClick = false;

function ontoTabsHtml() {
  const tabs = [['graph', 'Graph'], ['types', 'Types'],
    ['instances', 'Instances'], ['runs', 'Runs']];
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
  if (ontoTab === 'graph') {
    return '<div class="section-head"><h2>Graph</h2><span class="meta">' +
      'object types connected by link types</span></div>' +
      '<div id="onto-graph-body"><p class="empty">Loading graph…</p></div>' +
      '<div id="onto-type-detail" class="onto-detail"></div>';
  }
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
  if (['graph', 'types', 'instances', 'runs'].indexOf(name) < 0 || name === ontoTab) return;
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
  if (ontoTab === 'graph') {
    if (ontoTypesCache) ontoRenderGraph();
    else ontoLoadGraph();
    return;
  }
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

// -- Graph tab -------------------------------------------------------------

function ontoLoadGraph() {
  const body = document.getElementById('onto-graph-body');
  if (!body) return;
  body.innerHTML = '<p class="empty">Loading graph…</p>';
  API.get('/api/ontology/types').then(function (data) {
    ontoTypesCache = data || { types: [] };
    ontoRenderGraph();
  }).catch(function (error) {
    ontoFail('onto-graph-body', error);
  });
}

// One link type is one edge. The API repeats it on both endpoint types, so the
// first occurrence wins; the endpoint pair is rebuilt from the viewing type's
// direction. Different link types between the same pair stay separate edges.
function ontoGraphModel(types) {
  const list = (types || []).slice().sort(function (a, b) {
    return String(a.api_name || '').toLowerCase()
      .localeCompare(String(b.api_name || '').toLowerCase());
  });
  const nodes = list.map(function (type) {
    return {
      id: type.api_name,
      label: type.display_name || type.api_name,
      count: type.object_count || 0,
      props: (type.properties || []).map(function (property) { return property.name; }),
      raw: type,
    };
  });
  const seen = {};
  const edges = [];
  list.forEach(function (type) {
    (type.link_types || []).forEach(function (entry) {
      const apiName = entry && entry.api_name;
      if (!apiName || seen[apiName]) return;
      seen[apiName] = true;
      const out = entry.direction === 'out';
      edges.push({
        id: 'edge-' + apiName,
        apiName: apiName,
        from: out ? type.api_name : entry.other,
        to: out ? entry.other : type.api_name,
        // The backend owns this value; when it is absent we keep the edge bare
        // instead of guessing a default that would mislabel the relationship.
        cardinality: entry.cardinality || '',
      });
    });
  });
  return { nodes: nodes, edges: edges };
}

function ontoGraphShortLabel(text, limit) {
  const value = String(text || '');
  return value.length > limit ? value.slice(0, limit - 1) + '…' : value;
}

function ontoGraphNum(value) {
  return String(Math.round(value * 100) / 100);
}

// Compact form of the backend's cardinality enum; anything unrecognised is
// shown verbatim so a new enum value never silently becomes a wrong diagram.
function ontoGraphCardinalityCode(value) {
  const key = String(value == null ? '' : value).trim();
  const codes = {
    one_to_one: '1 : 1',
    one_to_many: '1 : N',
    many_to_one: 'N : 1',
    many_to_many: 'N : N',
  };
  return Object.prototype.hasOwnProperty.call(codes, key) ? codes[key] : key;
}

// Deterministic layout: a golden-angle spiral seeds the nodes, then a fixed
// number of repulsion/spring/collision passes settle them. No randomness and no
// animation loop, so the same payload always paints the same picture.
function ontoGraphComputeLayout(model) {
  const nodes = model.nodes.map(function (node) {
    const label = ontoGraphShortLabel(node.label, 26);
    const width = Math.round(Math.max(104, Math.min(240, label.length * 7.8 + 28)));
    return {
      id: node.id, label: label, fullLabel: node.label, count: node.count,
      props: node.props, raw: node.raw, w: width, h: 48, x: 0, y: 0,
    };
  });
  const count = nodes.length;
  if (!count) return nodes;
  const byId = {};
  const indexById = {};
  nodes.forEach(function (node, index) {
    byId[node.id] = node;
    indexById[node.id] = index;
  });
  const edges = model.edges.filter(function (edge) {
    return byId[edge.from] && byId[edge.to];
  });
  const golden = Math.PI * (3 - Math.sqrt(5));
  nodes.forEach(function (node, index) {
    if (count === 1) {
      node.x = ONTO_GRAPH_W / 2;
      node.y = ONTO_GRAPH_H / 2;
      return;
    }
    const angle = index * golden;
    const radius = 48 + Math.sqrt((index + 0.5) / count) * 300;
    node.x = ONTO_GRAPH_W / 2 + Math.cos(angle) * radius;
    node.y = ONTO_GRAPH_H / 2 + Math.sin(angle) * radius * 0.8;
  });
  const vx = new Array(count).fill(0);
  const vy = new Array(count).fill(0);
  for (let step = 0; step < ONTO_GRAPH_ITERATIONS; step += 1) {
    const fx = new Array(count).fill(0);
    const fy = new Array(count).fill(0);
    for (let i = 0; i < count; i += 1) {
      for (let j = i + 1; j < count; j += 1) {
        const a = nodes[i];
        const b = nodes[j];
        let dx = b.x - a.x;
        let dy = b.y - a.y;
        let dist = Math.sqrt(dx * dx + dy * dy);
        if (dist < 0.01) {
          dx = 0.01;
          dy = 0.01;
          dist = 0.014;
        }
        const ux = dx / dist;
        const uy = dy / dist;
        if (dist < 430) {
          const push = Math.min(3.2, 13000 / (dist * dist));
          fx[i] -= ux * push;
          fy[i] -= uy * push;
          fx[j] += ux * push;
          fy[j] += uy * push;
        }
        const reach = (Math.sqrt(a.w * a.w + a.h * a.h) +
          Math.sqrt(b.w * b.w + b.h * b.h)) / 2 + 14;
        if (dist < reach) {
          const push = (reach - dist) * 0.5;
          fx[i] -= ux * push;
          fy[i] -= uy * push;
          fx[j] += ux * push;
          fy[j] += uy * push;
        }
      }
    }
    edges.forEach(function (edge) {
      const from = byId[edge.from];
      const to = byId[edge.to];
      if (from === to) return;
      const dx = to.x - from.x;
      const dy = to.y - from.y;
      const dist = Math.sqrt(dx * dx + dy * dy) || 1;
      const pull = (dist - 250) * 0.008;
      const ux = dx / dist;
      const uy = dy / dist;
      const i = indexById[from.id];
      const j = indexById[to.id];
      fx[i] += ux * pull;
      fy[i] += uy * pull;
      fx[j] -= ux * pull;
      fy[j] -= uy * pull;
    });
    nodes.forEach(function (node, index) {
      fx[index] += (ONTO_GRAPH_W / 2 - node.x) * 0.0012;
      fy[index] += (ONTO_GRAPH_H / 2 - node.y) * 0.0012;
      vx[index] = (vx[index] + fx[index]) * 0.78;
      vy[index] = (vy[index] + fy[index]) * 0.78;
      node.x += vx[index];
      node.y += vy[index];
      const halfW = node.w / 2 + 20;
      const halfH = node.h / 2 + 20;
      node.x = Math.min(ONTO_GRAPH_W - halfW, Math.max(halfW, node.x));
      node.y = Math.min(ONTO_GRAPH_H - halfH, Math.max(halfH, node.y));
    });
  }
  // The settled cloud is often smaller than the viewBox; scale positions (not
  // boxes) once so a handful of types fill the frame without touching.
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  nodes.forEach(function (node) {
    minX = Math.min(minX, node.x - node.w / 2);
    maxX = Math.max(maxX, node.x + node.w / 2);
    minY = Math.min(minY, node.y - node.h / 2);
    maxY = Math.max(maxY, node.y + node.h / 2);
  });
  const fit = Math.max(1, Math.min(1.5,
    (ONTO_GRAPH_W - 120) / Math.max(1, maxX - minX),
    (ONTO_GRAPH_H - 120) / Math.max(1, maxY - minY)));
  const centerX = (minX + maxX) / 2;
  const centerY = (minY + maxY) / 2;
  nodes.forEach(function (node) {
    node.x = ONTO_GRAPH_W / 2 + (node.x - centerX) * fit;
    node.y = ONTO_GRAPH_H / 2 + (node.y - centerY) * fit;
  });
  return nodes;
}

// The rectangle point where a line aimed at (targetX, targetY) leaves the node.
function ontoGraphClampPoint(node, targetX, targetY) {
  const dx = targetX - node.x;
  const dy = targetY - node.y;
  if (!dx && !dy) return { x: node.x, y: node.y };
  const halfW = node.w / 2;
  const halfH = node.h / 2;
  const scaleX = dx ? halfW / Math.abs(dx) : Infinity;
  const scaleY = dy ? halfH / Math.abs(dy) : Infinity;
  const scale = Math.min(scaleX, scaleY);
  return { x: node.x + dx * scale, y: node.y + dy * scale };
}

// Edges sharing an endpoint pair get an index so their curves can sit side by
// side; self loops stack above the node.
function ontoGraphEdgeGroups(edges) {
  const groups = {};
  edges.forEach(function (edge) {
    const key = [edge.from, edge.to].sort().join('\u0000');
    if (!groups[key]) groups[key] = [];
    groups[key].push(edge);
  });
  const positions = {};
  Object.keys(groups).forEach(function (key) {
    groups[key].forEach(function (edge, index) {
      positions[edge.id] = { index: index, count: groups[key].length };
    });
  });
  return positions;
}

function ontoGraphEdgeHtml(edge, byId, position) {
  const from = byId[edge.from];
  const to = byId[edge.to];
  if (!from || !to) return '';
  let path = '';
  let labelX = 0;
  let labelY = 0;
  if (from === to) {
    const top = from.y - from.h / 2;
    const lift = 74 + position.index * 34;
    const side = from.w / 2 + 28 + position.index * 22;
    const spread = Math.min(34, from.w / 3);
    const startX = from.x - spread;
    const endX = from.x + spread;
    path = 'M ' + ontoGraphNum(startX) + ' ' + ontoGraphNum(top) +
      ' C ' + ontoGraphNum(from.x - side) + ' ' + ontoGraphNum(top - lift) +
      ' ' + ontoGraphNum(from.x + side) + ' ' + ontoGraphNum(top - lift) +
      ' ' + ontoGraphNum(endX) + ' ' + ontoGraphNum(top);
    labelX = from.x;
    labelY = top - lift * 0.72;
  } else {
    const dx = to.x - from.x;
    const dy = to.y - from.y;
    const dist = Math.sqrt(dx * dx + dy * dy) || 1;
    const offset = position.count > 1
      ? (position.index - (position.count - 1) / 2) * 36 : 0;
    const midX = (from.x + to.x) / 2 - (dy / dist) * offset * 1.8;
    const midY = (from.y + to.y) / 2 + (dx / dist) * offset * 1.8;
    const start = ontoGraphClampPoint(from, midX, midY);
    const end = ontoGraphClampPoint(to, midX, midY);
    path = 'M ' + ontoGraphNum(start.x) + ' ' + ontoGraphNum(start.y) +
      ' Q ' + ontoGraphNum(midX) + ' ' + ontoGraphNum(midY) +
      ' ' + ontoGraphNum(end.x) + ' ' + ontoGraphNum(end.y);
    labelX = 0.25 * start.x + 0.5 * midX + 0.25 * end.x;
    labelY = 0.25 * start.y + 0.5 * midY + 0.25 * end.y - 4;
  }
  const cardinality = edge.cardinality || '';
  const code = ontoGraphCardinalityCode(cardinality);
  const tooltip = edge.apiName + (cardinality ?
    ' · ' + cardinality + (code && code !== cardinality ? ' (' + code + ')' : '') : '');
  return '<g class="onto-graph-edge" data-edge="' + esc(edge.apiName) +
    '" data-from="' + esc(edge.from) + '" data-to="' + esc(edge.to) + '">' +
    '<title>' + esc(tooltip) + '</title>' +
    '<path class="onto-graph-edge-line" d="' + path +
    '" marker-end="url(#onto-graph-arrow)"/>' +
    '<text class="onto-graph-edge-label" x="' + ontoGraphNum(labelX) +
    '" y="' + ontoGraphNum(labelY) + '">' + esc(edge.apiName) + '</text>' +
    (code ? '<text class="onto-graph-cardinality" x="' + ontoGraphNum(labelX) +
      '" y="' + ontoGraphNum(labelY + 13) + '">' + esc(code) + '</text>' : '') +
    '</g>';
}

function ontoGraphNodeHtml(node) {
  const description = (node.raw && node.raw.description) || '';
  const tooltip = [node.fullLabel, description,
    'properties: ' + (node.props.length ? node.props.join(', ') : 'none')]
    .filter(function (part) { return part; }).join(' · ');
  return '<g class="onto-graph-node" data-node="' + esc(node.id) +
    '" tabindex="0" role="button" aria-label="' +
    esc(node.fullLabel + ', ' + node.count + ' instances') + '">' +
    '<title>' + esc(tooltip) + '</title>' +
    '<rect class="onto-graph-box" x="' + ontoGraphNum(node.x - node.w / 2) +
    '" y="' + ontoGraphNum(node.y - node.h / 2) +
    '" width="' + node.w + '" height="' + node.h + '" rx="4"/>' +
    '<text class="onto-graph-label" x="' + ontoGraphNum(node.x) +
    '" y="' + ontoGraphNum(node.y - 2) + '">' + esc(node.label) + '</text>' +
    '<text class="onto-graph-count" x="' + ontoGraphNum(node.x) +
    '" y="' + ontoGraphNum(node.y + 15) + '">' +
    esc(node.count) + ' instances</text></g>';
}

function ontoGraphSvgInner(model) {
  const nodes = ontoGraphLayoutCache || [];
  const byId = {};
  nodes.forEach(function (node) { byId[node.id] = node; });
  const positions = ontoGraphEdgeGroups(model.edges);
  const edgeMarkup = model.edges.map(function (edge) {
    return ontoGraphEdgeHtml(edge, byId,
      positions[edge.id] || { index: 0, count: 1 });
  }).join('');
  const nodeMarkup = nodes.map(ontoGraphNodeHtml).join('');
  return '<defs><marker id="onto-graph-arrow" viewBox="0 0 10 10" refX="9" refY="5"' +
    ' markerWidth="7" markerHeight="7" orient="auto-start-reverse">' +
    '<path class="onto-graph-arrow" d="M 0 0 L 10 5 L 0 10 z"/></marker></defs>' +
    '<g class="onto-graph-world" transform="translate(' +
    ontoGraphNum(ontoGraphPan.x) + ' ' + ontoGraphNum(ontoGraphPan.y) +
    ') scale(' + ontoGraphNum(ontoGraphZoom) + ')">' +
    edgeMarkup + nodeMarkup + '</g>';
}

function ontoGraphPaintSvg() {
  const svg = document.querySelector('.onto-graph-svg');
  if (!svg || !ontoGraphModelCache || !ontoGraphLayoutCache) return;
  svg.innerHTML = ontoGraphSvgInner(ontoGraphModelCache);
  ontoGraphApplySelection();
}

function ontoGraphApplySelection() {
  const svg = document.querySelector('.onto-graph-svg');
  if (!svg || !ontoGraphModelCache) return;
  const selected = ontoGraphSelected;
  const neighbours = {};
  if (selected) neighbours[selected] = true;
  (ontoGraphModelCache.edges || []).forEach(function (edge) {
    if (edge.from === selected) neighbours[edge.to] = true;
    if (edge.to === selected) neighbours[edge.from] = true;
  });
  svg.querySelectorAll('.onto-graph-node').forEach(function (element) {
    const id = element.getAttribute('data-node');
    element.classList.toggle('is-selected', Boolean(selected) && id === selected);
    element.classList.toggle('is-dim', Boolean(selected) && !neighbours[id]);
  });
  svg.querySelectorAll('.onto-graph-edge').forEach(function (element) {
    const from = element.getAttribute('data-from');
    const to = element.getAttribute('data-to');
    const touches = !selected || from === selected || to === selected;
    element.classList.toggle('is-dim', !touches);
  });
}

function ontoGraphChoose(apiName) {
  if (!apiName) return;
  ontoGraphSelected = apiName;
  ontoGraphApplySelection();
  ontoShowType(apiName);
}

function ontoGraphSvgPoint(svg, event) {
  if (!svg || !svg.createSVGPoint) return { x: event.clientX, y: event.clientY };
  const point = svg.createSVGPoint();
  point.x = event.clientX;
  point.y = event.clientY;
  const matrix = svg.getScreenCTM();
  if (!matrix) return { x: point.x, y: point.y };
  const local = point.matrixTransform(matrix.inverse());
  return { x: local.x, y: local.y };
}

function ontoGraphZoomAt(x, y, factor) {
  const next = Math.min(2.5, Math.max(0.5, ontoGraphZoom * factor));
  const worldX = (x - ontoGraphPan.x) / ontoGraphZoom;
  const worldY = (y - ontoGraphPan.y) / ontoGraphZoom;
  ontoGraphPan = { x: x - worldX * next, y: y - worldY * next };
  ontoGraphZoom = next;
  ontoGraphPaintSvg();
}

function ontoGraphWheel(event) {
  event.preventDefault();
  const point = ontoGraphSvgPoint(event.currentTarget, event);
  ontoGraphZoomAt(point.x, point.y, event.deltaY < 0 ? 1.12 : 1 / 1.12);
}

function ontoGraphPointerDown(event) {
  if (event.button !== 0 || !event.isPrimary) return;
  const svg = event.currentTarget;
  const point = ontoGraphSvgPoint(svg, event);
  ontoGraphSuppressClick = false;
  const nodeElement = event.target.closest ? event.target.closest('.onto-graph-node') : null;
  if (nodeElement) {
    const id = nodeElement.getAttribute('data-node');
    const node = (ontoGraphLayoutCache || []).filter(function (item) {
      return item.id === id;
    })[0];
    if (!node) return;
    ontoGraphDrag = {
      mode: 'node', node: node, start: point,
      origin: { x: node.x, y: node.y }, moved: false,
    };
  } else {
    ontoGraphDrag = {
      mode: 'pan', start: point,
      origin: { x: ontoGraphPan.x, y: ontoGraphPan.y }, moved: false,
    };
  }
  try { svg.setPointerCapture(event.pointerId); } catch (error) { /* no capture */ }
  event.preventDefault();
}

function ontoGraphPointerMove(event) {
  if (!ontoGraphDrag) return;
  const point = ontoGraphSvgPoint(event.currentTarget, event);
  const dx = point.x - ontoGraphDrag.start.x;
  const dy = point.y - ontoGraphDrag.start.y;
  if (Math.abs(dx) + Math.abs(dy) > 2) ontoGraphDrag.moved = true;
  if (ontoGraphDrag.mode === 'pan') {
    ontoGraphPan = {
      x: ontoGraphDrag.origin.x + dx,
      y: ontoGraphDrag.origin.y + dy,
    };
  } else {
    const node = ontoGraphDrag.node;
    node.x = ontoGraphDrag.origin.x + dx / ontoGraphZoom;
    node.y = ontoGraphDrag.origin.y + dy / ontoGraphZoom;
    const halfW = node.w / 2 + 20;
    const halfH = node.h / 2 + 20;
    node.x = Math.min(ONTO_GRAPH_W - halfW, Math.max(halfW, node.x));
    node.y = Math.min(ONTO_GRAPH_H - halfH, Math.max(halfH, node.y));
  }
  ontoGraphPaintSvg();
  event.preventDefault();
}

function ontoGraphPointerUp(event) {
  const drag = ontoGraphDrag;
  ontoGraphDrag = null;
  try { event.currentTarget.releasePointerCapture(event.pointerId); } catch (error) { /* no capture */ }
  if (!drag) return;
  if (drag.mode === 'node' && !drag.moved) {
    // A real mouse click cannot be trusted here: pointer capture on mouse down
    // retargets the trailing click to the <svg>, so event.target is never the
    // node. Choose on the tap itself and let the short-lived flag swallow the
    // one click that follows, then clear it so it cannot eat the next click.
    ontoGraphSuppressClick = true;
    window.setTimeout(function () { ontoGraphSuppressClick = false; }, 0);
    ontoGraphChoose(drag.node.id);
    return;
  }
  ontoGraphSuppressClick = drag.moved;
}

function ontoGraphClick(event) {
  if (ontoGraphSuppressClick) {
    ontoGraphSuppressClick = false;
    return;
  }
  const node = event.target.closest ? event.target.closest('.onto-graph-node') : null;
  if (node) ontoGraphChoose(node.getAttribute('data-node'));
}

function ontoGraphKeyDown(event) {
  const node = event.target.closest ? event.target.closest('.onto-graph-node') : null;
  if (!node) return;
  if (event.key === 'Enter' || event.key === ' ' || event.key === 'Spacebar') {
    event.preventDefault();
    ontoGraphChoose(node.getAttribute('data-node'));
  }
}

function ontoGraphWire() {
  const svg = document.querySelector('.onto-graph-svg');
  if (!svg) return;
  const zoomIn = document.getElementById('onto-graph-zoom-in');
  const zoomOut = document.getElementById('onto-graph-zoom-out');
  const fit = document.getElementById('onto-graph-fit');
  if (zoomIn) {
    zoomIn.addEventListener('click', function () {
      ontoGraphZoomAt(ONTO_GRAPH_W / 2, ONTO_GRAPH_H / 2, 1.2);
    });
  }
  if (zoomOut) {
    zoomOut.addEventListener('click', function () {
      ontoGraphZoomAt(ONTO_GRAPH_W / 2, ONTO_GRAPH_H / 2, 1 / 1.2);
    });
  }
  if (fit) {
    fit.addEventListener('click', function () {
      ontoGraphZoom = 1;
      ontoGraphPan = { x: 0, y: 0 };
      ontoGraphPaintSvg();
    });
  }
  svg.addEventListener('wheel', ontoGraphWheel, { passive: false });
  svg.addEventListener('pointerdown', ontoGraphPointerDown);
  svg.addEventListener('pointermove', ontoGraphPointerMove);
  svg.addEventListener('pointerup', ontoGraphPointerUp);
  svg.addEventListener('pointercancel', ontoGraphPointerUp);
  svg.addEventListener('click', ontoGraphClick);
  svg.addEventListener('keydown', ontoGraphKeyDown);
}

function ontoRenderGraph() {
  const body = document.getElementById('onto-graph-body');
  if (!body) return;
  const types = (ontoTypesCache && ontoTypesCache.types) || [];
  ontoGraphModelCache = ontoGraphModel(types);
  if (!ontoGraphModelCache.nodes.length) {
    ontoGraphLayoutCache = null;
    ontoGraphSelected = null;
    body.innerHTML = '<p class="empty">No object types yet — ask in the chat to ' +
      'create one; its graph appears here.</p>';
    return;
  }
  ontoGraphLayoutCache = ontoGraphComputeLayout(ontoGraphModelCache);
  ontoGraphZoom = 1;
  ontoGraphPan = { x: 0, y: 0 };
  const stillThere = ontoGraphModelCache.nodes.some(function (node) {
    return node.id === ontoGraphSelected;
  });
  if (!stillThere) ontoGraphSelected = null;
  body.innerHTML = '<div class="onto-graph-wrap">' +
    '<div class="onto-graph-toolbar" role="toolbar" aria-label="Graph controls">' +
    '<button type="button" id="onto-graph-zoom-in" title="Zoom in" ' +
    'aria-label="Zoom in">+</button>' +
    '<button type="button" id="onto-graph-zoom-out" title="Zoom out" ' +
    'aria-label="Zoom out">−</button>' +
    '<button type="button" id="onto-graph-fit" title="Fit graph" ' +
    'aria-label="Fit graph">Fit</button>' +
    '<span class="onto-graph-legend">Node = object type · arrow = link type ' +
    '(1 : N) · number = instances</span></div>' +
    '<svg class="onto-graph-svg" viewBox="0 0 1200 800" ' +
    'preserveAspectRatio="xMidYMid meet" role="img" ' +
    'aria-label="Ontology graph: object types and link types"></svg></div>' +
    '<p class="onto-graph-hint">Click a node for its type details. Tab to a node ' +
    'and press Enter or Space. Escape clears the selection.</p>';
  ontoGraphPaintSvg();
  ontoGraphWire();
  if (ontoGraphSelected) {
    ontoGraphApplySelection();
    ontoShowType(ontoGraphSelected);
  }
}

// Escape clears the graph selection, unless the chat is maximized: that Escape
// belongs to the shell and restores the normal layout first.
document.addEventListener('keydown', function (event) {
  if (event.key !== 'Escape') return;
  if (document.body.classList.contains('dock-max')) return;
  if (ontoTab !== 'graph' || !ontoGraphSelected) return;
  ontoGraphSelected = null;
  ontoGraphApplySelection();
  ontoCloseDetail();
});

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
    const cardinality = link.cardinality || '';
    const code = ontoGraphCardinalityCode(cardinality);
    return '<tr><td class="mono">' + esc(link.api_name) + '</td>' +
      '<td>' + (link.direction === 'out' ? 'out → ' : 'in ← ') +
      '<span class="mono">' + esc(link.other) + '</span></td>' +
      '<td class="onto-count">' + esc(link.count) + '</td>' +
      '<td class="mono" title="' + esc(cardinality || 'cardinality not recorded') + '">' +
      (code ? esc(code) : '—') + '</td></tr>';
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
      '<th>Links</th><th>Cardinality</th></tr></thead><tbody>' + linkRows +
      '</tbody></table>' :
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
  // In the graph tab, closing the detail also clears the node selection. The
  // Escape handler clears it first, so this is a no-op when nothing is selected.
  if (ontoTab === 'graph' && ontoGraphSelected) {
    ontoGraphSelected = null;
    ontoGraphApplySelection();
  }
}
