"""Test all provider switching paths."""
import requests, json

print("=== PROVIDER SWITCH TESTS ===\n")

# 1. Show current state
r = requests.get("http://127.0.0.1:8765/api/status", timeout=10)
s = r.json()
print("1. Current: provider=%s" % s["provider"])

# 2. List all providers with status
r = requests.get("http://127.0.0.1:8765/api/providers/full", timeout=10)
d = r.json()
print("2. Providers config:")
for p in d.get("providers", []):
    print("   %s: enabled=%s is_active=%s is_fallback=%s model=%s" % (
        p["name"], p.get("enabled"), p.get("is_active"), p.get("is_fallback"), p.get("model")
    ))
print("   Active: %s" % d.get("active"))

# 3. Try switching to ollama (keyless)
r = requests.post("http://127.0.0.1:8765/api/providers/set-active", json={"name": "ollama", "switch": True}, timeout=10)
print("3. Switch to ollama: %s" % r.json())

r = requests.get("http://127.0.0.1:8765/api/status", timeout=10)
print("4. After switch: %s" % r.json()["provider"])

# 5. Try switching via toolbar model dropdown endpoint
r = requests.post("http://127.0.0.1:8765/api/model", json={"model": "qwen2.5-coder:7b", "provider": "ollama"}, timeout=10)
print("5. Model switch (toolbar): %s" % r.json())

r = requests.get("http://127.0.0.1:8765/api/status", timeout=10)
print("6. After model switch: %s" % r.json()["provider"])

# 7. Try /api/providers/set-active with switch=True for ollama
r = requests.post("http://127.0.0.1:8765/api/providers/set-active", json={"name": "ollama"}, timeout=10)
print("7. set-active ollama: %s" % r.json())

# 8. Check model.json
m = json.load(open("D:/Jarvis/aegis/memory/model.json"))
print("8. model.json: %s" % m)

# 9. Check providers.json
p = json.load(open("D:/Jarvis/aegis/memory/providers.json"))
print("9. providers.json active: %s" % p.get("active"))

# 10. Run a task to confirm nothing breaks
r = requests.post("http://127.0.0.1:8765/api/run", json={"task": "test"}, timeout=60)
print("10. Run: success=%s" % r.json().get("success"))

r = requests.get("http://127.0.0.1:8765/api/status", timeout=10)
print("11. Final: provider=%s" % r.json()["provider"])

assert r.json()["provider"] == "ollama", "Provider switched away!"
print("\n=== PASSED ===")
