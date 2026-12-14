import re
from pathlib import Path

html_path = Path(r"d:\Jarvis\aegis\console\index.html")
content = html_path.read_text("utf-8")

# 1. Update loadVitals
loadVitals_pattern = r"async function loadVitals\(\)\{([\s\S]*?)catch\(e\)\{\}\n\}"
new_loadVitals = """async function loadVitals(){
  try{
    const v = await getJSON('/api/vitals');
    const cpu = v.cpu_percent;
    $('#cpu-v').textContent = cpu==null ? 'n/a' : cpu.toFixed(0)+'%';
    $('#cpu-b').style.width = clampPct(cpu)+'%';
    $('#mem-v').textContent = (v.mem_used_human && v.mem_total_human) ? `${v.mem_used_human} / ${v.mem_total_human}` : (v.mem_percent!=null? v.mem_percent+'%':'n/a');
    $('#mem-b').style.width = clampPct(v.mem_percent)+'%';
    const dz = (v.disks||[]).map(d=>{
      const pct = clampPct(d.percent), green = pct < 40;
      return `<div class="vital"><div class="vh"><span class="vn">Disk ${esc(d.device)}</span><span class="vv">${d.percent==null?'n/a':d.percent.toFixed?d.percent.toFixed(1)+'%':d.percent+'%'}</span></div>
        <div class="track"><div class="fill ${green?'green':''}" style="width:${pct}%"></div></div></div>`;
    }).join('');
    $('#disks').innerHTML = dz;
    
    const monitorHtml = `
      <div class="status-card">
        <div class="model">CPU Usage</div>
        <div class="vv" style="font-size:24px;margin-top:10px">${cpu==null ? 'n/a' : cpu.toFixed(1)+'%'}</div>
        <div class="ep" style="margin-top:5px">Cores: ${v.cores || '?'}</div>
      </div>
      <div class="status-card">
        <div class="model">Memory Usage</div>
        <div class="vv" style="font-size:24px;margin-top:10px">${v.mem_percent!=null? v.mem_percent.toFixed(1)+'%':'n/a'}</div>
        <div class="ep" style="margin-top:5px">${v.mem_used_human || ''} / ${v.mem_total_human || ''}</div>
      </div>
      ${(v.disks||[]).map(d => `
        <div class="status-card">
          <div class="model">Disk ${esc(d.device)}</div>
          <div class="vv" style="font-size:24px;margin-top:10px">${d.percent==null?'n/a':d.percent.toFixed(1)+'%'}</div>
          <div class="ep" style="margin-top:5px">${d.free_human || ''} free of ${d.total_human || ''}</div>
        </div>
      `).join('')}
    `;
    const mDash = $('#monitor-dashboard');
    if (mDash) mDash.innerHTML = monitorHtml;

  }catch(e){}
}"""
content = re.sub(loadVitals_pattern, new_loadVitals, content)

# 2. Update loadTools
loadTools_pattern = r"async function loadTools\(\)\{([\s\S]*?)catch\(e\)\{\}\n\}"
new_loadTools = """async function loadTools(){
  try{
    const t = await getJSON('/api/tools');
    $('#nav-tools').textContent = t.synthesized_count ?? t.module_count ?? '·';
    const learned = t.learned || [];
    
    // Populate Right Rail
    if(!learned.length){ 
      $('#learned').innerHTML = '<div class="hostline">no tools synthesized yet</div>'; 
    } else {
      $('#learned').innerHTML = learned.slice(0,8).map(l=>{
        const tags = (l.tags||[]).slice(0,3).map(x=>`<span class="tag">${esc(x)}</span>`).join('');
        const used = l.usage_count>0;
        return `<div class="learn"><div class="ln">${esc(l.name)}</div>
          <div class="tags">${tags}<span class="use ${used?'on':'off'}">${used?('used '+l.usage_count+'×'):'unused'}</span></div></div>`;
      }).join('');
    }

    // Populate Tools View
    const tc = $('#tools-container');
    if (tc) {
      if(!learned.length) {
        tc.innerHTML = '<div class="empty">No custom tools synthesized yet. System is using built-in modules.</div>';
      } else {
        tc.innerHTML = learned.map(l => {
          const tags = (l.tags||[]).map(x=>`<span class="tag">${esc(x)}</span>`).join('');
          return `<div class="task"><div class="tbody">
            <div class="q">${esc(l.name)}</div>
            <div class="meta" style="margin-bottom:8px">Module: ${esc(l.module)} | Usage: ${l.usage_count}</div>
            <div class="tags">${tags}</div>
          </div></div>`;
        }).join('');
      }
    }
  }catch(e){}
}"""
content = re.sub(loadTools_pattern, new_loadTools, content)

# 3. Add loadLogs and loadConfig, and update Tab Switching logic
bottom_pattern = r"// Make left-rail navigation visually functional([\s\S]*?)loadStatus\(\); loadVitals\(\); loadTools\(\);"
new_bottom = """let logInterval;
async function fetchLogs() {
  try {
    const res = await getJSON('/api/logs');
    const term = $('#log-terminal');
    if(term) {
      const isScrolledToBottom = term.scrollHeight - term.clientHeight <= term.scrollTop + 10;
      term.textContent = res.lines.join('\\n');
      if (isScrolledToBottom) term.scrollTop = term.scrollHeight;
    }
  } catch(e) {}
}

async function loadConfig() {
  try {
    const res = await getJSON('/api/config');
    const sc = $('#security-config');
    if(sc) {
      sc.innerHTML = `
        <div class="task"><div class="tbody">
          <div class="vital"><div class="vh"><span class="vn">Auto Approve:</span><span class="vv">${res.auto_approve}</span></div></div>
          <div class="vital"><div class="vh"><span class="vn">Require Approval:</span><span class="vv">${res.require_approval}</span></div></div>
          <div class="vital"><div class="vh"><span class="vn">Model:</span><span class="vv">${res.model}</span></div></div>
          <div class="vital"><div class="vh"><span class="vn">Timeout (sec):</span><span class="vv">${res.executor_timeout}</span></div></div>
        </div></div>
      `;
    }
  } catch(e) {}
}

// Make left-rail navigation functional
document.querySelectorAll('.nav a').forEach(link => {
  link.addEventListener('click', (e) => {
    document.querySelectorAll('.nav a').forEach(el => {
      el.classList.remove('on');
      const bm = el.querySelector('.bar-mark');
      if (bm) bm.remove();
    });
    link.classList.add('on');
    link.insertAdjacentHTML('afterbegin', '<span class="bar-mark"></span>');
    
    // Switch views
    const viewId = link.getAttribute('data-view');
    document.querySelectorAll('.view').forEach(v => v.style.display = 'none');
    const target = document.getElementById('view-' + viewId);
    if(target) target.style.display = 'block';
    
    if (viewId === 'logs') {
      fetchLogs();
      if(!logInterval) logInterval = setInterval(fetchLogs, 3000);
    } else {
      if(logInterval) { clearInterval(logInterval); logInterval = null; }
    }
  });
});

loadStatus(); loadVitals(); loadTools(); loadConfig();"""

content = re.sub(bottom_pattern, new_bottom, content)

html_path.write_text(content, "utf-8")
print("HTML updated successfully.")
