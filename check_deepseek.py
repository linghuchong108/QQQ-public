#!/usr/bin/env python3
import json, sys
if sys.platform == 'win32':
    try: sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except: pass

with open(r'openclaw.json', 'r', encoding='utf-8') as f:
    cfg = json.load(f)

# Full deepseek provider config
prov = cfg.get('models', {}).get('providers', {}).get('deepseek', {})
print('=== DeepSeek Provider Config ===')
print(json.dumps(prov, indent=2, ensure_ascii=False))

# Check if there's a separate apiKey field at models level
models_sec = cfg.get('models', {})
for key in models_sec:
    if key not in ('providers', 'mode', 'aliases'):
        print(f'\nmodels.{key}: {json.dumps(models_sec[key], indent=2, ensure_ascii=False)}')

# Check all keys in cfg for anything key-related
print('\n=== All root-level keys with "key" ===')
for k in sorted(cfg.keys()):
    if 'key' in k.lower() or 'secret' in k.lower() or 'token' in k.lower():
        print(f'  {k}: {str(cfg[k])[:60]}')
