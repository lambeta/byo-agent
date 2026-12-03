const API = {
  async get(path) {
    const response = await fetch(path);
    return response.json();
  },
  async post(path, body) {
    const response = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    });
    return response.json();
  },
  async upload(path, file, fields) {
    // No Content-Type header: the browser sets the multipart boundary itself.
    const form = new FormData();
    Object.entries(fields || {}).forEach(function (pair) { form.append(pair[0], pair[1]); });
    form.append('file', file, file.name);
    const response = await fetch(path, { method: 'POST', body: form });
    return response.json();
  },
  async stream(message, attachments, onFrame) {
    const response = await fetch('/api/chat/stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message, attachments: attachments || [] }),
    });
    if (!response.ok) {
      let payload = {};
      try { payload = await response.json(); } catch (error) { payload = {}; }
      onFrame('error', payload);
      return;
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let index = buffer.indexOf('\n\n');
      while (index >= 0) {
        const chunk = buffer.slice(0, index);
        buffer = buffer.slice(index + 2);
        let event = 'message';
        let data = '';
        for (const line of chunk.split('\n')) {
          if (line.startsWith('event: ')) event = line.slice(7);
          else if (line.startsWith('data: ')) data += line.slice(6);
        }
        try { onFrame(event, JSON.parse(data)); } catch (error) { /* ignore partial frame */ }
        index = buffer.indexOf('\n\n');
      }
    }
  },
};
