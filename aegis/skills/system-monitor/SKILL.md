---
name: system-monitor
version: 1.0.0
description: System monitoring, health checks, and alerting
author: Aegis Team
tools: [bash, read, webfetch]
triggers: [monitor, health, status, metrics, alert, uptime, disk, memory, cpu, process]
category: system
---
# System Monitor Skill

Use this skill for system health checks, monitoring, diagnostics, and alerting.

## Health Check Procedures

1. **CPU & Memory**: Check load averages, top processes, memory usage.
2. **Disk**: Verify disk space, I/O rates, and mounted filesystems.
3. **Network**: Check connectivity, open ports, and active connections.
4. **Processes**: Identify runaway processes, zombie processes, and resource hogs.
5. **Services**: Verify critical services are running and responsive.

## Diagnostic Commands

- Use platform-appropriate commands (htop, ps, df, free, netstat, ss).
- Capture timestamps with all readings.
- Compare current metrics against baseline thresholds.

## Alerting Rules

- CPU usage > 90% for > 5 minutes: WARNING
- Memory usage > 85%: WARNING
- Disk usage > 90%: CRITICAL
- Service down: CRITICAL
- High I/O wait (> 20%): WARNING

Always include a summary of findings with severity levels in your output.
