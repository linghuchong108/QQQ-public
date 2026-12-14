#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import json, sys
if sys.platform == 'win32':
    try: sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except: pass

with open(r'openclaw.json', 'r', encoding='utf-8') as f:
    cfg = json.load(f)

providers = cfg.get('models', {}).get('providers', {})
for name, p in providers.items():
    key = p.get('apiKey', 'N/A')
    key_preview = key[:25] + '...' if len(key) > 25 else key
    models = [m['id'] for m in p.get('models', [])]
    print(f'Provider: {name}')
    print(f'  apiKey: {key_preview}')
    print(f'  baseUrl: {p.get("baseUrl", "N/A")}')
    print(f'  models: {models}')
    print()

# Also check default model alias
aliases = cfg.get('models', {}).get('aliases', {})
print('=== Aliases ===')
for k,v in aliases.items():
    print(f'  {k} -> {v}')
