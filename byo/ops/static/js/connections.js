// The Connections view — every configured MCP server and its startup outcome.
// Mechanism: /api/mcp returns the same startup diagnostics the terminal's
// `byo mcp` prints, so both surfaces agree on what the configuration connected
// and what the naming rules dropped. The view is a projection of that record:
// it changes nothing and never retries a server.

function connStateChip(server) {
  if (server.status === 'connected') return '<span class="chip ok">connected</span>';
  return '<span class="chip bad">unavailable</span>';
}

function connServerCard(server) {
  const mirrored = (server.mirrored || []);
  const toolLine = server.status === 'connected'
    ? '<div class="meta">' + mirrored.length + ' tool' +
      (mirrored.length === 1 ? '' : 's') + ' the agent sees' +
      (mirrored.length ? ': ' + esc(mirrored.join(', ')) : '') + '</div>'
    : '<div class="bad">' + esc(server.reason || 'no reason recorded') + '</div>';
  const conflicts = (server.conflicts || []).map(function (c) {
    return '<li>Dropped <code>' + esc(c.tool) + '</code> (' + esc(c.name) + '): ' +
      esc(c.reason) + '</li>';
  }).join('');
  return '<div class="card conn-card"><div class="meta"><code>' + esc(server.server) +
    '</code> · ' + esc(server.transport) + ' · <code>' + esc(server.launch) +
    '</code></div>' +
    '<div>' + connStateChip(server) + '</div>' + toolLine +
    (conflicts ? '<ul class="meta">' + conflicts + '</ul>' : '') + '</div>';
}

function connectionsView(data) {
  if (!data || !data.configured) {
    return '<section class="card"><h1>Connections</h1>' +
      '<p class="empty">MCP is off — set BYO_MCP_SERVERS to configure servers.</p></section>';
  }
  const cards = (data.servers || []).map(connServerCard).join('');
  const conflicts = (data.conflicts || []).map(function (c) {
    return '<tr><td><code>' + esc(c.server) + '</code></td>' +
      '<td><code>' + esc(c.tool) + '</code></td>' +
      '<td><code>' + esc(c.name) + '</code></td>' +
      '<td>' + esc(c.reason) + '</td></tr>';
  }).join('');
  return '<section class="card"><h1>Connections</h1>' +
    '<p class="meta">Every configured MCP server, from the startup report — the same record ' +
    'the terminal’s <code>byo mcp</code> prints.</p>' +
    '<div class="grid">' + cards + '</div></section>' +
    (conflicts
      ? '<section class="card conn-dropped"><h1>Dropped tools</h1>' +
        '<p class="meta">Naming conflicts resolved by the deterministic rules: the first ' +
        'declaration wins and a built-in is never shadowed.</p>' +
        '<table><tr><th>server</th><th>tool</th><th>mirrored name</th><th>reason</th></tr>' +
        conflicts + '</table></section>'
      : '');
}
