"""Non-destructive update from v0.1 to the observed Muse chat selectors."""
import json,shutil
from pathlib import Path
root=Path(__file__).resolve().parent
target=root/"muse-selectors.json"
example=json.loads((root/"muse-selectors.example.json").read_text(encoding="utf-8-sig"))
if target.exists():
    old=json.loads(target.read_text(encoding="utf-8-sig"))
    backup=root/"muse-selectors.pre-v0.2.json"
    if not backup.exists():shutil.copy2(target,backup)
else:old={}
for k in ("workspace_url","ready_selector"):
    if not old.get(k):old[k]=example[k]
for kind in ("image","video"):
    mode=old.setdefault(kind,{})
    for k in ("page_url","prompt_selector","submit_selector","reference_selector"):
        if not mode.get(k):mode[k]=example[kind][k]
    # Preserve all previous settings, especially validated result selectors and session configuration.
    mode.setdefault("result_selector","")
target.write_text(json.dumps(old,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
print("Updated chat selectors. Existing data, tokens and sessions are unchanged.")
