"""Browser adapter: normal, user-authorized UI only. No proxy, stealth or limit bypass.

Includes DOM selector patterns and full-res/bubble inspection techniques adapted
from muse2api (https://github.com/www222fff/muse2api), MIT License, Copyright (c) 2026 www222fff.
"""
from __future__ import annotations
import asyncio, base64, binascii, json, re, unicodedata
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from playwright.async_api import async_playwright
from .config import Settings
from .result_files import save_result_file,ResultFileError
from uuid import uuid4

_AGENT_BUBBLES_JS = (
    '[...document.querySelectorAll(\'div[class*="hatch-agent-bubble-bg"]\')]'
    '.filter(e => !e.closest(\'.ms-auto\') && !e.closest(\'form\'))'
)
_STOP_SELECTOR = 'button[aria-label*="Stop" i]'
_APPROVAL_SELECTOR = '[data-testid="hatch-inline-approval-card"]'
_ATTACHMENT_SELECTOR = '[data-testid^="hatch-chat-attachment-presentation-"]'

_CHAT_STATE_JS = f"""(() => {{
  const scrollers = [...document.querySelectorAll('*')].filter(e => {{
    const s = getComputedStyle(e);
    return (s.overflowY === 'auto' || s.overflowY === 'scroll') && e.scrollHeight > e.clientHeight + 50;
  }});
  scrollers.forEach(e => {{ e.scrollTop = e.scrollHeight; }});
  const bubbles = {_AGENT_BUBBLES_JS};
  const last = bubbles.length ? (bubbles[bubbles.length - 1].innerText || '').trim() : '';
  const atts = [...document.querySelectorAll('{_ATTACHMENT_SELECTOR}')].map(a => {{
    const v = a.querySelector('video'), i = a.querySelector('img');
    const m = v || i;
    return {{
      tid: a.getAttribute('data-testid') || '',
      kind: v ? 'video' : (i ? 'image' : 'unknown'),
      src: m ? (m.currentSrc || m.src || '') : '',
      w: m ? (m.videoWidth || m.naturalWidth || 0) : 0,
      h: m ? (m.videoHeight || m.naturalHeight || 0) : 0,
    }};
  }});
  return {{
    agentCount: bubbles.length,
    lastText: last,
    generating: !!document.querySelector('{_STOP_SELECTOR}'),
    approval: !!document.querySelector('{_APPROVAL_SELECTOR}'),
    attachments: atts,
  }};
}})()"""

_DENY_APPROVALS_JS = f"""(() => {{
  const denied = [];
  for (const card of document.querySelectorAll('{_APPROVAL_SELECTOR}')) {{
    const btn = [...card.querySelectorAll('button,[role=button]')]
      .find(b => /^(deny|decline|reject|don.t allow)$/i.test((b.innerText || '').trim()));
    if (btn && !btn.disabled) {{
      btn.click();
      denied.push(card.getAttribute('aria-label') || 'approval');
    }}
  }}
  return denied;
}})()"""

_LAST_BUBBLE_MEDIA_JS = f"""(() => {{
  const bubbles = {_AGENT_BUBBLES_JS};
  const b = bubbles.length ? bubbles[bubbles.length - 1] : null;
  if (!b) return [];
  const urls = [];
  const push = (u) => {{ if (u && !urls.includes(u)) urls.push(u); }};
  b.querySelectorAll('video, source').forEach(m => push(m.currentSrc || m.src || ''));
  b.querySelectorAll('a[href]').forEach(a => push(a.href || ''));
  b.querySelectorAll('img').forEach(m => push(m.currentSrc || m.src || ''));
  return urls;
}})()"""

_OPEN_FULLRES_PREVIEW_JS = """(() => {
  const btns = [...document.querySelectorAll('button[aria-label^="Open generated image"]')];
  const b = btns[btns.length - 1];
  if (!b) return false;
  b.click();
  return true;
})()"""

_VIEWER_FULLRES_IMG_JS = """(() => {
  const dlg = [...document.querySelectorAll('[role=dialog],[aria-modal=true]')]
    .find(e => e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden');
  if (!dlg) return null;
  let best = null;
  for (const i of dlg.querySelectorAll('img')) {
    const w = i.naturalWidth || 0, h = i.naturalHeight || 0;
    if (w >= 1000 && h >= 200 && (!best || w * h > best.w * best.h)) {
      best = {src: i.currentSrc || i.src || '', w, h};
    }
  }
  return best;
})()"""

_CLOSE_FULLRES_VIEWER_JS = """(() => {
  const dlg = [...document.querySelectorAll('[role=dialog],[aria-modal=true]')]
    .find(e => e.getClientRects().length > 0);
  if (!dlg) return false;
  const c = [...dlg.querySelectorAll('button,[role=button]')]
    .find(b => /^(close|关闭|關閉)$/i.test((b.getAttribute('aria-label') || '').trim()));
  if (c) { c.click(); return true; }
  return false;
})()"""

_SOFT_NEW_THREAD_JS = """(() => {
  const router = window.next && window.next.router;
  if (!location.hostname.endsWith('muse.ai') || !router || typeof router.push !== 'function') return false;
  router.push('/thread/new');
  return true;
})()"""

