"""ECC Control Pane → JARVIS Console Integration.

Embeds ECC's operator dashboard into JARVIS for unified monitoring.
"""

from __future__ import annotations

import json
import logging
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.config import Config

logger = logging.getLogger("aegis.ecc_control_pane")

def find_free_port(start: int = 8767, end: int = 8800) -> int:
    """Find a free TCP port in the given range."""
    for port in range(start, end):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

# --------------------------------------------------------------------------- #
# Data Classes
# --------------------------------------------------------------------------- #

@dataclass
class ControlPaneSession:
    """Active Control Pane session."""
    session_id: str
    port: int
    process: Optional[subprocess.Popen] = None
    started_at: float = 0
    status: str = "starting"


# --------------------------------------------------------------------------- #
# Control Pane Manager
# --------------------------------------------------------------------------- #

class ECCControlPane:
    """Manages ECC Control Pane subprocess and JARVIS integration."""
    
    def __init__(self, bridge):
        self.bridge = bridge
        self.config = bridge.config
        self.ecc_config = bridge.ecc_config
        self.aegis_root = self.config.base_dir
        
        # ECC Control Pane script
        self.control_pane_script = self.ecc_config.scripts_dir / "control-pane.js"
        self.ecc_root = self.ecc_config.ecc_root
        
        # Active sessions
        self._sessions: Dict[str, ControlPaneSession] = {}
    
    def launch(self, port: Optional[int] = None) -> Dict[str, Any]:
        """Launch Control Pane server with automatic port allocation."""
        if not self.control_pane_script.exists():
            return {
                "success": False,
                "error": f"Control Pane script not found: {self.control_pane_script}",
            }
        
        # Use dynamic port allocation if not specified
        if port is None:
            port = find_free_port(8767, 8800)
        
        session_id = f"control_{int(time.time())}"
        
        try:
            env = {
                **os.environ,
                "ECC_ROOT": str(self.ecc_root),
                "AEGIS_ROOT": str(self.aegis_root),
                "CONTROL_PANE_PORT": str(port),
            }
            
            proc = subprocess.Popen(
                ["node", str(self.control_pane_script)],
                cwd=str(self.ecc_root),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            
            time.sleep(1.5)
            
            if proc.poll() is not None:
                stdout, stderr = proc.communicate()
                return {
                    "success": False,
                    "error": f"Control Pane failed to start: {stderr[:500]}",
                }
            
            session = ControlPaneSession(
                session_id=session_id,
                port=port,
                process=proc,
                started_at=time.time(),
                status="running",
            )
            
            self._sessions[session_id] = session
            
            logger.info("Control Pane launched on port %d (session: %s)", port, session_id)
            
            return {
                "success": True,
                "session_id": session_id,
                "url": f"http://localhost:{port}",
                "port": port,
            }
            
        except Exception as e:
            logger.error("Failed to launch Control Pane: %s", e)
            return {"success": False, "error": str(e)}
    
    def stop(self, session_id: str) -> Dict[str, Any]:
        """Stop a Control Pane session."""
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
    
    def get_status(self) -> Dict[str, Any]:
        """Get status of all control pane sessions."""
        return {
            "sessions": {
                sid: {
                    "session_id": s.session_id,
                    "port": s.port,
                    "status": s.status,
                    "uptime": time.time() - s.started_at,
                }
                for sid, s in self._sessions.items()
            }
        }


# --------------------------------------------------------------------------- #
# JARVIS Console Integration
# --------------------------------------------------------------------------- #

CONTROL_PANE_HTML = '''
<!-- ECC Control Pane Integration for JARVIS -->
<div id="ecc-control-pane-panel" style="display:none; height:100%; display:flex; flex-direction:column;">
  <div style="padding:12px 16px; border-bottom:1px solid var(--line2); background:var(--ink1);">
    <div style="display:flex; align-items:center; gap:12px; flex-wrap:wrap;">
      <h3 style="margin:0; color:var(--t0); font-size:14px;">🎛️ ECC Control Pane</h3>
      <button id="ecc-control-launch" class="btn" style="font-size:12px; padding:6px 12px;">Launch Dashboard</button>
      <span id="ecc-control-status" style="font-size:11px; color:var(--t5);"></span>
    </div>
  </div>
  
  <div style="flex:1; position:relative; background:var(--ink0);">
    <iframe id="ecc-control-iframe" 
            style="width:100%; height:100%; border:none; display:none;"
            sandbox="allow-scripts allow-same-origin allow-forms allow-popups">
    </iframe>
    <div id="ecc-control-placeholder" style="display:flex; flex-direction:column; align-items:center; justify-content:center; height:100%; color:var(--t5); font-size:13px; gap:12px;">
      <div>🎛️</div>
      <div>Click "Launch Dashboard" to start the ECC Control Pane</div>
      <div style="font-size:11px; opacity:0.7;">Provides operator dashboard for sessions, skills, work items, and harness health</div>
    </div>
  </div>
</div>

<script>
(() => {
  let controlPort = 8767;
  let controlSession = null;
  
  const panel = document.getElementById('ecc-control-pane-panel');
  const iframe = document.getElementById('ecc-control-iframe');
  const placeholder = document.getElementById('ecc-control-placeholder');
  const statusEl = document.getElementById('ecc-control-status');
  const launchBtn = document.getElementById('ecc-control-launch');
  
  if (window.jarvisRegisterView) {
    window.jarvisRegisterView('ecc-control-pane', 'Control Pane', '🎛️', panel);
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
    setStatus('Starting Control Pane...');
    launchBtn.disabled = true;
    try {
      const res = await api('/api/ecc/control-pane/launch', {method: 'POST', body: JSON.stringify({port: controlPort})});
      if (res.success) {
        controlSession = res.session_id;
        iframe.src = res.url;
        iframe.style.display = 'block';
        placeholder.style.display = 'none';
        setStatus(`Dashboard running on port ${res.port}`);
      } else {
        setStatus(`Failed: ${res.error}`, true);
      }
    } catch (e) {
      setStatus(`Error: ${e.message}`, true);
    } finally {
      launchBtn.disabled = false;
    }
  };
  
  window.addEventListener('resize', () => {
    iframe.style.height = '100%';
  });
})();
</script>
'''

# --------------------------------------------------------------------------- #
# API Endpoints
# --------------------------------------------------------------------------- #

def register_control_pane_routes(server, bridge):
    """Register Control Pane API routes."""
    
    @server.route("/api/ecc/control-pane/launch", methods=["POST"])
    async def launch_control(request):
        body = await request.json() if request.body else {}
        port = body.get("port", 8767)
        pane = bridge.control_pane
        return pane.launch(port)
    
    @server.route("/api/ecc/control-pane/stop", methods=["POST"])
    async def stop_control(request):
        body = await request.json()
        session_id = body.get("session_id")
        pane = bridge.control_pane
        return pane.stop(session_id)
    
    @server.route("/api/ecc/control-pane/status", methods=["GET"])
    async def control_status(request):
        pane = bridge.control_pane
        return pane.get_status()


# --------------------------------------------------------------------------- #
# Imports
# --------------------------------------------------------------------------- #

import os
import time