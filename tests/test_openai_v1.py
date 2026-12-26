import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
from gateway.app import create_app
from gateway.config import Mode, Settings
from gateway.store import Store

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
MP4_BYTES = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32


class MockV1Provider:
    def __init__(self):
        self.text_results = {}
        self.calls = []

    async def generate(self, aid, state, job, inputs, path, on_thread=None):
        self.calls.append((job["kind"], job.get("thread_url", ""), len(inputs)))
        if on_thread:
            on_thread(f"https://muse.ai/thread/mock-{job['id']}")
        if job["kind"] == "text":
            self.text_results[job["id"]] = f"ECHO:{job['prompt']}"
            return None, "text/plain", state
        if job["kind"] == "image":
            out = path.with_suffix(".png")
            out.write_bytes(PNG_BYTES)
            return out, "image/png", state
        out = path.with_suffix(".mp4")
        out.write_bytes(MP4_BYTES)
        return out, "video/mp4", state

    async def shutdown(self):
        pass


def make_settings():
    m = Mode(page_url="https://muse.ai/", prompt_selector="textarea", submit_selector="button", reference_selector="input", result_selector="img")
    return Settings(workspace_url="https://muse.ai/", ready_selector="textarea", image=m, video=m, text=m)


class OpenAIV1Tests(unittest.TestCase):
    def test_v1_chat_images_videos_and_media(self):
        with tempfile.TemporaryDirectory() as tmp:
            provider = MockV1Provider()
            app = create_app(Path(tmp), make_settings(), provider)
            store = app.state.store
            acc = store.add_account("test@example.com", "acc1")
            store.save_session(acc["id"], {"cookies": []}, True)
            headers = {"Authorization": f"Bearer {store.admin_token}"}

            with TestClient(app) as client:
                # 1. /v1/chat/completions
                r = client.post("/v1/chat/completions", headers=headers, json={
                    "model": "muse-chat",
                    "messages": [{"role": "user", "content": "Hello Muse"}],
                })
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(r.json()["choices"][0]["message"]["content"], "ECHO:Hello Muse")

                # 2. /v1/images/generations
                r = client.post("/v1/images/generations", headers=headers, json={
                    "prompt": "A blue cat",
                    "size": "1024x1024",
                })
                self.assertEqual(r.status_code, 200, r.text)
                img_url = r.json()["data"][0]["url"]
                self.assertIn("/v1/media/", img_url)
                media_name = img_url.split("/v1/media/")[-1]
                mr = client.get(f"/v1/media/{media_name}")
                self.assertEqual(mr.status_code, 200)
                self.assertEqual(mr.content, PNG_BYTES)

                # 3. /v1/images/edits
                r = client.post("/v1/images/edits", headers=headers,
                                data={"prompt": "Make it red"},
                                files={"image": ("ref.png", PNG_BYTES, "image/png")})
                self.assertEqual(r.status_code, 200, r.text)
                self.assertIn("/v1/media/", r.json()["data"][0]["url"])

                # 4. /v1/videos + /v1/videos/{id}
                r = client.post("/v1/videos", headers=headers, json={"prompt": "Spinning cube", "seconds": 5})
                self.assertEqual(r.status_code, 200, r.text)
                vid_id = r.json()["id"]
                import time
                for _ in range(30):
                    vr = client.get(f"/v1/videos/{vid_id}", headers=headers)
                    self.assertEqual(vr.status_code, 200)
                    if vr.json()["status"] == "completed":
                        vurl = vr.json()["result"]["url"]
                        vname = vurl.split("/v1/media/")[-1]
                        vm = client.get(f"/v1/media/{vname}")
                        self.assertEqual(vm.status_code, 200)
                        self.assertEqual(vm.content, MP4_BYTES)
                        break
                    time.sleep(0.1)
                else:
                    self.fail("Video job did not complete in time")

    def test_restart_resumes_job_with_thread_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            s = Store(root)
            acc = s.add_account("resume@example.com", "r1")
            s.save_session(acc["id"], {"cookies": []}, True)
            s.add_job("j-resume", acc["id"], "video", "Test resume", {}, [], None)
            with s.connect() as db:
                db.execute("UPDATE jobs SET status='processing', thread_url='https://muse.ai/thread/1234' WHERE id='j-resume'")

            provider = MockV1Provider()
            app = create_app(root, make_settings(), provider)
            with TestClient(app) as client:
                import time
                for _ in range(30):
                    j = app.state.store.job("j-resume")
                    if j["status"] == "completed":
                        break
                    time.sleep(0.1)
                self.assertEqual(app.state.store.job("j-resume")["status"], "completed")
                self.assertIn(("video", "https://muse.ai/thread/1234", 0), provider.calls)
