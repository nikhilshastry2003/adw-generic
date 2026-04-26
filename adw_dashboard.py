"""ADW Dashboard — live monitoring UI for all agent workflow runs.

Standalone FastAPI server that watches the agents/ directory and serves
a real-time browser dashboard. Start once, monitor all workflow runs:

    python adws/adw_dashboard.py

Opens browser at http://127.0.0.1:9000. New runs appear automatically
as developers execute workflows that write state to agents/{adw_id}/.

Works for any workflow: delta implementations, feature branches,
bug fixes — any developer pre-push verification run.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import AsyncGenerator

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, PlainTextResponse, StreamingResponse

AGENTS_DIR = Path("agents")

app = FastAPI(title="ADW Dashboard")


# ─── API Routes ─────────────────────────────────────────────────────────────


@app.get("/", response_class=HTMLResponse)
async def index():
    """Serve the inline HTML dashboard."""
    return DASHBOARD_HTML


@app.get("/api/agents")
async def list_agents():
    """List all ADW runs discovered in agents/ directory."""
    agents = []
    if AGENTS_DIR.exists():
        for state_file in sorted(AGENTS_DIR.glob("*/adw_state.json")):
            try:
                data = json.loads(state_file.read_text(encoding="utf-8"))
                agents.append({
                    "adw_id": data.get("adw_id", state_file.parent.name),
                    "delta_id": data.get("delta_id", ""),
                    "branch_name": data.get("branch_name", ""),
                    "status": data.get("status", "unknown"),
                    "current_phase": data.get("current_phase", ""),
                    "phases_completed": data.get("phases_completed", []),
                })
            except (json.JSONDecodeError, OSError):
                pass
    return agents


@app.get("/api/state/{adw_id}")
async def get_state(adw_id: str):
    """Return current state JSON for a specific ADW run."""
    state_file = AGENTS_DIR / adw_id / "adw_state.json"
    if not state_file.exists():
        return {"error": "not found"}
    try:
        return json.loads(state_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"error": "read failed"}


@app.get("/api/log/{adw_id}", response_class=PlainTextResponse)
async def get_log(adw_id: str):
    """Return full execution log for a specific ADW run."""
    log_file = AGENTS_DIR / adw_id / "execution.log"
    if not log_file.exists():
        return ""
    try:
        return log_file.read_text(encoding="utf-8")
    except OSError:
        return ""


@app.get("/api/artifacts/{adw_id}")
async def list_artifacts(adw_id: str):
    """List artifact files for a specific ADW run."""
    agent_dir = AGENTS_DIR / adw_id
    if not agent_dir.exists():
        return []
    skip = {"adw_state.json", "execution.log"}
    artifacts = []
    for f in sorted(agent_dir.iterdir()):
        if f.is_file() and f.name not in skip:
            artifacts.append({
                "name": f.name,
                "size": f.stat().st_size,
            })
    return artifacts


@app.get("/api/events")
async def events():
    """SSE stream — polls agents/ every 2s, pushes changes."""

    async def generate() -> AsyncGenerator[str, None]:
        known_agents: dict[str, float] = {}  # adw_id -> last state mtime
        log_offsets: dict[str, int] = {}  # adw_id -> last log byte offset

        while True:
            if not AGENTS_DIR.exists():
                yield ": heartbeat\n\n"
                await asyncio.sleep(2)
                continue

            # Discover all agent runs
            current_agents: dict[str, float] = {}
            for state_file in AGENTS_DIR.glob("*/adw_state.json"):
                adw_id = state_file.parent.name
                try:
                    mtime = state_file.stat().st_mtime
                    current_agents[adw_id] = mtime
                except OSError:
                    continue

            # Detect new agents or state changes
            agents_changed = False
            for adw_id, mtime in current_agents.items():
                if adw_id not in known_agents:
                    # New agent discovered
                    agents_changed = True
                    known_agents[adw_id] = mtime
                    log_offsets[adw_id] = 0
                elif mtime > known_agents[adw_id]:
                    # State file updated
                    known_agents[adw_id] = mtime
                    try:
                        state_data = (AGENTS_DIR / adw_id / "adw_state.json").read_text(encoding="utf-8")
                        yield f"event: state\ndata: {json.dumps({'adw_id': adw_id, 'state': json.loads(state_data)})}\n\n"
                    except (OSError, json.JSONDecodeError):
                        pass

            # Push agent list if new agents appeared
            if agents_changed:
                agent_list = []
                for aid in sorted(current_agents.keys()):
                    state_path = AGENTS_DIR / aid / "adw_state.json"
                    try:
                        data = json.loads(state_path.read_text(encoding="utf-8"))
                        agent_list.append({
                            "adw_id": aid,
                            "delta_id": data.get("delta_id", ""),
                            "branch_name": data.get("branch_name", ""),
                            "status": data.get("status", "unknown"),
                            "current_phase": data.get("current_phase", ""),
                        })
                    except (OSError, json.JSONDecodeError):
                        agent_list.append({"adw_id": aid, "delta_id": "", "branch_name": "", "status": "unknown", "current_phase": ""})
                yield f"event: agents\ndata: {json.dumps(agent_list)}\n\n"

            # Check for new log lines per agent
            for adw_id in current_agents:
                log_file = AGENTS_DIR / adw_id / "execution.log"
                if not log_file.exists():
                    continue
                try:
                    size = log_file.stat().st_size
                    offset = log_offsets.get(adw_id, 0)
                    if size > offset:
                        with open(log_file, "r", encoding="utf-8") as f:
                            f.seek(offset)
                            new_lines = f.read()
                        log_offsets[adw_id] = size
                        if new_lines.strip():
                            yield f"event: log\ndata: {json.dumps({'adw_id': adw_id, 'lines': new_lines})}\n\n"
                except OSError:
                    pass

            yield ": heartbeat\n\n"
            await asyncio.sleep(2)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


# ─── Inline HTML Dashboard ─────────────────────────────────────────────────

DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>ADW Dashboard</title>
<style>
*{margin:0;padding:0;box-sizing:border-box}
:root{
  --bg:#0d1117;--bg2:#161b22;--bg3:#1c2333;--bg4:#21262d;
  --border:#30363d;--text:#e6edf3;--text2:#8b949e;--text3:#6e7681;
  --green:#3fb950;--yellow:#d29922;--red:#f85149;--blue:#58a6ff;
  --purple:#bc8cff;--orange:#d18616;--gray:#484f58;
  --green-bg:rgba(63,185,80,.1);--yellow-bg:rgba(210,153,34,.1);
  --red-bg:rgba(248,81,73,.1);--blue-bg:rgba(88,166,255,.1);
}
body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;background:var(--bg);color:var(--text);display:flex;flex-direction:column;height:100vh;overflow:hidden}

/* ── Top Bar ── */
.top-bar{display:flex;align-items:center;gap:16px;padding:12px 24px;background:var(--bg2);border-bottom:1px solid var(--border);flex-shrink:0}
.top-bar .logo{display:flex;align-items:center;gap:10px}
.top-bar .logo svg{width:22px;height:22px}
.top-bar .title{font-size:15px;font-weight:600;color:var(--text)}
.top-bar .subtitle{font-size:12px;color:var(--text2)}
.top-bar .conn{margin-left:auto;font-size:11px;padding:3px 10px;border-radius:12px;display:flex;align-items:center;gap:5px}
.conn .dot{width:7px;height:7px;border-radius:50%;display:inline-block}
.conn.live{background:var(--green-bg);color:var(--green)}
.conn.live .dot{background:var(--green);animation:blink 2s infinite}
.conn.dead{background:var(--red-bg);color:var(--red)}
.conn.dead .dot{background:var(--red)}
@keyframes blink{0%,100%{opacity:1}50%{opacity:.3}}

/* ── Main Layout ── */
.main{display:flex;flex:1;overflow:hidden}

/* ── Sidebar ── */
.sidebar{width:280px;background:var(--bg2);border-right:1px solid var(--border);display:flex;flex-direction:column;flex-shrink:0}
.sidebar-header{padding:14px 16px 10px;font-size:12px;font-weight:600;text-transform:uppercase;letter-spacing:1px;color:var(--text2);border-bottom:1px solid var(--border);display:flex;align-items:center;justify-content:space-between}
.sidebar-header .count{font-size:11px;background:var(--bg4);padding:1px 8px;border-radius:10px;font-weight:400}
.agent-list{flex:1;overflow-y:auto;padding:8px}
.agent-card{padding:12px;margin-bottom:6px;border-radius:8px;cursor:pointer;border:1px solid transparent;transition:all .15s}
.agent-card:hover{background:var(--bg3);border-color:var(--border)}
.agent-card.selected{background:var(--bg3);border-color:var(--blue);box-shadow:inset 3px 0 0 var(--blue)}
.agent-card .branch{font-size:13px;font-weight:600;color:var(--text);display:flex;align-items:center;gap:6px}
.agent-card .branch .icon{font-size:14px;opacity:.6}
.agent-card .meta{font-size:11px;color:var(--text2);margin-top:4px;display:flex;gap:8px;align-items:center}
.agent-card .meta .id{font-family:'Cascadia Code','Fira Code',Consolas,monospace;font-size:10px;background:var(--bg4);padding:1px 6px;border-radius:3px}
.agent-card .phase-text{font-size:11px;color:var(--text3);margin-top:4px}
.status-pill{display:inline-flex;align-items:center;gap:4px;font-size:10px;font-weight:500;padding:2px 8px;border-radius:10px}
.status-pill.running{background:var(--green-bg);color:var(--green)}
.status-pill.running::before{content:'';width:6px;height:6px;border-radius:50%;background:var(--green);animation:blink 1.5s infinite}
.status-pill.blocked{background:var(--red-bg);color:var(--red)}
.status-pill.ready_for_review,.status-pill.ready_for_pr{background:var(--blue-bg);color:var(--blue)}
.status-pill.unknown{background:rgba(72,79,88,.2);color:var(--gray)}
.empty-state{padding:32px 20px;color:var(--text3);font-size:13px;text-align:center;line-height:1.8}
.empty-state code{display:block;margin-top:12px;padding:8px 12px;background:var(--bg3);border-radius:6px;font-family:'Cascadia Code','Fira Code',Consolas,monospace;font-size:11px;color:var(--blue)}

/* ── Detail Panel ── */
.detail{flex:1;display:flex;flex-direction:column;overflow:hidden}
.detail-header{padding:16px 24px;background:var(--bg2);border-bottom:1px solid var(--border);flex-shrink:0}
.detail-header .dh-top{display:flex;align-items:center;gap:12px;margin-bottom:6px}
.detail-header .dh-branch{font-size:16px;font-weight:600}
.detail-header .dh-meta{display:flex;gap:16px;font-size:12px;color:var(--text2)}
.detail-header .dh-meta span{display:flex;align-items:center;gap:4px}
.detail-body{flex:1;display:flex;flex-direction:column;overflow:hidden}

/* ── Phase Pipeline ── */
.pipeline{padding:16px 24px;flex-shrink:0;border-bottom:1px solid var(--border)}
.pipeline-label{font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:1px;color:var(--text3);margin-bottom:10px}
.pipeline-track{display:flex;align-items:center;gap:4px}
.phase-node{display:flex;align-items:center;gap:4px}
.phase-dot{width:28px;height:28px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:11px;font-weight:600;border:2px solid var(--border);background:var(--bg);color:var(--text3);flex-shrink:0}
.phase-dot.completed{border-color:var(--green);background:var(--green-bg);color:var(--green)}
.phase-dot.running{border-color:var(--yellow);background:var(--yellow-bg);color:var(--yellow);animation:pulse 1.5s ease-in-out infinite}
.phase-dot.failed{border-color:var(--red);background:var(--red-bg);color:var(--red)}
.phase-label{font-size:10px;color:var(--text3);white-space:nowrap}
.phase-label.completed{color:var(--green)}
.phase-label.running{color:var(--yellow)}
.phase-label.failed{color:var(--red)}
.phase-connector{width:20px;height:2px;background:var(--border);flex-shrink:0}
.phase-connector.done{background:var(--green)}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.4}}

/* ── Log ── */
.log-section{flex:1;display:flex;flex-direction:column;overflow:hidden}
.section-bar{padding:8px 24px;font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:1px;color:var(--text3);flex-shrink:0;background:var(--bg2);border-bottom:1px solid var(--border);display:flex;align-items:center;gap:8px}
.log-output{flex:1;overflow-y:auto;padding:12px 24px;font-family:'Cascadia Code','Fira Code',Consolas,monospace;font-size:12px;line-height:1.8;white-space:pre-wrap;word-break:break-word}
.log-line{display:block;padding:1px 0}
.log-line.l-info{color:#7ee787}
.log-line.l-warn,.log-line.l-warning{color:var(--yellow)}
.log-line.l-error{color:var(--red)}

/* ── Artifacts ── */
.artifacts-section{border-top:1px solid var(--border);flex-shrink:0;max-height:100px;overflow-y:auto}
.artifact-list{display:flex;flex-wrap:wrap;gap:6px;padding:10px 24px}
.artifact-tag{font-size:11px;padding:4px 10px;background:var(--bg3);border:1px solid var(--border);border-radius:6px;color:var(--text2);font-family:'Cascadia Code','Fira Code',Consolas,monospace;display:flex;align-items:center;gap:4px}
.artifact-tag::before{content:'';width:5px;height:5px;border-radius:50%;background:var(--purple)}

/* ── No selection ── */
.no-selection{display:flex;flex-direction:column;align-items:center;justify-content:center;flex:1;color:var(--text3);gap:8px}
.no-selection .ns-icon{font-size:40px;opacity:.3}
.no-selection .ns-text{font-size:14px}
</style>
</head>
<body>

<div class="top-bar">
  <div class="logo">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M12 1v4M12 19v4M4.22 4.22l2.83 2.83M16.95 16.95l2.83 2.83M1 12h4M19 12h4M4.22 19.78l2.83-2.83M16.95 7.05l2.83-2.83"/></svg>
    <span class="title">ADW Dashboard</span>
  </div>
  <span class="subtitle">Agent Workflow Monitor</span>
  <span id="conn" class="conn live"><span class="dot"></span> Live</span>
</div>

<div class="main">
  <div class="sidebar">
    <div class="sidebar-header">
      Workflows <span class="count" id="agent-count">0</span>
    </div>
    <div class="agent-list" id="agent-list">
      <div class="empty-state" id="empty-state">
        No active workflows.<br>
        Run a workflow to see it here:
        <code>python adws/adw_delta.py &lt;id&gt;</code>
      </div>
    </div>
  </div>

  <div class="detail" id="detail">
    <div class="no-selection" id="no-selection">
      <div class="ns-icon">&#9881;</div>
      <div class="ns-text">Select a workflow from the sidebar</div>
    </div>
  </div>
</div>

<script>
// ── State ──
let agents = [];
let selectedId = null;
let logBuffers = {};
let stateCache = {};
let artifactCache = {};

const PHASES = [
  {key:'setup',             label:'Setup',        icon:'1'},
  {key:'implement',         label:'Implement',    icon:'2'},
  {key:'implement_verify',  label:'Ind. Verify',  icon:'✓'},
  {key:'verify',            label:'Verify',       icon:'3'},
  {key:'run_app',           label:'Run App',      icon:'4'},
  {key:'ui_validate',       label:'UI Check',     icon:'5'},
  {key:'acceptance',        label:'Acceptance',    icon:'6'},
  {key:'walkthrough',       label:'Walkthrough',   icon:'7'},
  {key:'self_improve',      label:'Self-Improve',  icon:'★'},
  {key:'handoff',           label:'Handoff',       icon:'8'},
];

// ── Initial load ──
fetch('/api/agents').then(r=>r.json()).then(data=>{
  if(data.length){
    data.forEach(a=>{
      stateCache[a.adw_id] = a;
      logBuffers[a.adw_id] = '';
    });
    agents = data.map(a=>a.adw_id);
    renderSidebar();
    selectAgent(agents[agents.length-1]); // select most recent
    agents.forEach(loadAgentData);
  }
});

function loadAgentData(aid){
  fetch('/api/state/'+aid).then(r=>r.json()).then(s=>{
    stateCache[aid]=s;
    if(aid===selectedId){renderDetail();renderSidebar();}
  });
  fetch('/api/log/'+aid).then(r=>r.text()).then(t=>{
    logBuffers[aid]=t;
    if(aid===selectedId) renderDetail();
  });
  fetch('/api/artifacts/'+aid).then(r=>r.json()).then(a=>{
    artifactCache[aid]=a;
    if(aid===selectedId) renderDetail();
  });
}

// ── SSE ──
const evtSource = new EventSource('/api/events');

evtSource.addEventListener('agents', e=>{
  const list = JSON.parse(e.data);
  list.forEach(a=>{
    stateCache[a.adw_id] = {...(stateCache[a.adw_id]||{}), ...a};
    if(!agents.includes(a.adw_id)){
      agents.push(a.adw_id);
      logBuffers[a.adw_id] = '';
      loadAgentData(a.adw_id);
    }
  });
  renderSidebar();
  if(!selectedId && agents.length) selectAgent(agents[agents.length-1]);
});

evtSource.addEventListener('state', e=>{
  const {adw_id, state} = JSON.parse(e.data);
  stateCache[adw_id] = state;
  renderSidebar();
  if(adw_id === selectedId) renderDetail();
  fetch('/api/artifacts/'+adw_id).then(r=>r.json()).then(a=>{
    artifactCache[adw_id]=a;
    if(adw_id===selectedId) renderArtifacts();
  });
});

evtSource.addEventListener('log', e=>{
  const {adw_id, lines} = JSON.parse(e.data);
  logBuffers[adw_id] = (logBuffers[adw_id]||'') + lines;
  if(adw_id === selectedId) appendLog(lines);
});

evtSource.onerror = ()=>{
  const el=document.getElementById('conn');
  el.className='conn dead';
  el.innerHTML='<span class="dot"></span> Disconnected';
};
evtSource.onopen = ()=>{
  const el=document.getElementById('conn');
  el.className='conn live';
  el.innerHTML='<span class="dot"></span> Live';
};

// ── Sidebar ──
function renderSidebar(){
  const el = document.getElementById('agent-list');
  const empty = document.getElementById('empty-state');
  document.getElementById('agent-count').textContent = agents.length;
  if(!agents.length){ empty.style.display='block'; return; }
  empty.style.display='none';

  let html = '';
  // Show newest first
  [...agents].reverse().forEach(aid=>{
    const s = stateCache[aid]||{};
    const cls = aid===selectedId?'agent-card selected':'agent-card';
    const statusLabel = (s.status||'unknown').replace(/_/g,' ');
    const statusCls = s.status||'unknown';
    const branch = s.branch_name || s.delta_id || aid;
    const deltaLabel = s.delta_id ? s.delta_id : '';
    const phaseLabel = s.current_phase ? s.current_phase.replace(/_/g,' ') : '';
    html += `<div class="${cls}" onclick="selectAgent('${aid}')">
      <div class="branch"><span class="icon">&#9741;</span> ${esc(branch)}</div>
      <div class="meta">
        <span class="id">${aid}</span>
        ${deltaLabel ? '<span>'+esc(deltaLabel)+'</span>' : ''}
        <span class="status-pill ${statusCls}">${statusLabel}</span>
      </div>
      ${phaseLabel ? '<div class="phase-text">'+esc(phaseLabel)+'</div>' : ''}
    </div>`;
  });
  el.innerHTML = html;
}

function selectAgent(adw_id){
  selectedId = adw_id;
  renderSidebar();
  renderDetail();
}

// ── Detail ──
function renderDetail(){
  const el = document.getElementById('detail');
  if(!selectedId){
    el.innerHTML = '<div class="no-selection"><div class="ns-icon">&#9881;</div><div class="ns-text">Select a workflow from the sidebar</div></div>';
    return;
  }

  const s = stateCache[selectedId]||{};
  const log = logBuffers[selectedId]||'';
  const arts = artifactCache[selectedId]||[];

  const branch = s.branch_name || s.delta_id || selectedId;
  const statusLabel = (s.status||'...').replace(/_/g,' ');

  // Pipeline nodes
  let pipeHtml = '';
  PHASES.forEach((p,i)=>{
    const st = getPhaseStatus(p.key, s);
    const connectorDone = (st==='completed') ? 'done' : '';
    if(i > 0) pipeHtml += `<div class="phase-connector ${connectorDone}"></div>`;
    pipeHtml += `<div class="phase-node"><div>
      <div class="phase-dot ${st}">${st==='completed'?'&#10003;':p.icon}</div>
      <div class="phase-label ${st}">${p.label}</div>
    </div></div>`;
  });

  const logHtml = formatLog(log);
  const artsHtml = arts.map(a=>`<span class="artifact-tag">${esc(a.name)}</span>`).join('');

  el.innerHTML = `
    <div class="detail-header">
      <div class="dh-top">
        <span class="dh-branch">${esc(branch)}</span>
        <span class="status-pill ${s.status||'unknown'}">${statusLabel}</span>
      </div>
      <div class="dh-meta">
        <span>ID: <strong>${selectedId}</strong></span>
        ${s.delta_id ? '<span>Delta: <strong>'+esc(s.delta_id)+'</strong></span>' : ''}
        <span>Model: ${esc(s.model_set||'base')}</span>
        ${s.worktree_path ? '<span>Worktree: '+esc(s.worktree_path)+'</span>' : ''}
      </div>
    </div>
    <div class="detail-body">
      <div class="pipeline">
        <div class="pipeline-label">Phase Pipeline</div>
        <div class="pipeline-track">${pipeHtml}</div>
      </div>
      <div class="log-section">
        <div class="section-bar">Execution Log</div>
        <div class="log-output" id="log-output">${logHtml}</div>
      </div>
      ${arts.length ? '<div class="artifacts-section"><div class="section-bar">Artifacts</div><div class="artifact-list" id="artifact-list">'+artsHtml+'</div></div>' : ''}
    </div>`;

  const logEl = document.getElementById('log-output');
  if(logEl) logEl.scrollTop = logEl.scrollHeight;
}

function renderArtifacts(){
  const el = document.getElementById('artifact-list');
  if(!el) return renderDetail();
  const arts = artifactCache[selectedId]||[];
  el.innerHTML = arts.map(a=>`<span class="artifact-tag">${esc(a.name)}</span>`).join('');
}

function appendLog(newLines){
  const logEl = document.getElementById('log-output');
  if(!logEl) return renderDetail();
  logEl.insertAdjacentHTML('beforeend', formatLog(newLines));
  logEl.scrollTop = logEl.scrollHeight;
}

// ── Phase status ──
function getPhaseStatus(phaseKey, state){
  const completed = state.phases_completed || [];
  if(completed.includes(phaseKey)) return 'completed';
  if(completed.includes(phaseKey+'_blocked') || completed.includes(phaseKey+'_failed')) return 'failed';
  const cur = state.current_phase || '';
  if(cur === phaseKey) return 'running';
  if(cur === phaseKey+'_blocked' || cur === phaseKey+'_failed') return 'failed';
  return 'pending';
}

// ── Log formatting ──
function formatLog(text){
  if(!text) return '';
  return text.split('\n').filter(l=>l.trim()).map(line=>{
    let cls = '';
    const lower = line.toLowerCase();
    if(lower.includes('error')) cls = 'l-error';
    else if(lower.includes('warn')) cls = 'l-warn';
    else if(lower.includes('info')) cls = 'l-info';
    return `<span class="log-line ${cls}">${esc(line)}</span>`;
  }).join('');
}

function esc(s){
  if(!s) return '';
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}
</script>
</body>
</html>"""


# ─── Standalone Entry Point ────────────────────────────────────────────────


if __name__ == "__main__":
    import sys
    import threading
    import time
    import webbrowser

    import uvicorn

    port = 9000
    print(f"  ADW Dashboard starting on http://127.0.0.1:{port}")

    # Open browser after server binds
    threading.Thread(
        target=lambda: (time.sleep(0.8), webbrowser.open(f"http://127.0.0.1:{port}")),
        daemon=True,
    ).start()

    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