_QUOTA_HINTS = ("out of credits", "usage limit", "limit reached", "token limit")

_QUOTA_SETTINGS_ENTRY_JS = """(() => {
  const visible = e => e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
  const labels = ["Settings", "設定", "设置"];
  const b = [...document.querySelectorAll('[data-testid="hatch-dock-more"]')].find(visible)
    || [...document.querySelectorAll('button,[role=button]')].find(e =>
         visible(e) && labels.includes((e.getAttribute('aria-label') || '').trim()));
  if (!b) return null;
  const r = b.getBoundingClientRect();
  return {x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2)};
})()"""

_QUOTA_MENU_ITEM_JS = """(() => {
  const visible = e => e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
  const labels = ["Settings", "設定", "设置"];
  const exact = e => labels.includes((e.textContent || '').trim());
  const b = [...document.querySelectorAll('[role=menuitem]')].find(e =>
      visible(e) && (exact(e) || [...e.querySelectorAll('span,div')].some(exact)))
    || [...document.querySelectorAll('[role=menu] button,[role=menu] span,[role=menu] div')]
         .find(e => visible(e) && exact(e));
  if (!b) return null;
  const r = b.getBoundingClientRect();
  return {x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2)};
})()"""

_QUOTA_DIALOG_TEXT_JS = """(() => {
  const d = [...document.querySelectorAll('[role=dialog],[aria-modal=true]')]
    .find(e => e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden');
  return d ? (d.innerText || '') : '';
})()"""

def parse_usage_text(text: str | None) -> dict:
    normalized = unicodedata.normalize("NFKC", text or "")
    lines = [ln.strip() for ln in normalized.splitlines() if ln.strip()]
    start = next((i + 1 for i, ln in enumerate(lines) if ln.lower() in ("usage", "用量", "使用量")), 0)
    lines = lines[start:]
    end = next((i for i, ln in enumerate(lines) if ln.lower() in ("language", "语言", "語言")), len(lines))
    lines = lines[:end]
    joined = "\n".join(lines)
    plan = next((ln for ln in lines if re.search(r"(?:\bplan\b|計劃|计划|方案)", ln, re.I)), None)
    resets_at = None
    if m := (re.search(r"Weekly limit resets? on ([^\n]+)", joined, re.I) or
             re.search(r"(?:每(?:週|周|星期)|週|周)(?:上限|限額|限额|額度|额度)(?:會|会|將|将)?(?:於|于|在)\s*([^\n]*?)\s*(?:重設|重置)\b", joined)):
        resets_at = m.group(1).strip()
    extra_at = next((i for i, ln in enumerate(lines) if re.match(r"^(?:(?:Additional|Extra)\s+tokens|(?:額外|额外)(?:的)?(?:符元|符記|代幣|代币|令牌|憑證|凭证|tokens))", ln, re.I)), len(lines))
    def used_pct(ln):
        m = re.search(r"(\d+(?:\.\d+)?)\s*%\s*(?:used|已用|已使用)", ln, re.I) or re.search(r"已(?:使)?用\s*(\d+(?:\.\d+)?)\s*%", ln)
        if not m: return None
        v = float(m.group(1))
        return v if 0 <= v <= 100 else None
    weekly_used = next((v for ln in lines[:extra_at] if (v := used_pct(ln)) is not None), None)
    extra_left = None
    for ln in lines[extra_at:]:
        if m := re.search(r"\(([^)]+)\)", ln):
            extra_left = m.group(1).strip(); break
        if used_pct(ln) is None and re.search(r"\b\d+[A-Z]?\s+(?:tokens?|令牌|憑證|代幣)(?:\s+(?:left|remaining))?\b", ln, re.I):
            extra_left = ln.strip(); break
    remaining_pct = round(max(0.0, 100.0 - weekly_used), 1) if weekly_used is not None else None
    return {
        "found": weekly_used is not None,
        "plan": plan,
        "weekly_used_pct": weekly_used,
        "remaining_pct": remaining_pct,
        "resets_at": resets_at,
        "extra_left": extra_left,
    }

class GatewayError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code=code
        self.message=message

