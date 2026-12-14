#!/usr/bin/env python3
import sys, io, json
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

with open("settings.json", encoding="utf-8") as f:
    cfg = json.load(f)

# Find position_sizing at any nesting level
def find_key(d, target, path=""):
    for k, v in d.items():
        p = f"{path}.{k}" if path else k
        if k == target:
            print(f"  FOUND at: {p}")
            print(f"  VALUE: {json.dumps(v, ensure_ascii=False)[:200]}")
        if isinstance(v, dict):
            find_key(v, target, p)

print("Searching for 'position_sizing' in config:")
find_key(cfg, "position_sizing")
print()

# Also check how the trader loads config 
# self.cfg in live_trader is loaded from settings.json directly
# Let's print the top-level keys
print("Top-level keys:", list(cfg.keys()))
