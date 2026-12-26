"""Offline integration tests. Fake provider is never included in runtime code."""
import json, tempfile, time, unittest
from pathlib import Path
from fastapi.testclient import TestClient
from gateway.app import create_app
from gateway.browser import GatewayError
from gateway.config import Settings, Mode
from gateway.store import Store

PNG=b"\x89PNG\r\n\x1a\n"+b"offline-fixture-only"
SESSION={"cookies":[{"name":"test","value":"dummy-testing-session","domain":"muse.ai"}],"origins":[]}

class Fake:
    def __init__(self):
        self.open=set()
        self.fail=False
        self.generated=0
        self.chat_only=False
        self.review_confirmed={}
        self.download_events=[]
    async def open_login(self,aid,state):self.open.add(aid)
    async def finish_login(self,aid):
        assert aid in self.open
        self.open.remove(aid)
        return SESSION,True
    async def verify(self,aid,state):return state
    async def fill_credentials(self,aid,email,password):assert password=="test-only"
    async def fill_otp(self,aid,otp):assert otp=="000000"
    async def close_login(self,aid):self.open.discard(aid)
    async def generate(self,aid,state,job,inputs,path):
        self.generated+=1
        if self.fail:raise GatewayError("limited","HTTP 429")
        if self.chat_only:
            self.review_confirmed[aid]=True
            return None,None,SESSION
        p=path.with_suffix('.png');p.write_bytes(PNG)
        return p,'image/png',SESSION
    def drain_downloads(self):
        events=self.download_events[:];self.download_events.clear();return events
    async def finish_review(self,aid):return SESSION
    async def shutdown(self):pass

def configured():
    mode=Mode(page_url="https://muse.ai/studio",prompt_selector="#prompt",submit_selector="#submit",result_selector=".result",reference_selector="#ref")
    return Settings(workspace_url="https://muse.ai/studio",ready_selector="#profile",image=mode,video=mode)

