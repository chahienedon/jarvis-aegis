"""ECC Plan Canvas → JARVIS Console Integration.

Embeds ECC's browser-based Plan Canvas into the JARVIS web console
for visual plan review and approval.
"""

from __future__ import annotations

import json
import logging
import socket
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.config import Config

logger = logging.getLogger("aegis.ecc_plan_canvas")

def find_free_port(start: int = 8766, end: int = 8800) -> int:
    """Find a free TCP port in the given range."""
    for port in range(start, end):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    # Fallback: let OS assign
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

# --------------------------------------------------------------------------- #
# Data Classes
# --------------------------------------------------------------------------- #

@dataclass
class PlanCanvasSession:
    """Active Plan Canvas session."""
    session_id: str
    plan_file: Path
    canvas_port: int
    process: Optional[subprocess.Popen] = None
    started_at: float = 0
    status: str = "starting"  # starting, running, stopped, error


# --------------------------------------------------------------------------- #
# Plan Canvas Manager
# --------------------------------------------------------------------------- #

class ECCPlanCanvas:
    """Manages ECC Plan Canvas subprocess and JARVIS integration."""
    
    def __init__(self, bridge):
        self.bridge = bridge
        self.config = bridge.config
        self.ecc_config = bridge.ecc_config
        self.aegis_root = self.config.base_dir
        
        # ECC Plan Canvas script
        self.plan_canvas_script = self.ecc_config.scripts_dir / "plan-canvas.js"
        self.ecc_root = self.ecc_config.ecc_root
        
        # Active sessions
        self._sessions: Dict[str, PlanCanvasSession] = {}
    
    def launch(self, port: Optional[int] = None) -> Dict[str, Any]:
        """Launch Plan Canvas server with automatic port allocation."""
        if not self.plan_canvas_script.exists():
            return {
                "success": False,
                "error": f"Plan Canvas script not found: {self.plan_canvas_script}",
            }
        
        # Use dynamic port allocation if not specified
        if port is None:
            port = find_free_port(8766, 8800)
        
        session_id = f"canvas_{int(time.time())}"
        
        try:
            # Set up environment
            env = {
                **os.environ,
                "ECC_ROOT": str(self.ecc_root),
                "AEGIS_ROOT": str(self.aegis_root),
                "PLAN_CANVAS_PORT": str(port),
            }
            
            # Start subprocess
            proc = subprocess.Popen(
                ["node", str(self.plan_canvas_script)],
                cwd=str(self.ecc_root),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            
            # Wait a bit for server to start
            time.sleep(1.5)
            
            if proc.poll() is not None:
                stdout, stderr = proc.communicate()
                return {
                    "success": False,
                    "error": f"Plan Canvas failed to start: {stderr[:500]}",
                }
            
            session = PlanCanvasSession(
                session_id=session_id,
                plan_file=Path(""),  # No specific plan yet
                canvas_port=port,
                process=proc,
                started_at=time.time(),
                status="running",
            )
            
            self._sessions[session_id] = session
            
            logger.info("Plan Canvas launched on port %d (session: %s)", port, session_id)
            
            return {
                "success": True,
                "session_id": session_id,
                "url": f"http://localhost:{port}",
                "port": port,
            }
            
        except Exception as e:
            logger.error("Failed to launch Plan Canvas: %s", e)
            return {"success": False, "error": str(e)}
    
    def stop(self, session_id: str) -> Dict[str, Any]:
        """Stop a Plan Canvas session."""
        session = self._sessions.get(session_id)
        if not session:
            return {"success": False, "error": f"Session not found: {session_id}"}
        
        try:
            if session.process:
                session.process.terminate()
                session.process.wait(timeout=5)
            session.status = "stopped"
            del self._sessions[session_id]
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def load_plan(self, session_id: str, plan_path: str) -> Dict[str, Any]:
        """Load a plan file into the canvas."""
        session = self._sessions.get(session_id)
        if not session:
            return {"success": False, "error": "Session not found"}
        
        plan_file = Path(plan_path)
        if not plan_file.exists():
            return {"success": False, "error": f"Plan file not found: {plan_path}"}
        
        session.plan_file = plan_file
        
        # Plan Canvas watches for file changes, so just update the file
        # The canvas will auto-reload
        return {
            "success": True,
            "plan_file": str(plan_file),
            "message": "Plan loaded, canvas will auto-refresh",
        }
    
    def create_plan(self, session_id: str, task: str) -> Dict[str, Any]:
        """Create a new plan via the canvas."""
        session = self._sessions.get(session_id)
        if not session:
            return {"success": False, "error": "Session not found"}
        
        # Create plan via AEGIS plan mode
        from core.plan_mode import PlanMode
        pm = PlanMode(self.config.base_dir)
        
        import asyncio
        try:
            plan = asyncio.run(pm.create_plan(task, self.bridge.brain))
            session.plan_file = Path(plan.plan_file)
            return {
                "success": True,
                "plan_file": plan.plan_file,
                "summary": plan.summary,
            }
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def get_status(self) -> Dict[str, Any]:
        """Get status of all canvas sessions."""
        return {
            "sessions": {
                sid: {
                    "session_id": s.session_id,
                    "port": s.canvas_port,
                    "status": s.status,
                    "plan_file": str(s.plan_file) if s.plan_file else None,
                    "uptime": time.time() - s.started_at,
                }
                for sid, s in self._sessions.items()
            }
        }


# --------------------------------------------------------------------------- #
# JARVIS Console Integration (HTML/JS)
# --------------------------------------------------------------------------- #

PLAN_CANVAS_HTML = '''
<!-- ECC Plan Canvas Integration for JARVIS -->
<div id="ecc-plan-canvas-panel" style="display:none; height:100%; display:flex; flex-direction:column;">
  <div style="padding:12px 16px; border-bottom:1px solid var(--line2); background:var(--ink1);">
    <div style="display:flex; align-items:center; gap:12px; flex-wrap:wrap;">
      <h3 style="margin:0; color:var(--t0); font-size:14px;">📋 ECC Plan Canvas</h3>
      <input id="ecc-plan-task" type="text" placeholder="Describe the feature/task to plan..." 
             style="flex:1; min-width:200px; padding:6px 10px; background:var(--ink0); border:1px solid var(--line2); border-radius:6px; color:var(--t0); font-size:12px;">
      <button id="ecc-plan-create" class="btn" style="font-size:12px; padding:6px 12px;">Create Plan</button>
      <button id="ecc-plan-launch" class="btn" style="font-size:12px; padding:6px 12px;">Launch Canvas</button>
      <span id="ecc-plan-status" style="font-size:11px; color:var(--t5);"></span>
    </div>
  </div>
  
  <div style="flex:1; position:relative; background:var(--ink0);">
    <iframe id="ecc-plan-iframe" 
            style="width:100%; height:100%; border:none; display:none;"
            sandbox="allow-scripts allow-same-origin allow-forms allow-popups">
    </iframe>
    <div id="ecc-plan-placeholder" style="display:flex; align-items:center; justify-content:center; height:100%; color:var(--t5); font-size:13px;">
      Click "Launch Canvas" to start the Plan Canvas server, then "Create Plan" to generate a plan.
    </div>
  </div>
</div>

<script>
(() => {
  let canvasPort = 8766;
  let canvasSession = null;
  
  const panel = document.getElementById('ecc-plan-canvas-panel');
  const iframe = document.getElementById('ecc-plan-iframe');
  const placeholder = document.getElementById('ecc-plan-placeholder');
  const statusEl = document.getElementById('ecc-plan-status');
  const taskInput = document.getElementById('ecc-plan-task');
  const createBtn = document.getElementById('ecc-plan-create');
  const launchBtn = document.getElementById('ecc-plan-launch');
  
  // Register panel with JARVIS view system
  if (window.jarvisRegisterView) {
    window.jarvisRegisterView('ecc-plan-canvas', 'Plan Canvas', '📋', panel);
  }
  
  async function api(path, opts = {}) {
    const res = await fetch(path, {
      method: opts.method || 'GET',
      headers: {'Content-Type': 'application/json', ...(opts.headers || {})},
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  }
  
  function setStatus(msg, isError = false) {
    statusEl.textContent = msg;
    statusEl.style.color = isError ? 'var(--red)' : 'var(--amber)';
  }
  
  launchBtn.onclick = async () => {
    setStatus('Starting Plan Canvas...');
    launchBtn.disabled = true;
    try {
      const res = await api('/api/ecc/plan-canvas/launch', {method: 'POST', body: JSON.stringify({port: canvasPort})});
      if (res.success) {
        canvasSession = res.session_id;
        iframe.src = res.url;
        iframe.style.display = 'block';
        placeholder.style.display = 'none';
        setStatus(`Canvas running on port ${res.port}`);
      } else {
        setStatus(`Failed: ${res.error}`, true);
      }
    } catch (e) {
      setStatus(`Error: ${e.message}`, true);
    } finally {
      launchBtn.disabled = false;
    }
  };
  
  createBtn.onclick = async () => {
    const task = taskInput.value.trim();
    if (!task) { setStatus('Enter a task description', true); return; }
    if (!canvasSession) { setStatus('Launch canvas first', true); return; }
    
    setStatus('Creating plan...');
    createBtn.disabled = true;
    try {
      const res = await api('/api/ecc/plan-canvas/create', {
        method: 'POST',
        body: JSON.stringify({session_id: canvasSession, task})
      });
      if (res.success) {
        setStatus('Plan created: ' + res.plan_file);
        // Reload iframe to show new plan
        iframe.src = iframe.src;
      } else {
        setStatus(`Failed: ${res.error}`, true);
      }
    } catch (e) {
      setStatus(`Error: ${e.message}`, true);
    } finally {
      createBtn.disabled = false;
    }
  };
  
  // Enter key in task input
  taskInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') createBtn.click();
  });
  
  // Auto-adjust iframe height
  window.addEventListener('resize', () => {
    iframe.style.height = '100%';
  });
})();
</script>
'''

# --------------------------------------------------------------------------- #
# API Endpoints (to be registered in server.py)
# --------------------------------------------------------------------------- #

def register_plan_canvas_routes(server, bridge):
    """Register Plan Canvas API routes."""
    from core.ecc_bridge import create_ecc_bridge
    
    @server.route("/api/ecc/plan-canvas/launch", methods=["POST"])
    async def launch_canvas(request):
        body = await request.json() if request.body else {}
        port = body.get("port", 8766)
        canvas = bridge.plan_canvas
        return canvas.launch(port)
    
    @server.route("/api/ecc/plan-canvas/stop", methods=["POST"])
    async def stop_canvas(request):
        body = await request.json()
        session_id = body.get("session_id")
        canvas = bridge.plan_canvas
        return canvas.stop(session_id)
    
    @server.route("/api/ecc/plan-canvas/create", methods=["POST"])
    async def create_plan(request):
        body = await request.json()
        session_id = body.get("session_id")
        task = body.get("task")
        canvas = bridge.plan_canvas
        return canvas.create_plan(session_id, task)
    
    @server.route("/api/ecc/plan-canvas/status", methods=["GET"])
    async def canvas_status(request):
        canvas = bridge.plan_canvas
        return canvas.get_status()
    
    @server.route("/api/ecc/plan-canvas/load", methods=["POST"])
    async def load_plan(request):
        body = await request.json()
        session_id = body.get("session_id")
        plan_path = body.get("plan_path")
        canvas = bridge.plan_canvas
        return canvas.load_plan(session_id, plan_path)


# --------------------------------------------------------------------------- #
# Imports
# --------------------------------------------------------------------------- #

import os
import time