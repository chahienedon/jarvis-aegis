"""Verify provider switching persistence."""
import requests, json, time

print("=== PROVIDER SWITCH PERSISTENCE TEST ===")
print()

# 1. Check current provider
r = requests.get("http://127.0.0.1:8765/api/status", timeout=5)
s = r.json()
print("1. Current: provider=%s model=%s" % (s["provider"], s["model"]))

# 2. Switch to ollama using set-active
r = requests.post("http://127.0.0.1:8765/api/providers/set-active", json={"name": "ollama", "switch": True}, timeout=10)
print("2. Switch to ollama: %s" % r.json())

# 3. Check immediately
r = requests.get("http://127.0.0.1:8765/api/status", timeout=5)
s = r.json()
print("3. After switch: provider=%s" % s["provider"])

# 4. Run a task (this used to cause auto-switch)
r = requests.post("http://127.0.0.1:8765/api/run", json={"task": "what is 2+2?"}, timeout=30)
print("4. Run task: success=%s" % r.json()["success"])

# 5. Check provider didn't change after running
r = requests.get("http://127.0.0.1:8765/api/status", timeout=5)
s = r.json()
print("5. After run: provider=%s" % s["provider"])

# 6. Check model.json
with open("D:/Jarvis/aegis/memory/model.json", "r") as f:
    m = json.load(f)
print("6. model.json: %s" % str(m))

# 7. Check providers.json active
with open("D:/Jarvis/aegis/memory/providers.json", "r") as f:
    p = json.load(f)
print("7. providers.json active: %s" % p.get("active"))

assert s["provider"] == "ollama", "Provider was reverted after run!"
assert m.get("provider") == "ollama", "model.json not synced!"
print()
print("=== ALL ASSERTIONS PASSED ===")
