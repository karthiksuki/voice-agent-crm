"""In-page visual overlay: an agent cursor and a highlight ring.

Injected into every page with ``add_init_script`` so the evaluator can see
which element the agent is touching. It has ``pointer-events: none`` so it
never blocks real clicks.
"""

OVERLAY_JS = r"""
(() => {
  if (window.__agent) return;
  const install = () => {
    if (document.getElementById('agent-cursor')) return;
    const style = document.createElement('style');
    style.textContent = `
      #agent-cursor, #agent-ring { position: fixed; pointer-events: none; z-index: 2147483647; }
      #agent-cursor { width: 18px; height: 18px; border-radius: 50%;
        background: rgba(37, 99, 235, 0.9); border: 2px solid #fff;
        box-shadow: 0 0 6px rgba(0,0,0,.35); transform: translate(-50%, -50%);
        transition: left .35s ease, top .35s ease; left: -40px; top: -40px; }
      #agent-ring { border: 3px solid #2563eb; border-radius: 6px;
        box-shadow: 0 0 0 4px rgba(37,99,235,.25); transition: all .25s ease;
        display: none; }
    `;
    document.head.appendChild(style);
    const cursor = document.createElement('div');
    cursor.id = 'agent-cursor';
    const ring = document.createElement('div');
    ring.id = 'agent-ring';
    document.body.appendChild(cursor);
    document.body.appendChild(ring);
  };
  if (document.body) install();
  else document.addEventListener('DOMContentLoaded', install);

  window.__agent = {
    highlight(rect) {
      const ring = document.getElementById('agent-ring');
      const cursor = document.getElementById('agent-cursor');
      if (!ring || !cursor || !rect) return;
      ring.style.display = 'block';
      ring.style.left = (rect.x - 4) + 'px';
      ring.style.top = (rect.y - 4) + 'px';
      ring.style.width = (rect.width + 8) + 'px';
      ring.style.height = (rect.height + 8) + 'px';
      cursor.style.left = (rect.x + rect.width / 2) + 'px';
      cursor.style.top = (rect.y + rect.height / 2) + 'px';
    },
    clear() {
      const ring = document.getElementById('agent-ring');
      if (ring) ring.style.display = 'none';
    },
  };
})();
"""
