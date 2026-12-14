#!/usr/bin/env python3
import os
import sys
if sys.platform == 'win32':
    try: sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except: pass

for var in ['DEEPSEEK_API_KEY', 'OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'DASHSCOPE_API_KEY', 'OPENAI_API_KEY']:
    val = os.environ.get(var, '')
    if val:
        print(f'{var} = SET (length={len(val)})')
    else:
        print(f'{var} = NOT SET')

# Also check for any key-related env vars
for k, v in sorted(os.environ.items()):
    if 'KEY' in k.upper() or 'TOKEN' in k.upper():
        pass  # skip actual values
