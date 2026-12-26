"""Optional Chromium smoke test against an intercepted local HTML fixture.
No request is sent to Muse or any external provider.
"""
import base64, os, tempfile, unittest
from pathlib import Path
from playwright.async_api import async_playwright
from gateway.browser import BrowserProvider, GatewayError
from gateway.config import Settings, Mode

PNG=base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jF1sAAAAASUVORK5CYII=")
HTML="""<!doctype html><title>OFFLINE TEST FIXTURE</title>
<input id=email><button id=next>Next</button><div id=step2 hidden><input id=password type=password><button id=submitPassword>Sign in</button></div>
<div id=step3 hidden><input id=otp><button id=submitOtp>Verify</button></div>
<section id=workspace hidden><span id=ready>TEST SESSION</span><textarea id=prompt></textarea><button id=submit>Generate test image</button><div id=results></div></section>
<script>
function openWorkspace(){document.querySelector('#email').hidden=true;document.querySelector('#next').hidden=true;
document.querySelector('#step2').hidden=true;document.querySelector('#step3').hidden=true;document.querySelector('#workspace').hidden=false;}
document.querySelector('#next').onclick=()=>document.querySelector('#step2').hidden=false;
document.querySelector('#submitPassword').onclick=()=>document.querySelector('#step3').hidden=false;
document.querySelector('#submitOtp').onclick=()=>{localStorage.setItem('fixtureSession','confirmed');openWorkspace();}
document.querySelector('#submit').onclick=()=>{let i=document.createElement('img');i.className='result';i.src='data:image/png;base64,%%PNG%%';document.querySelector('#results').appendChild(i);}
if(localStorage.getItem('fixtureSession')==='confirmed')openWorkspace();
</script>""".replace("%%PNG%%",base64.b64encode(PNG).decode())

class FixtureBrowser:
    def __init__(self,browser):self.browser=browser
    async def new_context(self,**kw):
        c=await self.browser.new_context(**kw)
        async def route(r):
            # Every request is intercepted. No outbound traffic.
            if r.request.url.startswith("https://muse.ai/"):
                await r.fulfill(status=200,content_type="text/html",body=HTML)
            else:await r.abort()
        await c.route("**/*",route)
        return c
    async def close(self):await self.browser.close()

class FixtureProvider(BrowserProvider):
    async def _browser(self,headless):
        if self.pw is None:self.pw=await async_playwright().start()
        kw={"headless":True}
        path=os.getenv("TEST_CHROMIUM_EXECUTABLE","")
        if path:kw["executable_path"]=path
        try:
            browser=await self.pw.chromium.launch(**kw)
        except Exception as err:
            raise GatewayError("browser_unavailable","Không có Chromium chạy được trong môi trường test.") from err
        return FixtureBrowser(browser)

class BrowserTest(unittest.IsolatedAsyncioTestCase):
    async def test_login_otp_and_image(self):
        mode=Mode(page_url="https://muse.ai/studio",prompt_selector="#prompt",submit_selector="#submit",result_selector=".result",seconds=15)
        s=Settings(workspace_url="https://muse.ai/studio",ready_selector="#ready",email_selector="#email",email_next_selector="#next",
          password_selector="#password",password_submit_selector="#submitPassword",otp_selector="#otp",otp_submit_selector="#submitOtp",image=mode)
        p=FixtureProvider(s)
        try:
            try:await p.open_login("a")
            except GatewayError as err:
                if err.code=="browser_unavailable":self.skipTest(str(err))
                raise
            await p.fill_credentials("a","dummy@example.com","fixture-only")
            await p.fill_otp("a","000000")
            state,verified=await p.finish_login("a")
            self.assertTrue(verified)
            # Confirm the saved storage state works in a new Chromium context.
            state=await p.verify("a",state)
            with tempfile.TemporaryDirectory() as d:
                out,mime,_=await p.generate("a",state,{"id":"fixture-job","kind":"image","prompt":"test fixture","options":{}},[],Path(d)/"test")
                self.assertEqual(mime,"image/png")
                self.assertEqual(out.read_bytes(),PNG)
        finally:await p.shutdown()

if __name__=="__main__":unittest.main()