class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.fake=Fake()
        self.app=create_app(Path(self.tmp.name),configured(),self.fake)
        self.client_cm=TestClient(self.app)
        self.c=self.client_cm.__enter__()
        self.headers={"Authorization":"Bearer "+self.app.state.store.admin_token}
    def tearDown(self):
        self.client_cm.__exit__(None,None,None)
        self.tmp.cleanup()
    def post(self,url,**kw):return self.c.post(url,headers=self.headers,**kw)
    def get(self,url):return self.c.get(url,headers=self.headers)
    def add_ready(self,email="sample@example.com"):
        a=self.post("/api/accounts",json={"email":email}).json()
        aid=a["id"]
        self.assertEqual(self.post(f"/api/accounts/{aid}/connect").status_code,200)
        self.assertEqual(self.post(f"/api/accounts/{aid}/confirm").json()["status"],"ready")
        return aid
    def wait_job(self,jid):
        for _ in range(80):
            j=self.get("/api/jobs/"+jid).json()
            if j["status"] not in ("queued","processing"):return j
            time.sleep(.05)
        self.fail("Job did not finish")
    def test_auth_and_origin(self):
        self.assertEqual(self.c.get("/").status_code,200)
        self.assertEqual(self.c.get("/api/accounts").status_code,401)
        self.assertEqual(self.c.get("/api/accounts",headers={**self.headers,"Origin":"https://evil.example"}).status_code,403)
    def test_import_only_email(self):
        r=self.post("/api/accounts/import",json={"emails":"valid@example.com\nvalid@example.com\nx@example.com,password\nnot-email"})
        self.assertEqual(r.json(),{"added":1,"skipped":3})
        self.assertEqual(len(self.get("/api/accounts").json()),1)
    def test_session_encryption(self):
        aid=self.add_ready()
        self.assertEqual(self.app.state.store.load_session(aid),SESSION)
        with self.app.state.store.connect() as db:
            raw=db.execute("SELECT state FROM accounts WHERE id=?",(aid,)).fetchone()[0]
        self.assertNotIn(b"dummy-testing-session",raw)
        self.assertNotIn("state",self.get("/api/accounts").json()[0])
    def test_media_job(self):
        aid=self.add_ready()
        data={"account_id":aid,"kind":"image","prompt":"A test image"}
        r=self.c.post("/api/jobs",headers={**self.headers,"Idempotency-Key":"one"},data=data,files={"images":("test.png",PNG,"image/png")})
        self.assertEqual(r.status_code,202,r.text)
        jid=r.json()["id"]
        j=self.wait_job(jid)
        self.assertEqual(j["status"],"completed",j)
        self.assertEqual(self.get(j["result"]).content,PNG)
        r2=self.c.post("/api/jobs",headers={**self.headers,"Idempotency-Key":"one"},data=data)
        self.assertEqual(r2.json()["id"],jid)
        self.assertEqual(self.fake.generated,1)
    def test_limit_stops_account(self):
        aid=self.add_ready()
        self.fake.fail=True
        data={"account_id":aid,"kind":"image","prompt":"Limit test"}
        r=self.post("/api/jobs",data=data)
        j=self.wait_job(r.json()["id"])
        self.assertEqual(j["status"],"paused")
        a=self.get("/api/accounts").json()[0]
        self.assertEqual(a["status"],"limited")
        self.assertEqual(self.post("/api/jobs",data=data).status_code,429)
        self.assertEqual(self.post(f"/api/accounts/{aid}/connect").status_code,429)
        self.assertEqual(self.fake.generated,1)
    def test_chat_submission_not_media_completion(self):
        aid=self.add_ready()
        self.fake.chat_only=True
        data={"account_id":aid,"kind":"image","prompt":"A test image"}
        r=self.post("/api/jobs",data=data)
        self.assertEqual(r.status_code,202,r.text)
        j=self.wait_job(r.json()["id"])
        self.assertEqual(j["status"],"submitted")
        self.assertIsNone(j["result"])
        self.assertEqual(self.get("/api/accounts").json()[0]["status"],"review")
        self.assertEqual(self.post("/api/jobs",data=data).status_code,409)
        self.assertEqual(self.post(f"/api/accounts/{aid}/finish-review").json()["status"],"ready")

    def test_import_result_for_submitted_job(self):
        aid=self.add_ready()
        self.fake.chat_only=True
        r=self.post("/api/jobs",data={"account_id":aid,"kind":"image","prompt":"test"})
        j=self.wait_job(r.json()["id"])
        self.assertEqual(j["status"],"submitted")
        wrong=self.post("/api/jobs/"+j["id"]+"/import-result",files={"file":("wrong.mp4",b"invalid","video/mp4")})
        self.assertEqual(wrong.status_code,400)
        result=self.post("/api/jobs/"+j["id"]+"/import-result",files={"file":("image.png",PNG,"image/png")})
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(result.json()["status"],"completed")
        self.assertEqual(self.get(result.json()["result"]).content,PNG)

    def test_native_download_transitions_submitted_to_completed(self):
        aid=self.add_ready()
        self.fake.chat_only=True
        r=self.post("/api/jobs",data={"account_id":aid,"kind":"image","prompt":"test"})
        j=self.wait_job(r.json()["id"])
        path=self.app.state.store.root/"outputs"/(j["id"]+".png")
        path.write_bytes(PNG)
        self.fake.download_events.append((j["id"],path,"image/png","download"))
        for _ in range(70):
            j=self.get("/api/jobs/"+j["id"]).json()
            if j["status"]=="completed":break
            time.sleep(.05)
        self.assertEqual(j["status"],"completed")
        self.assertEqual(self.get(j["result"]).content,PNG)

    def test_bad_files(self):
        aid=self.add_ready()
        r=self.post("/api/jobs",data={"account_id":aid,"kind":"image","prompt":"test"},files={"images":("x.exe",b"EXE","application/octet-stream")})
        self.assertEqual(r.status_code,400)
        self.assertEqual(self.fake.generated,0)

class ConfigTests(unittest.TestCase):
    def test_unconfigured(self):
        self.assertFalse(Settings().capabilities()["video"])
        self.assertFalse(Settings().capabilities()["image"])
    def test_chat_configured_without_result(self):
        s=Settings(workspace_url="https://muse.ai/",ready_selector='textarea[aria-label="Message"]')
        self.assertTrue(s.capabilities()["image"])
        self.assertTrue(s.capabilities()["video"])
        self.assertFalse(s.capabilities()["image_result"])
    def test_origins(self):
        s=Settings()
        self.assertTrue(s.valid_url("https://muse.ai/"))
        for url in ("http://muse.ai","https://muse.ai.evil.test","https://muse.ai@evil.test","https://muse.ai:8080"):
            self.assertFalse(s.valid_url(url))
    def test_restart_interrupted(self):
        with tempfile.TemporaryDirectory() as d:
            s=Store(Path(d))
            aid=s.add_account("x@example.com","x")["id"]
            s.save_session(aid,SESSION,True)
            s.add_job("job",aid,"image","test",{},[],None)
            self.assertEqual(s.claim()["id"],"job")
            self.assertEqual(Store(Path(d)).job("job")["status"],"interrupted")

if __name__=="__main__":unittest.main()
