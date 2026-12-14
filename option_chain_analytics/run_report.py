import os, sys

# Set encoding before anything else
os.environ['PYTHONIOENCODING'] = 'utf-8'

# Load env
env_path = "D:/.env"
with open(env_path, encoding='utf-8') as f:
    for line in f:
        line = line.strip()
        if line and '=' in line and not line.startswith('#'):
            k, v = line.split('=', 1)
            v = v.strip('"').strip("'")
            if 'LONGPORT' in k:
                os.environ[k] = v

# Add path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Run scheduler
from scheduler import run_daily_report
run_daily_report()
