/* BaiLongma-style Force-Directed Memory Cortex Graph */
(function () {
  const CAT_COLORS = {
    hub: "#f5b041",
    profile: "#00e5ff",
    preference: "#00ff9d",
    project: "#a855f7",
    manual: "#38bdf8",
    auto: "#fbbf24",
    general: "#94a3b8",
  };

  class BrainGraph {
    constructor(canvas, onSelect) {
      this.canvas = canvas;
      this.ctx = canvas.getContext("2d");
      this.onSelect = onSelect;
      this.nodes = [];
      this.edges = [];
      this.drag = null;
      this.hover = null;
      this._bind();
      this._loop = this._loop.bind(this);
      requestAnimationFrame(this._loop);
    }

    setFacts(facts) {
      const w = this.canvas.width || 600, h = this.canvas.height || 400;
      const cx = w / 2, cy = h / 2;
      const nodes = [{ id: "hub", label: "CORTEX", type: "hub", x: cx, y: cy, vx: 0, vy: 0, r: 22, fixed: true }];
      const edges = [];
      const cats = {};

      (facts || []).forEach((f, idx) => {
        const cat = f.category || "general";
        if (!cats[cat]) {
          const ang = Object.keys(cats).length * 1.45;
          cats[cat] = { id: `cat_${cat}`, label: cat.toUpperCase(), type: cat, x: cx + Math.cos(ang) * 110, y: cy + Math.sin(ang) * 90, vx: 0, vy: 0, r: 12 };
          nodes.push(cats[cat]);
          edges.push({ a: nodes[0], b: cats[cat], len: 115 });
        }
        const a2 = idx * 0.9;
        const n = { id: `f_${f.id}`, factId: f.id, label: f.content.slice(0, 16), full: f.content, type: cat, x: cats[cat].x + Math.cos(a2) * 65, y: cats[cat].y + Math.sin(a2) * 65, vx: 0, vy: 0, r: 7 };
        nodes.push(n);
        edges.push({ a: cats[cat], b: n, len: 70 });
      });
      this.nodes = nodes;
      this.edges = edges;
    }

    _bind() {
      const pos = (e) => {
        const rect = this.canvas.getBoundingClientRect();
        return { x: (e.clientX - rect.left) * (this.canvas.width / Math.max(1, rect.width)), y: (e.clientY - rect.top) * (this.canvas.height / Math.max(1, rect.height)) };
      };
      this.canvas.addEventListener("mousedown", (e) => {
        const p = pos(e);
        const hit = this.nodes.find((n) => Math.hypot(n.x - p.x, n.y - p.y) < n.r + 8);
        if (hit) {
          this.drag = hit;
          if (hit.factId && this.onSelect) this.onSelect(hit);
        }
      });
      this.canvas.addEventListener("mousemove", (e) => {
        const p = pos(e);
        if (this.drag && !this.drag.fixed) { this.drag.x = p.x; this.drag.y = p.y; this.drag.vx = 0; this.drag.vy = 0; }
        this.hover = this.nodes.find((n) => Math.hypot(n.x - p.x, n.y - p.y) < n.r + 8) || null;
      });
      window.addEventListener("mouseup", () => { this.drag = null; });
    }

    _step() {
      const w = this.canvas.width, h = this.canvas.height;
      const cx = w / 2, cy = h / 2;
      if (this.nodes.length && this.nodes[0].fixed) { this.nodes[0].x = cx; this.nodes[0].y = cy; }

      for (let i = 0; i < this.nodes.length; i++) {
        for (let j = i + 1; j < this.nodes.length; j++) {
          const a = this.nodes[i], b = this.nodes[j];
          const dx = b.x - a.x, dy = b.y - a.y;
          const d = Math.max(12, Math.hypot(dx, dy));
          const rep = 900 / (d * d);
          if (!a.fixed && a !== this.drag) { a.vx -= (dx / d) * rep; a.vy -= (dy / d) * rep; }
          if (!b.fixed && b !== this.drag) { b.vx += (dx / d) * rep; b.vy += (dy / d) * rep; }
        }
      }
      for (const e of this.edges) {
        const dx = e.b.x - e.a.x, dy = e.b.y - e.a.y;
        const d = Math.max(1, Math.hypot(dx, dy));
        const f = (d - e.len) * 0.015;
        if (!e.a.fixed && e.a !== this.drag) { e.a.vx += (dx / d) * f; e.a.vy += (dy / d) * f; }
        if (!e.b.fixed && e.b !== this.drag) { e.b.vx -= (dx / d) * f; e.b.vy -= (dy / d) * f; }
      }
      for (const n of this.nodes) {
        if (n.fixed || n === this.drag) continue;
        n.vx *= 0.86; n.vy *= 0.86;
        n.x = Math.max(24, Math.min(w - 24, n.x + n.vx));
        n.y = Math.max(24, Math.min(h - 24, n.y + n.vy));
      }
    }

    _loop() {
      const rect = this.canvas.getBoundingClientRect();
      if (rect.width > 10 && rect.height > 10) {
        if (Math.abs(this.canvas.width - rect.width) > 2 || Math.abs(this.canvas.height - rect.height) > 2) {
          this.canvas.width = rect.width; this.canvas.height = rect.height;
        }
        this._step();
        const ctx = this.ctx;
        ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
        for (const e of this.edges) {
          ctx.strokeStyle = "rgba(0, 229, 255, 0.22)";
          ctx.lineWidth = 1.2;
          ctx.beginPath(); ctx.moveTo(e.a.x, e.a.y); ctx.lineTo(e.b.x, e.b.y); ctx.stroke();
        }
        for (const n of this.nodes) {
          const col = CAT_COLORS[n.type] || "#38bdf8";
          ctx.beginPath(); ctx.arc(n.x, n.y, n.r + (this.hover === n ? 4 : 0), 0, Math.PI * 2);
          ctx.fillStyle = col;
          ctx.shadowColor = col; ctx.shadowBlur = this.hover === n ? 20 : 12;
          ctx.fill(); ctx.shadowBlur = 0;
          ctx.font = n.type === "hub" ? "bold 10px Consolas" : "11px 'Microsoft YaHei UI', sans-serif";
          ctx.fillStyle = "#e6f4ff";
          ctx.textAlign = "center";
          ctx.fillText(n.label, n.x, n.y + n.r + 14);
        }
      }
      requestAnimationFrame(this._loop);
    }
  }
  window.BrainGraph = BrainGraph;
})();
