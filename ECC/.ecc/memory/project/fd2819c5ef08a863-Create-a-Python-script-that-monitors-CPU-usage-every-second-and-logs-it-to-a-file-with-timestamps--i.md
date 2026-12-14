---
id: fd2819c5ef08a863
title: Create a Python script that monitors CPU usage every second and logs it to
  a file with timestamps, includes error handling and cleanup
tags:
- create
- python
- script
- monitors
- usage
- every
- second
- logs
- source:aegis
scope: project
source_harness: aegis
target_harness: any
created_at: '2026-07-28T17:38:01+00:00'
updated_at: '2026-07-28T17:38:01+00:00'
metadata:
  experience: true
  tool_module: monitor_cpu_usage
---

#!/usr/bin/env python3
"""
CPU usage monitor.

Continuously records the system's CPU utilization once per second,
appending a timestamped entry to a log file. By default the monitor
runs for 10 seconds to avoid indefinite execution in automated test
environments; a custom duration can be supplied via the ``--duration``
argument.

The function returns the absolute path to the generated log file.
"""

import argparse
import datetime
import pathlib
import sys
import time
from typing import Optional
