// WebSocket link to the PARALLAX server with automatic reconnection.
export class Link {
  constructor(role) {
    this.role = role;
    this.handlers = new Map();
    this.connected = false;
    this.config = null;
    this.lastMessage = 0;
    if (location.protocol.startsWith('http')) this._open();
  }

  on(type, fn) {
    if (!this.handlers.has(type)) this.handlers.set(type, []);
    this.handlers.get(type).push(fn);
    return this;
  }

  emit(type, data) {
    for (const fn of this.handlers.get(type) || []) {
      try { fn(data); } catch (e) { console.error(`[link] handler ${type}`, e); }
    }
  }

  send(obj) {
    if (this.ws && this.ws.readyState === 1) this.ws.send(JSON.stringify(obj));
  }

  cmd(cmd, extra = {}) { this.send({ type: 'cmd', cmd, ...extra }); }
  set(path, value) { this.send({ type: 'set', path, value }); }

  _open() {
    const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`);
    this.ws = ws;
    ws.onopen = () => {
      this.connected = true;
      this.send({ type: 'hello', role: this.role });
      this.emit('open');
    };
    ws.onmessage = (e) => {
      let m;
      try { m = JSON.parse(e.data); } catch { return; }
      this.lastMessage = performance.now();
      if (m.config) this.config = m.config;
      this.emit(m.type, m);
      if (m.type === 'event') this.emit('event:' + m.event.name, m.event);
    };
    ws.onclose = () => {
      const was = this.connected;
      this.connected = false;
      if (was) this.emit('close');
      setTimeout(() => this._open(), 1000);
    };
    ws.onerror = () => {};
  }
}
