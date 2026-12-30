import { useState, type FocusEvent, type MouseEvent, type ReactNode } from "react";

/* ------------------------------------------------------------------ tooltip */

interface Tip { x: number; y: number; body: ReactNode }

export function useTip() {
  const [tip, setTip] = useState<Tip | null>(null);
  // Same details on keyboard focus as on hover.
  const show = (body: ReactNode) => ({
    tabIndex: 0,
    onMouseMove: (e: MouseEvent) => setTip({ x: e.clientX, y: e.clientY, body }),
    onMouseLeave: () => setTip(null),
    onFocus: (e: FocusEvent) => {
      const box = e.currentTarget.getBoundingClientRect();
      setTip({ x: box.left + box.width / 2, y: box.bottom - 8, body });
    },
    onBlur: () => setTip(null),
  });
  const node = tip && (
    <div className="tip" role="tooltip" style={{ left: Math.max(8, Math.min(tip.x + 14, window.innerWidth - 240)), top: Math.min(tip.y + 14, window.innerHeight - 110) }}>{tip.body}</div>
  );
  return { show, node };
}

/* ------------------------------------------------------------------ cards */

export function Card({ title, note, table, children, wide }: { title: string; note?: ReactNode; table?: ReactNode; children: ReactNode; wide?: boolean }) {
  const [asTable, setAsTable] = useState(false);
  return (
    <section className={`card ${wide ? "wide" : ""}`}>
      <header>
        <div>
          <h3>{title}</h3>
          {note && <p className="muted">{note}</p>}
        </div>
        {table && (
          <button className="ghost" onClick={() => setAsTable((v) => !v)} aria-pressed={asTable}>{asTable ? "Chart" : "Table"}</button>
        )}
      </header>
      {asTable && table ? table : children}
    </section>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="empty">{children}</p>;
}

export function DataTable({ head, rows }: { head: string[]; rows: (string | number)[][] }) {
  return (
    <div className="table-wrap">
      <table className="data">
        <thead><tr>{head.map((h) => <th key={h}>{h}</th>)}</tr></thead>
        <tbody>{rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody>
      </table>
    </div>
  );
}

export function Tile({ label, value, sub }: { label: string; value: string; sub: string }) {
  return (
    <div className="tile">
      <span className="tile-label">{label}</span>
      <strong>{value}</strong>
      <span className="tile-sub">{sub}</span>
    </div>
  );
}
