import { useEffect, useState, type DragEvent as ReactDragEvent } from "react";
import { Link } from "react-router-dom";
import { api } from "../../shared/api/api";
import { can, useMe } from "../../shared/auth/auth";
import { humanize } from "../../shared/utils/format";
import type { Project, StaffTicket, Status } from "../../shared/api/types";
import { ErrorBanner, Spinner, useAsync } from "../../shared/components/ui";
import { Burndown, type BurnPoint } from "../components/Burndown";
import { TransitionDialog } from "./TicketPage";

const DRAG_MIME = "application/x-cslms-key";

interface BoardCol { name: string; statuses: Status[]; cards: StaffTicket[]; points: number }
interface Board { id: string; name: string; kind: "scrum" | "kanban"; project_id: string;
  sprint: { id: string; name: string; starts_on: string; ends_on: string; state: string } | null; columns: BoardCol[] }
interface Sprint { id: string; name: string; state: string; committed_points: string; done_points: string; items: number }

export function BoardPage() {
  const me = useMe();
  const projects = useAsync(() => api<Project[]>("/api/v1/projects"), []);
  const [projectId, setProjectId] = useState("");
  useEffect(() => {
    if (!projectId && projects.data?.length) setProjectId(projects.data[0].id);
  }, [projects.data, projectId]);

  const boards = useAsync(
    () => (projectId ? api<{ id: string; name: string; kind: string }[]>(`/api/v1/projects/${projectId}/boards`) : Promise.resolve([])),
    [projectId],
  );
  const sprints = useAsync(
    () => (projectId ? api<Sprint[]>(`/api/v1/projects/${projectId}/sprints`) : Promise.resolve([])), [projectId]);
  const [boardId, setBoardId] = useState("");
  const [sprintId, setSprintId] = useState("");
  useEffect(() => { setBoardId(boards.data?.[0]?.id ?? ""); }, [boards.data]);

  const board = useAsync(
    () => (boardId ? api<Board>(`/api/v1/boards/${boardId}${sprintId ? `?sprint_id=${sprintId}` : ""}`) : Promise.resolve(null)),
    [boardId, sprintId],
  );
  const activeSprint = board.data?.sprint?.id;
  const burn = useAsync(
    () => (activeSprint ? api<{ committed: number; series: BurnPoint[] }>(`/api/v1/sprints/${activeSprint}/burndown`) : Promise.resolve(null)),
    [activeSprint],
  );
  const velocity = useAsync(
    () => (projectId ? api<{ average: number; sprints: { sprint: string; completed: number }[] }>(`/api/v1/projects/${projectId}/velocity`) : Promise.resolve(null)),
    [projectId],
  );

  const b = board.data;
  const [drag, setDrag] = useState<StaffTicket | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const [move, setMove] = useState<{ ticket: StaffTicket; to: Status } | null>(null);
  const [error, setError] = useState<unknown>(null);

  function drop(col: BoardCol, e: ReactDragEvent) {
    e.preventDefault();
    setOver(null);
    // The key travels in the drag payload (state may not have re-rendered between dragstart and drop).
    const key = e.dataTransfer.getData(DRAG_MIME) || drag?.key;
    const dragged = b?.columns.flatMap((c) => c.cards).find((c) => c.key === key);
    if (!dragged || col.statuses.includes(dragged.status)) return;
    const drag_ = dragged;
    // Pick the first status of the target column that the FSM allows for this user.
    const to = col.statuses.find((s) => drag_.allowed_transitions.includes(s));
    if (!to) {
      setError(new Error(`${drag_.key} cannot move from ${humanize(drag_.status)} to “${col.name}” with your role.`));
      return;
    }
    setError(null);
    setMove({ ticket: drag_, to });
  }

  async function createDefaultBoard() {
    try {
      await api(`/api/v1/projects/${projectId}/boards`, { method: "POST" });
      boards.reload();
    } catch (e) {
      setError(e);
    }
  }

  if (projects.loading) return <main className="page"><Spinner /></main>;

  return (
    <main className="page">
      <div className="page-head">
        <h1>Delivery board</h1>
        <span className="spacer" />
        <label className="row small">Product
          <select value={projectId} onChange={(e) => { setProjectId(e.target.value); setSprintId(""); }} style={{ width: "auto" }}>
            {projects.data?.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </label>
        {(boards.data?.length ?? 0) > 1 && (
          <select aria-label="Board" value={boardId} onChange={(e) => setBoardId(e.target.value)} style={{ width: "auto" }}>
            {boards.data!.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
          </select>
        )}
        {b?.kind === "scrum" && (
          <select aria-label="Sprint" value={sprintId} onChange={(e) => setSprintId(e.target.value)} style={{ width: "auto" }}>
            <option value="">Active sprint</option>
            {sprints.data?.map((s) => <option key={s.id} value={s.id}>{s.name} ({s.state})</option>)}
          </select>
        )}
      </div>
      <ErrorBanner error={error ?? board.error} />
      {boards.data?.length === 0 && (
        <div className="card empty">
          <p>No board for this product yet.</p>
          {can(me, "dev.manage") && <button className="btn btn-primary" onClick={createDefaultBoard}>Create default board</button>}
        </div>
      )}
      {b && b.kind === "scrum" && !b.sprint && <div className="alert alert-info">No active sprint. Start one to see cards.</div>}
      {b && (
        <div className="board" role="list" aria-label="Board columns">
          {b.columns.map((col) => (
            <section key={col.name} role="listitem" aria-label={col.name}
                     className={`board-col ${over === col.name ? "drop" : ""}`}
                     onDragOver={(e) => { e.preventDefault(); setOver(col.name); }}
                     onDragLeave={() => setOver(null)} onDrop={(e) => drop(col, e)}>
              <h3><span>{col.name}</span><span className="muted small">{col.cards.length} · {col.points} pts</span></h3>
              {col.cards.map((c) => (
                <article key={c.id} className="board-card" draggable onDragEnd={() => setDrag(null)}
                         onDragStart={(e) => { e.dataTransfer.setData(DRAG_MIME, c.key); e.dataTransfer.effectAllowed = "move"; setDrag(c); }}>
                  <div className="row small">
                    <Link className="mono" to={`/tickets/${c.key}`}>{c.key}</Link>
                    <span className="badge">{humanize(c.type)}</span>
                    {c.story_points && <span className="badge">{Number(c.story_points)} pts</span>}
                  </div>
                  <div className="small">{c.title}</div>
                  <div className="small muted">{humanize(c.status)}</div>
                </article>
              ))}
            </section>
          ))}
        </div>
      )}
      <p className="small muted">Drag a card to another column — the move runs the normal guarded workflow transition.</p>

      <div className="grid-2" style={{ marginTop: "1rem" }}>
        <section className="card">
          {burn.data ? <Burndown series={burn.data.series} committed={burn.data.committed} />
                     : <p className="muted small">Burn-down appears when a sprint is active.</p>}
        </section>
        <section className="card stack" aria-labelledby="vel-h">
          <h2 id="vel-h">Velocity</h2>
          <div><div className="stat">{velocity.data?.average ?? 0}</div><div className="small muted">avg. points / completed sprint</div></div>
          {velocity.data?.sprints.length ? (
            <table className="list small">
              <thead><tr><th>Sprint</th><th>Completed</th></tr></thead>
              <tbody>{velocity.data.sprints.map((s) => <tr key={s.sprint}><td>{s.sprint}</td><td>{s.completed}</td></tr>)}</tbody>
            </table>
          ) : <p className="small muted">No completed sprints yet.</p>}
        </section>
      </div>

      {move && (
        <TransitionDialog ticket={move.ticket} target={move.to} orgId={me.organization_id}
                          onClose={() => setMove(null)} onDone={() => { setMove(null); board.reload(); burn.reload(); }} />
      )}
    </main>
  );
}
