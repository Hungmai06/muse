"""Ví dụ nối Gateway vào backend web. Không chạy từ frontend."""
import os, time, uuid
from pathlib import Path
import httpx

BASE=os.getenv("MUSE_GATEWAY_URL","http://127.0.0.1:8765").rstrip("/")
TOKEN=os.getenv("MUSE_GATEWAY_TOKEN") or (Path(__file__).parent/"data/admin.token").read_text().strip()

def generate(account_id, kind, prompt, image_path=None, timeout=1200):
    headers={"Authorization":"Bearer "+TOKEN}
    with httpx.Client(base_url=BASE,headers=headers,timeout=90) as c:
        data={"account_id":account_id,"kind":kind,"prompt":prompt}
        request_headers={"Idempotency-Key":str(uuid.uuid4())}
        if image_path:
            p=Path(image_path)
            with p.open("rb") as f:
                r=c.post("/api/jobs",data=data,files={"images":(p.name,f)},headers=request_headers)
        else:r=c.post("/api/jobs",data=data,headers=request_headers)
        r.raise_for_status()
        jid=r.json()["id"]
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            j=c.get("/api/jobs/"+jid);j.raise_for_status();j=j.json()
            if j["status"]=="completed":
                r=c.get(j["result"]);r.raise_for_status()
                ext={"image/png":".png","image/jpeg":".jpg","image/webp":".webp","video/mp4":".mp4","video/webm":".webm","application/zip":".zip"}.get(j.get("mime"),".bin")
                p=Path(jid+ext);p.write_bytes(r.content);return p
            if j["status"] in ("submitted","submitted_unverified"):
                return {"job_id":jid,"status":j["status"],"message":j["message"],"result":None}
            if j["status"] in ("failed","paused","cancelled","interrupted"):
                raise RuntimeError(j["status"]+": "+j["message"])
            time.sleep(3)
        raise TimeoutError("Job vẫn đang chờ hoặc xử lý; không tự gửi lại.")
