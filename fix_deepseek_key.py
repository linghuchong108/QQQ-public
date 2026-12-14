#!/usr/bin/env python3
"""Add deepseek API key to config provider for isolated cron jobs."""
import json, sys
if sys.platform == 'win32':
    try: sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except: pass

path = r'openclaw.json'

with open(path, 'r', encoding='utf-8') as f:
    cfg = json.load(f)

deepseek = cfg.get('models', {}).get('providers', {}).get('deepseek', {})
has_key = 'apiKey' in deepseek

if has_key:
    print('Already has apiKey:', deepseek['apiKey'][:20] + '...')
else:
    # Add the key from auth profile
    cfg['models']['providers']['deepseek']['apiKey'] = 'sk-...'
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    print('Added apiKey to deepseek provider.')
    print('RESTART required: openclaw gateway restart')