class BrowserProvider:
    def __init__(self, settings:Settings):
        self.s=settings
        self.pw=None
        self.login={}
        self.active=set()
        self.reviews={}
        self.capture_tasks={}
        self.capture_events=[]
        self.capture_done=set()
        self.review_confirmed={}
        self.text_results={}
        self.login_submitted=set()
        self.otp_submitted=set()
        self.lock=asyncio.Lock()

    async def _browser(self, headless):
        async with self.lock:
            if self.pw is None:
                self.pw=await async_playwright().start()
        kw={"headless":headless}
        if self.s.chromium_executable:
            kw["executable_path"]=self.s.chromium_executable
        try:
            return await self.pw.chromium.launch(**kw)
        except Exception:
            raise GatewayError("browser_unavailable","Không mở được Chromium. Chạy playwright install chromium; đăng nhập cần máy có giao diện desktop.")

    def _origin(self,page):
        if not self.s.valid_url(page.url):
            raise GatewayError("unexpected_origin","Trang hiện tại không nằm trong danh sách domain Muse đã xác minh. Dừng thao tác.")

    @staticmethod
    def _candidates(primary, fallbacks=None):
        seen=[]
        for sel in [primary, *(fallbacks or [])]:
            if sel and sel not in seen:
                seen.append(sel)
        return seen

    @staticmethod
    def _is_thread_url(url:str)->bool:
        try:
            path=urlsplit(url).path.rstrip("/")
            return path.startswith("/thread/") and path!="/thread/new"
        except Exception:
            return False

    async def _visible(self,page,selector):
        if not selector: return False
        try:return await page.locator(selector).first.is_visible()
        except Exception:return False

    async def _pick_selector(self,page,primary,fallbacks=None,*,visible=True):
        for sel in self._candidates(primary,fallbacks):
            loc=page.locator(sel)
            try:
                cnt=await loc.count()
                if cnt==0:continue
                if not visible or await loc.first.is_visible():
                    return sel,loc
            except Exception:
                continue
        return None,None

    async def _wait_first(self,page,primary,fallbacks=None,*,timeout=15000):
        cands=self._candidates(primary,fallbacks)
        if not cands:return None,None
        deadline=asyncio.get_running_loop().time()+(timeout/1000.0)
        while True:
            sel,loc=await self._pick_selector(page,cands[0],cands[1:],visible=True)
            if sel:return sel,loc
            if asyncio.get_running_loop().time()>=deadline:
                return None,None
            await asyncio.sleep(0.25)

    async def _guard(self,page,extra_limit=""):
        self._origin(page)
        if await self._visible(page,self.s.security_challenge_selector):
            raise GatewayError("auth_required","Muse yêu cầu xác minh bảo mật. Hãy xử lý trực tiếp trên trang chính thức.")
        if await self._visible(page,self.s.limit_selector) or await self._visible(page,extra_limit):
            raise GatewayError("limited","Muse thông báo giới hạn; đã dừng, không tự đổi tài khoản.")
        if await self._visible(page,self.s.login_required_selector):
            raise GatewayError("auth_required","Muse yêu cầu đăng nhập lại.")

    async def open_login(self,aid,state=None):
        if aid in self.active: raise GatewayError("busy","Tài khoản đang xử lý job.")
        if aid in self.login: return
        if not self.s.valid_url(self.s.auth_url):raise GatewayError("not_configured","URL xác thực không hợp lệ.")
        browser=await self._browser(False)
        try:
            context=await browser.new_context(storage_state=state) if state else await browser.new_context()
            page=await context.new_page()
            await page.goto(self.s.auth_url,wait_until="domcontentloaded",timeout=45000)
            self.login[aid]=(browser,context,page)
            self.login_submitted.discard(aid)
            self.otp_submitted.discard(aid)
        except Exception:
            await browser.close()
            raise GatewayError("connection_failed","Không mở được trang Muse. Kiểm tra quyền truy cập và kết nối mạng.")

    def _login_page(self,aid):
        if aid not in self.login:raise GatewayError("no_login","Chưa mở cửa sổ xác thực.")
        return self.login[aid][2]

    async def fill_credentials(self,aid,email,password):
        """Optional one-at-a-time fill, only when admin mapped official fields."""
        p=self._login_page(aid)
        self._origin(p)
        if await self._visible(p,self.s.security_challenge_selector):
            raise GatewayError("auth_required","Cần xác minh trực tiếp trên trang Muse.")
        if not self.s.capabilities()["automatic_login_fields"]:
            raise GatewayError("not_configured","Chưa xác minh selector đăng nhập. Đăng nhập trực tiếp trong cửa sổ Muse.")
        if aid in self.login_submitted:
            raise GatewayError("auth_required","Đã thử đăng nhập tự động một lần. Tiếp tục trong cửa sổ Muse.")
        self.login_submitted.add(aid)
        try:
            if await self._visible(p,self.s.login_button_selector):
                await p.locator(self.s.login_button_selector).first.click(timeout=8000)
            self._origin(p)
            await p.locator(self.s.email_selector).first.fill(email,timeout=8000)
            self._origin(p)
            await p.locator(self.s.email_next_selector).first.click(timeout=8000)
            await p.locator(self.s.password_selector).first.wait_for(state="visible",timeout=12000)
            self._origin(p)
            if await self._visible(p,self.s.security_challenge_selector):
                raise GatewayError("auth_required","Xác minh bảo mật trực tiếp trên Muse.")
            await p.locator(self.s.password_selector).first.fill(password,timeout=8000)
            self._origin(p)
            await p.locator(self.s.password_submit_selector).first.click(timeout=8000)
        except GatewayError: raise
        except Exception: raise GatewayError("auth_required","Không hoàn tất được luồng tự động. Tiếp tục đăng nhập trong cửa sổ chính thức.")

    async def fill_otp(self,aid,otp):
        p=self._login_page(aid)
        self._origin(p)
        if not self.s.capabilities()["otp_in_gateway"]:
            raise GatewayError("not_configured","Nhập OTP trực tiếp trong cửa sổ Muse.")
        if await self._visible(p,self.s.security_challenge_selector):
            raise GatewayError("auth_required","Hoàn tất xác minh bảo mật trực tiếp trên Muse.")
        if aid in self.otp_submitted:
            raise GatewayError("auth_required","Đã gửi OTP một lần. Tiếp tục trực tiếp trong cửa sổ Muse.")
        self.otp_submitted.add(aid)
        try:
            await p.locator(self.s.otp_selector).first.fill(otp,timeout=8000)
            self._origin(p)
            await p.locator(self.s.otp_submit_selector).first.click(timeout=8000)
        except Exception: raise GatewayError("auth_required","Không gửi được OTP. Hãy tiếp tục trên trang Muse.")

    async def finish_login(self,aid):
        p=self._login_page(aid)
        browser,ctx,p=self.login[aid]
        self._origin(p)
        if await self._visible(p,self.s.security_challenge_selector) or await self._visible(p,self.s.login_required_selector):
            raise GatewayError("auth_required","Đăng nhập/xác minh chưa hoàn tất.")
        if self.s.ready_selector:
            sel,_=await self._pick_selector(p,self.s.ready_selector,self.s.ready_fallbacks,visible=True)
            if not sel:
                raise GatewayError("auth_required","Chưa thấy dấu hiệu phiên đăng nhập hợp lệ. Hoàn tất đăng nhập hoặc kiểm tra selector.")
        verified=bool(self.s.ready_selector and self.s.workspace_url and self.s.valid_url(self.s.workspace_url))
        state=await ctx.storage_state(indexed_db=True)
        await browser.close()
        self.login.pop(aid,None)
        self.login_submitted.discard(aid)
        self.otp_submitted.discard(aid)
        return state,verified

    async def close_login(self,aid):
        item=self.login.pop(aid,None)
        self.login_submitted.discard(aid)
        self.otp_submitted.discard(aid)
        if item:
            await item[0].close()

    async def verify(self,aid,state):
        if aid in self.login or aid in self.active:
            raise GatewayError("busy","Đang có phiên hoặc job sử dụng tài khoản.")
        if not state or not self.s.capabilities()["verify_session"]:
            raise GatewayError("not_configured","Thiếu phiên hoặc selector xác minh.")
        browser=await self._browser(self.s.generation_headless)
        try:
            context=await browser.new_context(storage_state=state)
            page=await context.new_page()
            await page.goto(self.s.workspace_url,wait_until="domcontentloaded",timeout=45000)
            await self._guard(page)
            sel,_=await self._wait_first(page,self.s.ready_selector,self.s.ready_fallbacks,timeout=15000)
            if not sel: raise GatewayError("auth_required","Không xác nhận được phiên đã đăng nhập.")
            await self._guard(page)
            return await context.storage_state(indexed_db=True)
        finally:
            await browser.close()

    async def _open_new_side_chat(self,page):
        if not (self.s.new_chat_selector or self.s.new_chat_fallbacks or self.s.new_chat_url):
            return
        soft_ok=False
        try:
            soft_ok=bool(await page.evaluate(_SOFT_NEW_THREAD_JS))
        except Exception:
            soft_ok=False
        if soft_ok:
            await page.wait_for_timeout(800)
        if "/thread/new" not in page.url:
            sel,loc=await self._pick_selector(page,self.s.new_chat_selector,self.s.new_chat_fallbacks,visible=True)
            if sel:
                try:
                    await loc.first.click(timeout=10000)
                    await page.wait_for_timeout(1200)
                except Exception:
                    pass
        if "/thread/new" not in page.url and self.s.new_chat_url and self.s.valid_url(self.s.new_chat_url):
            await page.goto(self.s.new_chat_url,wait_until="domcontentloaded",timeout=45000)
        await self._wait_first(page,self.s.ready_selector,self.s.ready_fallbacks,timeout=15000)

    async def _results(self,p,mode):
        # Read rendered media elements only. Do not inspect private requests or credentials.
        for sel in self._candidates(mode.result_selector,mode.result_fallbacks):
            try:
                vals=await p.locator(sel).evaluate_all(
                    "(els, attr) => els.map(e => e.getAttribute(attr) || (attr === 'src' ? (e.currentSrc || e.src) : '') || '').filter(Boolean)",
                    mode.result_attribute
                )
                if vals:return vals
            except Exception:
                continue
        return []

    async def _try_fullres_image(self,page,fallback_url):
        try:
            opened=await page.evaluate(_OPEN_FULLRES_PREVIEW_JS)
            if not opened:return fallback_url
            for _ in range(10):
                await page.wait_for_timeout(300)
                best=await page.evaluate(_VIEWER_FULLRES_IMG_JS)
                if best and best.get("src"):
                    return best["src"]
            return fallback_url
        except Exception:
            return fallback_url
        finally:
            try:
                if not await page.evaluate(_CLOSE_FULLRES_VIEWER_JS):
                    await page.keyboard.press("Escape")
            except Exception:
                pass

    async def _download(self,context,page,raw,path,kind):
        limit=self.s.max_media_mb*1024*1024
        mime=""
        if raw.startswith("data:"):
            head,encoded=raw.split(",",1)
            if ";base64" not in head or len(encoded)>limit*1.4:
                raise GatewayError("download_error","Dữ liệu media không hợp lệ hoặc quá lớn.")
            mime=head[5:].split(";")[0]
            data=base64.b64decode(encoded,validate=True)
        elif raw.startswith("blob:"):
            record=await page.evaluate("""async ([url,max]) => {
                const r=await fetch(url);const b=await r.blob();
                if(b.size>max) throw Error('too large');
                return await new Promise((resolve,reject)=>{const f=new FileReader();
                f.onerror=reject;f.onload=()=>resolve({data:f.result,mime:b.type});f.readAsDataURL(b)});
            }""",[raw,limit])
            mime=record["mime"];data=base64.b64decode(record["data"].split(",",1)[1],validate=True)
        else:
            url=urljoin(page.url,raw)
            if not self.s.valid_url(url,media=True):
                raise GatewayError("media_host","URL media không thuộc domain đã cấu hình. Kiểm tra domain chính thức trước khi cho phép.")
            r=await context.request.get(url,timeout=60000,max_redirects=0)
            if not r.ok:raise GatewayError("download_error","Không tải được media qua URL hiển thị.")
            mime=r.headers.get("content-type","").split(";")[0]
            size=r.headers.get("content-length")
            if size and int(size)>limit:raise GatewayError("download_error","Media vượt giới hạn kích thước.")
            data=await r.body()
        if not data or len(data)>limit:raise GatewayError("download_error","File rỗng hoặc vượt giới hạn.")
        temp=path.parent/(".raw-"+uuid4().hex+".tmp")
        temp.write_bytes(data)
        try:
            return save_result_file(temp,path,kind,self.s.max_media_mb)
        except ResultFileError as err:
            raise GatewayError("download_error",str(err))
        finally:
            temp.unlink(missing_ok=True)

    async def _download_via_ui(self,page,mode,path,kind):
        open_sel,open_loc=await self._pick_selector(page,mode.download_open_selector,mode.download_open_fallbacks,visible=True)
        if not open_sel:
            raise GatewayError("download_error","Không tìm thấy nút mở preview để tải.")
        temp=path.parent/(".ui-"+uuid4().hex+".download")
        try:
            await open_loc.last.click(timeout=10000)
            await page.wait_for_timeout(800)
            if mode.download_more_selector:
                more_sel,more_loc=await self._pick_selector(page,mode.download_more_selector,visible=True)
                if more_sel:
                    await more_loc.first.click(timeout=8000)
                    await page.wait_for_timeout(500)
            act_sel,act_loc=await self._wait_first(page,mode.download_action_selector,mode.download_action_fallbacks,timeout=8000)
            if not act_sel:
                raise GatewayError("download_error","Không tìm thấy nút Save/Download trong modal.")
            async with page.expect_download(timeout=20000) as dl_info:
                await act_loc.first.click(timeout=8000)
            dl=await dl_info.value
            await dl.save_as(str(temp))
            return save_result_file(temp,path,kind,self.s.max_media_mb)
        except ResultFileError as err:
            raise GatewayError("download_error",str(err))
        finally:
            temp.unlink(missing_ok=True)
            try:await page.keyboard.press("Escape")
            except Exception:pass

    async def _capture_download(self,jid,kind,download,path):
        temp=path.parent/("."+jid+"-"+uuid4().hex+".download")
        try:
            await download.save_as(str(temp))
            out,mime=save_result_file(temp,path,kind,self.s.max_media_mb)
            self.capture_done.add(jid)
            self.capture_events.append((jid,out,mime,"Đã nhận file Download từ cửa sổ Muse."))
        except ResultFileError as err:
            self.capture_events.append((jid,None,None,str(err)))
        except asyncio.CancelledError:
            raise
        except Exception:
            self.capture_events.append((jid,None,None,"Không nhận được file tải xuống. Có thể nhập file thủ công."))
        finally:
            temp.unlink(missing_ok=True)
            self.capture_tasks.pop(jid,None)

    def drain_downloads(self):
        events=self.capture_events[:];self.capture_events.clear()
        return events

    async def fetch_quota(self,aid,state):
        if aid in self.login or aid in self.active:
            raise GatewayError("busy","Đang có phiên hoặc job sử dụng tài khoản.")
        if not state:
            raise GatewayError("auth_required","Chưa có phiên đăng nhập.")
        target=self.s.workspace_url or self.s.auth_url
        if not self.s.valid_url(target):
            raise GatewayError("not_configured","URL kiểm tra không hợp lệ.")
        browser=await self._browser(self.s.generation_headless)
        try:
            context=await browser.new_context(storage_state=state)
            page=await context.new_page()
            await page.goto(target,wait_until="domcontentloaded",timeout=45000)
            await self._guard(page)
            ready_sel,_=await self._wait_first(page,self.s.ready_selector,self.s.ready_fallbacks,timeout=15000)
            if not ready_sel:
                raise GatewayError("auth_required","Không xác nhận được phiên đăng nhập trên trang Muse.")
            await page.wait_for_timeout(1200)

            async def click_js(js):
                deadline=asyncio.get_running_loop().time()+8.0
                while asyncio.get_running_loop().time()<deadline:
                    pt=await page.evaluate(js)
                    if pt:
                        await page.mouse.click(pt["x"],pt["y"])
                        return True
                    await asyncio.sleep(0.25)
                return False

            if not await click_js(_QUOTA_SETTINGS_ENTRY_JS):
                raise GatewayError("provider_error","Không tìm thấy nút Settings trên giao diện Muse.")
            if not await click_js(_QUOTA_MENU_ITEM_JS):
                raise GatewayError("provider_error","Không tìm thấy mục Settings trong menu.")

            parsed={"found":False}
            deadline=asyncio.get_running_loop().time()+12.0
            while asyncio.get_running_loop().time()<deadline:
                txt=await page.evaluate(_QUOTA_DIALOG_TEXT_JS)
                parsed=parse_usage_text(txt)
                if parsed["found"]:
                    break
                await asyncio.sleep(0.3)

            try:await page.keyboard.press("Escape")
            except Exception:pass
            new_state=await context.storage_state(indexed_db=True)
            return parsed,new_state
        finally:
            await browser.close()

    async def inspect_selectors(self,aid,state):
        if aid in self.login or aid in self.active:
            raise GatewayError("busy","Đang có phiên hoặc job sử dụng tài khoản.")
        if not state:
            raise GatewayError("auth_required","Chưa có phiên đăng nhập.")
        target=self.s.workspace_url or self.s.auth_url
        if not self.s.valid_url(target):
            raise GatewayError("not_configured","URL kiểm tra không hợp lệ.")
        browser=await self._browser(self.s.generation_headless)
        try:
            context=await browser.new_context(storage_state=state)
            page=await context.new_page()
            await page.goto(target,wait_until="domcontentloaded",timeout=45000)
            await self._guard(page)
            ready_sel,_=await self._wait_first(page,self.s.ready_selector,self.s.ready_fallbacks,timeout=15000)
            if not ready_sel:
                raise GatewayError("auth_required","Không xác nhận được phiên đăng nhập trên trang Muse.")
            await page.wait_for_timeout(1500)

            async def probe(name, primary, fallbacks=None):
                cands=self._candidates(primary,fallbacks)
                if not cands:
                    return {"name":name,"primary":primary,"matched":None,"count":0,"visible":False,"used_fallback":False,"ok":False}
                for idx,sel in enumerate(cands):
                    try:
                        loc=page.locator(sel)
                        cnt=await loc.count()
                        if cnt>0:
                            vis=await loc.first.is_visible()
                            return {"name":name,"primary":primary,"matched":sel,"count":cnt,"visible":vis,"used_fallback":idx>0,"ok":True}
                    except Exception:
                        continue
                return {"name":name,"primary":primary,"matched":None,"count":0,"visible":False,"used_fallback":False,"ok":False}

            prompt_check=await probe("prompt",self.s.image.prompt_selector,self.s.image.prompt_fallbacks)
            typed_probe=False
            if prompt_check["ok"] and prompt_check["matched"]:
                try:
                    loc=page.locator(prompt_check["matched"]).first
                    if not (await loc.input_value(timeout=1000)).strip():
                        await loc.fill("test",timeout=2000)
                        await page.wait_for_timeout(300)
                        typed_probe=True
                except Exception:
                    pass
            submit_check=await probe("submit",self.s.image.submit_selector,self.s.image.submit_fallbacks)
            if typed_probe and prompt_check["matched"]:
                try:await page.locator(prompt_check["matched"]).first.fill("",timeout=2000)
                except Exception:pass
            checks=[
                await probe("ready",self.s.ready_selector,self.s.ready_fallbacks),
                await probe("new_chat",self.s.new_chat_selector,self.s.new_chat_fallbacks),
                prompt_check,
                submit_check,
                await probe("reference",self.s.image.reference_selector,self.s.image.reference_fallbacks),
                await probe("image_result",self.s.image.result_selector,self.s.image.result_fallbacks),
                await probe("video_result",self.s.video.result_selector,self.s.video.result_fallbacks),
                await probe("image_download_open",self.s.image.download_open_selector,self.s.image.download_open_fallbacks),
                await probe("video_download_open",self.s.video.download_open_selector,self.s.video.download_open_fallbacks),
            ]

            side_chat_ok=False
            side_chat_url=""
            if self.s.new_chat_selector or self.s.new_chat_url:
                await self._open_new_side_chat(page)
                side_chat_url=page.url
                sc_ready,_=await self._pick_selector(page,self.s.ready_selector,self.s.ready_fallbacks,visible=True)
                side_chat_ok=bool(sc_ready and ("/thread/new" in side_chat_url or self.s.new_chat_selector))

            new_state=await context.storage_state(indexed_db=True)
            core_ok=all(c["ok"] for c in checks if c["name"] in ("ready","prompt","submit"))
            return {
                "ok":core_ok and (side_chat_ok if (self.s.new_chat_selector or self.s.new_chat_url) else True),
                "url":target,
                "side_chat_ok":side_chat_ok,
                "side_chat_url":side_chat_url,
                "checks":checks,
                "state":new_state,
            }
        finally:
            await browser.close()

    async def generate(self,aid,state,job,inputs,path,on_thread=None):
        kind=job["kind"];mode=getattr(self.s,kind)
        if not self.s.capabilities().get(kind):
            raise GatewayError("not_configured","Chưa cấu hình selector tạo "+kind+".")
        if aid in self.login or aid in self.active:
            raise GatewayError("busy","Tài khoản đang được sử dụng.")
        if not state:raise GatewayError("auth_required","Chưa có phiên đăng nhập.")
        self.active.add(aid)
        browser=None
        keep_open=False
        try:
            browser=await self._browser(self.s.generation_headless if mode.result_selector else False)
            context=await browser.new_context(storage_state=state,accept_downloads=True)
            p=await context.new_page()
            denied=False
            capture_armed=False
            jid=job["id"]
            def attach_download(page):
                def on_download(download):
                    if not capture_armed or denied or jid in self.capture_done or jid in self.capture_tasks:
                        return
                    if not (self.s.valid_url(page.url) or self.s.valid_url(page.url,media=True)):
                        return
                    self.capture_tasks[jid]=asyncio.create_task(self._capture_download(jid,kind,download,path))
                page.on("download",on_download)
            if not mode.result_selector:
                attach_download(p)
                context.on("page",attach_download)
            def on_response(response):
                nonlocal denied
                if response.status==429 and self.s.valid_url(response.url):
                    denied=True
            p.on("response",on_response)

            resume_url=job.get("thread_url") or ""
            resuming=bool(resume_url and self.s.valid_url(resume_url) and self._is_thread_url(resume_url))
            target_url=resume_url if resuming else mode.page_url
            await p.goto(target_url,wait_until="domcontentloaded",timeout=45000)
            await self._guard(p,mode.limit_selector)
            ready_sel,_=await self._wait_first(p,self.s.ready_selector,self.s.ready_fallbacks,timeout=15000)
            if not ready_sel:raise GatewayError("auth_required","Không xác nhận được phiên đăng nhập tại trang tạo media.")
            await self._guard(p,mode.limit_selector)
            if denied:raise GatewayError("limited","Muse trả HTTP 429. Dừng yêu cầu.")

            baseline=set()
            base_agent_count=0
            if not resuming:
                await self._open_new_side_chat(p)
                opts=job["options"]
                if inputs:
                    ref_sel,ref_loc=await self._pick_selector(p,mode.reference_selector,mode.reference_fallbacks,visible=False)
                    if not ref_sel:raise GatewayError("not_configured","Chưa xác minh ô tải ảnh tham chiếu.")
                    await ref_loc.first.set_input_files([str(x) for x in inputs],timeout=15000)
                    await p.wait_for_timeout(800)
                if kind=="text":
                    prompt=job["prompt"]
                else:
                    prompt=("Hãy tạo một ảnh theo yêu cầu sau: " if kind=="image" else "Hãy tạo một video theo yêu cầu sau: ")+job["prompt"]
                for option,selector in (("ratio",mode.ratio_selector),("duration",mode.duration_selector)):
                    if opts.get(option):
                        if selector:
                            await p.locator(selector).first.select_option(str(opts[option]),timeout=10000)
                        else:
                            prompt += ("\nTỷ lệ khung hình mong muốn: " if option=="ratio" else "\nThời lượng mong muốn (giây): ")+str(opts[option])
                prompt_sel,prompt_loc=await self._pick_selector(p,mode.prompt_selector,mode.prompt_fallbacks,visible=True)
                if not prompt_sel:raise GatewayError("provider_error","Không tìm thấy ô nhập prompt.")
                composer=prompt_loc.first
                await composer.fill(prompt,timeout=15000)
                await self._guard(p,mode.limit_selector)
                if denied:raise GatewayError("limited","Muse báo hết hạn mức.")
                baseline=set(await self._results(p,mode)) if mode.result_selector else set()
                try:
                    cs=await p.evaluate(_CHAT_STATE_JS)
                    base_agent_count=cs.get("agentCount",0)
                except Exception:
                    base_agent_count=0
                before=await p.get_by_text(prompt,exact=True).count()
                capture_armed=not bool(mode.result_selector)
                submit_sel,submit_loc=await self._wait_first(p,mode.submit_selector,mode.submit_fallbacks,timeout=5000)
                if not submit_sel:raise GatewayError("provider_error","Không tìm thấy nút gửi yêu cầu.")
                await submit_loc.first.click(timeout=15000)
                if not mode.result_selector:
                    confirmed=False
                    deadline=asyncio.get_running_loop().time()+20
                    while asyncio.get_running_loop().time()<deadline:
                        if denied:raise GatewayError("limited","Muse trả HTTP 429. Đã dừng.")
                        await self._guard(p,mode.limit_selector)
                        if await self._visible(p,mode.error_selector):
                            raise GatewayError("provider_error","Muse báo lỗi gửi yêu cầu.")
                        try:
                            empty=(await composer.input_value(timeout=1000)).strip()==""
                            new_message=await p.get_by_text(prompt,exact=True).count()>before
                            if empty and new_message:
                                confirmed=True;break
                        except Exception:pass
                        await asyncio.sleep(.5)
                    new_state=await context.storage_state(indexed_db=True)
                    self.reviews[aid]=(browser,context,p,lambda: denied,mode.limit_selector,jid)
                    self.review_confirmed[aid]=confirmed
                    keep_open=True
                    return None,None,new_state

            end=asyncio.get_running_loop().time()+mode.seconds
            thread_saved=resuming
            last_text=""
            stable_text_polls=0
            while asyncio.get_running_loop().time()<end:
                if denied:raise GatewayError("limited","Muse trả HTTP 429. Đã tạm dừng; không chuyển tài khoản.")
                await self._guard(p,mode.limit_selector)
                if await self._visible(p,mode.error_selector):
                    raise GatewayError("provider_error","Giao diện Muse báo lỗi tạo media.")
                if not thread_saved and self._is_thread_url(p.url):
                    thread_saved=True
                    if on_thread:
                        on_thread(p.url)

                # Inspect chat state & auto-deny any inline approval card so Muse won't stall.
                cs={}
                try:
                    cs=await p.evaluate(_CHAT_STATE_JS)
                    if cs.get("approval"):
                        await p.evaluate(_DENY_APPROVALS_JS)
                except Exception:
                    cs={}

                # Check for quota hints in the newest assistant text.
                newest_txt=(cs.get("lastText") or "").lower()
                if cs.get("agentCount",0)>base_agent_count and any(h in newest_txt for h in _QUOTA_HINTS):
                    raise GatewayError("limited","Muse thông báo hết hạn mức; đã dừng.")

                if kind=="text":
                    if cs.get("agentCount",0)>base_agent_count and cs.get("lastText") and not cs.get("generating"):
                        if cs["lastText"]==last_text:
                            stable_text_polls+=1
                        else:
                            last_text=cs["lastText"]
                            stable_text_polls=1
                        if stable_text_polls>=2:
                            self.text_results[jid]=last_text
                            return None,"text/plain",await context.storage_state(indexed_db=True)
                    else:
                        stable_text_polls=0
                    await asyncio.sleep(1.0)
                    continue

                fresh=[u for u in await self._results(p,mode) if u not in baseline]
                if not fresh:
                    # Fallback: check media/attachment links inside the last assistant bubble.
                    try:
                        bubble_links=[u for u in await p.evaluate(_LAST_BUBBLE_MEDIA_JS) if u not in baseline]
                        if bubble_links:
                            fresh=bubble_links
                    except Exception:
                        pass
                if fresh:
                    target_media=fresh[-1]
                    if kind=="image":
                        target_media=await self._try_fullres_image(p,target_media)
                    try:
                        out,mime=await self._download(context,p,target_media,path,kind)
                    except GatewayError:
                        if mode.download_open_selector and mode.download_action_selector:
                            out,mime=await self._download_via_ui(p,mode,path,kind)
                        else:
                            raise
                    return out,mime,await context.storage_state(indexed_db=True)
                await asyncio.sleep(2)
            raise GatewayError("timeout","Hết thời gian chờ kết quả mới. Không tự gửi lại yêu cầu.")
        except GatewayError:raise
        except (ValueError,binascii.Error):raise GatewayError("download_error","Không xử lý được dữ liệu media.")
        except Exception:raise GatewayError("provider_error","Luồng trình duyệt không hoàn tất. Kiểm tra selector, phiên và UI Muse.")
        finally:
            if not keep_open:
                self.active.discard(aid)
                if browser:await browser.close()

    async def finish_review(self,aid):
        item=self.reviews.get(aid)
        if item and item[-1] in self.capture_tasks:
            raise GatewayError("busy","File đang được tải. Chờ hoàn tất trước khi đóng Muse.")
        item=self.reviews.pop(aid,None)
        self.review_confirmed.pop(aid,None)
        self.active.discard(aid)
        if not item:
            raise GatewayError("auth_required","Cửa sổ theo dõi không còn. Kiểm tra lại phiên trước khi gửi job mới.")
        browser,ctx,page,is_limited,limit_selector,jid=item
        try:
            if is_limited():
                raise GatewayError("limited","Muse báo 429 trong khi theo dõi. Tạm dừng tài khoản.")
            await self._guard(page,limit_selector)
            sel,_=await self._pick_selector(page,self.s.ready_selector,self.s.ready_fallbacks,visible=True)
            if not sel:
                raise GatewayError("auth_required","Cần xác minh lại phiên.")
            return await ctx.storage_state(indexed_db=True)
        except GatewayError:raise
        except Exception:raise GatewayError("auth_required","Cửa sổ đã đóng hoặc phiên không còn; kiểm tra lại.")
        finally:
            try:await browser.close()
            except Exception:pass

    async def shutdown(self):
        # A shutdown can interrupt a browser download; manual import remains available.
        tasks=list(self.capture_tasks.values())
        for task in tasks:task.cancel()
        if tasks:await asyncio.gather(*tasks,return_exceptions=True)
        for aid in list(self.reviews):
            try:await self.finish_review(aid)
            except Exception:pass
        for aid in list(self.login): await self.close_login(aid)
        if self.pw:await self.pw.stop()
