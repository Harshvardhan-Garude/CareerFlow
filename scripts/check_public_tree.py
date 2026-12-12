"""Fail before publication if staged files include local state, secrets or unrelated paths."""
from pathlib import Path
import re
import subprocess

root = Path(__file__).resolve().parents[1]
tracked = subprocess.check_output(['git','diff','--cached','--name-only','-z'],cwd=root).decode().split('\0')
bad=[]
for name in filter(None,tracked):
    parts=Path(name).parts
    if any(p in {'.venv','.local','private','data','.env'} for p in parts) or (Path(name).name.startswith('.env') and name != '.env.example'):
        bad.append(name+': excluded state/configuration')
        continue
    raw=subprocess.check_output(['git','show',':'+name],cwd=root)
    text=raw.decode('utf-8',errors='replace')
    if re.search(r'(?i)(?:dapr_api_token|openai_api_key|mcp_gateway_token|firecrawl_api_key|hunter_api_key|nasiko_router_api_key)\s*["\x27]?\s*[=:]\s*["\x27]?[A-Za-z0-9_+/.-]{24,}',text):
        bad.append(name+': potential credential assignment')
    if re.search(r'\b(?:sk-proj-|ghp_|github_pat_)[A-Za-z0-9_-]{20,}',text):
        bad.append(name+': potential secret')
    if re.search(r'\b(?:GOCSPX-[A-Za-z0-9_-]{15,}|ya29\.[A-Za-z0-9_.-]{25,}|fc-[a-f0-9]{24,})',text):
        bad.append(name+': potential OAuth or retrieval credential')
    if name.endswith(('.db','.sqlite','.sqlite3','.rl','.log','.pid')):
        bad.append(name+': generated state')
if bad:
    raise SystemExit('\n'.join(bad))
print(f'Staged public-tree scan passed: {len(list(filter(None,tracked)))} files. Synthetic fixtures only; manual review still required.')
