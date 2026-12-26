from __future__ import annotations
import asyncio, csv, hmac, inspect, io, os, re, shutil, sqlite3, uuid
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from fastapi import FastAPI, Header, Depends, HTTPException, Request, UploadFile, File, Form, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, Field, SecretStr
from .browser import BrowserProvider, GatewayError
from .config import Settings, load_settings
from .store import Store
from .result_files import save_result_file,ResultFileError
from .openai_api import build_v1_router

ROOT=Path(__file__).resolve().parent.parent
EMAIL=re.compile(r"^[^\s@,;]+@[^\s@,;]+\.[^\s@,;]+$")
MAX_UPLOAD=20*1024*1024

class AccountInput(BaseModel):
    email:str=Field(min_length=3,max_length=254)
    label:str=Field(default="",max_length=80)
class ImportInput(BaseModel):
    emails:str=Field(min_length=1,max_length=30000)
class Credentials(BaseModel):
    password:SecretStr
class OTP(BaseModel):
    code:SecretStr

def image_ext(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):return ".png"
    if data.startswith(b"\xff\xd8\xff"):return ".jpg"
    if data[:4]==b"RIFF" and data[8:12]==b"WEBP":return ".webp"
    return None

def public_job(job):
    if not job:return None
    return {k:job[k] for k in ("id","account_id","kind","prompt","options","status","message","created","updated","mime")} | {
        "result":f"/api/jobs/{job['id']}/result" if job["status"]=="completed" and job["output"] else None,
        "media_url":f"/v1/media/{job['output']}" if job["status"]=="completed" and job["output"] else None,
        "text":job.get("text_output") or None,
        "thread_url":job.get("thread_url") or None,
    }

def create_app(data_dir:Path|None=None, settings:Settings|None=None, provider=None):
    data_dir=data_dir or Path(os.getenv("MUSE_DATA_DIR",ROOT/"data"))
    settings=settings or load_settings(Path(os.getenv("MUSE_CONFIG",ROOT/"muse-selectors.json")))
    store=Store(data_dir)
    browser=provider or BrowserProvider(settings)
    account_locks:dict[str,asyncio.Lock]={}
    wake=asyncio.Event()

    def lock(aid):return account_locks.setdefault(aid,asyncio.Lock())

    async def worker():
        while True:
            # Native browser downloads may finish after a submitted-only job.
            drain=getattr(browser,"drain_downloads",None)
            if drain:
                for jid,out,mime,message in drain():
                    j=store.job(jid)
                    if j and j["status"] in ("submitted","submitted_unverified"):
                        if out:store.set_job(jid,"completed",message,out.name,mime)
                        else:store.set_job(jid,j["status"],message)
                    elif out:
                        out.unlink(missing_ok=True)
            job=store.claim()
            if not job:
                wake.clear()
                try:await asyncio.wait_for(wake.wait(),timeout=2)
                except asyncio.TimeoutError:pass
                continue
            aid=job["account_id"];jid=job["id"]
            try:
                async with lock(aid):
                    acc=store.account(aid)
                    if acc["status"]!="ready":
                        raise GatewayError("auth_required","Tài khoản chưa sẵn sàng.")
                    state=store.load_session(aid)
                    inputs=[store.root/"uploads"/jid/x for x in job["inputs"]]
                    if not all(p.is_file() for p in inputs):
                        raise GatewayError("missing_input","Tài nguyên đầu vào không còn.")
                    gen_kw={}
                    if "on_thread" in inspect.signature(browser.generate).parameters:
                        gen_kw["on_thread"]=lambda url:store.set_job_thread(jid,url)
                    out,mime,new_state=await browser.generate(aid,state,job,inputs,store.root/"outputs"/jid,**gen_kw)
                    if new_state is not None:store.save_session(aid,new_state,True)
                    if job["kind"]=="text" and mime=="text/plain":
                        text_out=getattr(browser,"text_results",{}).pop(jid,"")
                        store.set_job(jid,"completed","Đã nhận phản hồi văn bản.",None,"text/plain",text_output=text_out)
                    elif out is None:
                        confirmed=bool(getattr(browser,"review_confirmed",{}).get(aid))
                        msg=("Đã thấy tin nhắn trên Muse." if confirmed else "Đã bấm Send nhưng chưa xác minh tin nhắn mới.")+" Khi Muse tạo xong, bấm Download tại cửa sổ Muse để Gateway nhận file; hoặc nhập file đã tải."
                        store.set_account(aid,"review",msg)
                        store.set_job(jid,"submitted" if confirmed else "submitted_unverified",msg)
                    else:
                        store.set_job(jid,"completed","Đã nhận media.",out.name,mime)
            except asyncio.CancelledError:
                store.set_job(jid,"interrupted","Job bị gián đoạn; không tự gửi lại.");raise
            except GatewayError as e:
                if e.code in ("limited","auth_required"):
                    status="limited" if e.code=="limited" else "needs_auth"
                    store.set_account(aid,status,e.message)
                    store.pause_queued_for_account(aid,e.message)
                    store.set_job(jid,"paused",e.message)
                else:
                    store.set_job(jid,"failed",e.message)
            except Exception:
                store.set_job(jid,"failed","Lỗi xử lý nội bộ. Kiểm tra cấu hình và nhật ký tổng quan.")
            finally:
                current=store.job(jid)
                # Keep paused/interrupted inputs for manual review; no automatic resubmission.
                if current and current["status"] not in ("paused","interrupted"):
                    shutil.rmtree(store.root/"uploads"/jid,ignore_errors=True)

    @asynccontextmanager
    async def lifespan(app):
        task=asyncio.create_task(worker())
        print("\nMuse Gateway local admin: http://127.0.0.1:8765")
        print(f"Admin token được lưu cục bộ tại: {store.root/'admin.token'}")
        print("Đọc file này trên máy của bạn; không gửi token qua chat.\n")
        yield
        task.cancel()
        with suppress(asyncio.CancelledError):await task
        await browser.shutdown()

    app=FastAPI(title="Muse Gateway",version="0.3.0",lifespan=lifespan,
                docs_url="/docs",redoc_url=None)
    app.state.store=store
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=["127.0.0.1","localhost","[::1]","testserver"])
    @app.middleware("http")
    async def local_only(request:Request,call_next):
        origin=request.headers.get("origin")
        if origin and origin not in ("http://127.0.0.1:8765","http://localhost:8765","http://testserver"):
            return JSONResponse({"detail":"Origin không được phép."},status_code=403)
        response=await call_next(request)
        response.headers["Cache-Control"]="no-store"
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["Referrer-Policy"]="no-referrer"
        response.headers["X-Frame-Options"]="DENY"
        if request.url.path != "/docs":
            response.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request,exc):
        # Do not echo invalid input; it can include credentials.
        return JSONResponse({"detail":"Dữ liệu yêu cầu không hợp lệ."},status_code=422)
    @app.exception_handler(GatewayError)
    async def provider_error(request,exc):
        status=429 if exc.code=="limited" else 409 if exc.code in ("auth_required","busy","no_login") else 503
        return JSONResponse({"detail":exc.message,"code":exc.code},status_code=status)

    async def auth(authorization:str|None=Header(default=None)):
        expected="Bearer "+store.admin_token
        if authorization is None or not hmac.compare_digest(authorization,expected):
            raise HTTPException(401,"Cần token quản trị cục bộ.")
    secured=[Depends(auth)]

    def get_account(aid):
        a=store.account(aid)
        if not a:raise HTTPException(404,"Không tìm thấy tài khoản.")
        return a
    def account_busy(aid):
        with store.connect() as db:
            return db.execute("SELECT 1 FROM jobs WHERE account_id=? AND status='processing'",(aid,)).fetchone() is not None

    @app.get("/health")
    def health():return {"ok":True,"service":"muse-gateway","mode":"local"}

    @app.get("/")
    def home():return FileResponse(ROOT/"static"/"index.html")

    @app.get("/api/capabilities",dependencies=secured)
    def capabilities():return settings.capabilities() | {"config_file":"muse-selectors.json","provider":"browser-ui","live_tested":bool(settings.image.result_selector and settings.video.result_selector and settings.new_chat_selector)}

    @app.get("/api/accounts",dependencies=secured)
    def accounts():return store.accounts()

    @app.post("/api/accounts",dependencies=secured)
    def add_account(body:AccountInput):
        email=body.email.strip()
        if not EMAIL.fullmatch(email):raise HTTPException(400,"Email không hợp lệ.")
        try:return store.add_account(email,body.label.strip())
        except sqlite3.IntegrityError:raise HTTPException(409,"Email đã có trong danh sách.")

    @app.post("/api/accounts/import",dependencies=secured)
    def import_accounts(body:ImportInput):
        # Email only; reject columns that might contain secrets.
        result={"added":0,"skipped":0}
        for raw in body.emails.splitlines():
            email=raw.strip()
            if not email:continue
            if not EMAIL.fullmatch(email):
                result["skipped"]+=1;continue
            try:
                store.add_account(email,email)
                result["added"]+=1
            except sqlite3.IntegrityError:result["skipped"]+=1
        return result

    @app.post("/api/accounts/{aid}/connect",dependencies=secured)
    async def connect_account(aid:str):
        get_account(aid)
        if account_busy(aid):raise HTTPException(409,"Tài khoản đang có job xử lý.")
        async with lock(aid):
            # Don't use reconnection to reset an upstream limit.
            if get_account(aid)["status"]=="review":raise HTTPException(409,"Kết thúc theo dõi job trước.")
            if get_account(aid)["status"]=="limited":raise HTTPException(429,"Tài khoản đang bị giới hạn; chờ nhà cung cấp xác nhận hết giới hạn.")
            store.set_account(aid,"connecting","Đăng nhập trong cửa sổ Muse chính thức.")
            try:await browser.open_login(aid,store.load_session(aid))
            except GatewayError as e:
                store.set_account(aid,"unverified",e.message);raise
            return get_account(aid)

    @app.post("/api/accounts/{aid}/credentials",dependencies=secured)
    async def credentials(aid:str,body:Credentials):
        acc=get_account(aid)
        if acc["status"]!="connecting":raise HTTPException(409,"Mở cửa sổ xác thực trước.")
        # No DB/file/log storage; official page only; one manual request per submission.
        async with lock(aid):
            await browser.fill_credentials(aid,acc["email"],body.password.get_secret_value())
        return {"ok":True,"message":"Đã thực hiện bước đăng nhập; kiểm tra cửa sổ Muse."}

    @app.post("/api/accounts/{aid}/otp",dependencies=secured)
    async def otp(aid:str,body:OTP):
        acc=get_account(aid)
        if acc["status"]!="connecting":raise HTTPException(409,"Mở cửa sổ xác thực trước.")
        value=body.code.get_secret_value()
        if not re.fullmatch(r"[A-Za-z0-9]{4,12}",value):raise HTTPException(400,"Mã OTP không hợp lệ.")
        async with lock(aid):await browser.fill_otp(aid,value)
        return {"ok":True,"message":"Đã gửi mã đến trang Muse được cấu hình."}

    @app.post("/api/accounts/{aid}/confirm",dependencies=secured)
    async def confirm(aid:str):
        acc=get_account(aid)
        if acc["status"]!="connecting":raise HTTPException(409,"Chưa mở cửa sổ xác thực.")
        async with lock(aid):
            state,verified=await browser.finish_login(aid)
            store.save_session(aid,state,verified)
            if verified:wake.set()
        return get_account(aid)

    @app.post("/api/accounts/{aid}/check",dependencies=secured)
    async def check(aid:str):
        acc=get_account(aid)
        if account_busy(aid):raise HTTPException(409,"Đang có job xử lý.")
        if acc["status"]=="connecting":raise HTTPException(409,"Hoàn tất cửa sổ xác thực trước.")
        if acc["status"]=="review":raise HTTPException(409,"Kết thúc theo dõi job trước.")
        if acc["status"]=="limited":raise HTTPException(429,"Đang giới hạn. Chờ nhà cung cấp gỡ giới hạn; không tự đổi tài khoản.")
        async with lock(aid):
            try:
                state=await browser.verify(aid,store.load_session(aid))
                store.save_session(aid,state,True);wake.set()
            except GatewayError as e:
                if e.code in ("limited","auth_required"):
                    store.set_account(aid,"limited" if e.code=="limited" else "needs_auth",e.message)
                    store.pause_queued_for_account(aid,e.message)
                raise
        return get_account(aid)

    @app.post("/api/accounts/{aid}/ack-limit-reset",dependencies=secured)
    def acknowledge_limit(aid:str):
        # Only after operator verified the limit reset with the provider.
        acc=get_account(aid)
        if acc["status"]!="limited":raise HTTPException(409,"Tài khoản không ở trạng thái giới hạn.")
        store.set_account(aid,"unverified","Admin xác nhận đã kiểm tra việc gỡ giới hạn. Cần kiểm tra lại phiên.")
        return get_account(aid)

    @app.post("/api/accounts/{aid}/quota",dependencies=secured)
    async def check_quota(aid:str):
        acc=get_account(aid)
        if account_busy(aid):raise HTTPException(409,"Đang có job xử lý.")
        if acc["status"] in ("connecting","review"):raise HTTPException(409,"Hoàn tất thao tác hiện tại trước.")
        state=store.load_session(aid)
        if not state:raise HTTPException(409,"Chưa có phiên đăng nhập.")
        async with lock(aid):
            try:
                quota,new_state=await browser.fetch_quota(aid,state)
                if new_state:
                    store.save_session(aid,new_state,acc["status"]=="ready")
                store.set_account_quota(aid,quota)
                return get_account(aid)
            except GatewayError as e:
                if e.code in ("limited","auth_required"):
                    store.set_account(aid,"limited" if e.code=="limited" else "needs_auth",e.message)
                    store.pause_queued_for_account(aid,e.message)
                raise

    @app.post("/api/accounts/{aid}/test-selectors",dependencies=secured)
    async def test_selectors(aid:str):
        acc=get_account(aid)
        if account_busy(aid):raise HTTPException(409,"Đang có job xử lý.")
        if acc["status"] in ("connecting","review"):raise HTTPException(409,"Hoàn tất thao tác hiện tại trước.")
        if acc["status"]=="limited":raise HTTPException(429,"Tài khoản đang bị giới hạn.")
        state=store.load_session(aid)
        if not state:raise HTTPException(409,"Chưa có phiên đăng nhập.")
        async with lock(aid):
            try:
                report=await browser.inspect_selectors(aid,state)
                new_state=report.pop("state",None)
                if new_state and report.get("ok"):
                    store.save_session(aid,new_state,True)
                    wake.set()
                return report
            except GatewayError as e:
                if e.code in ("limited","auth_required"):
                    store.set_account(aid,"limited" if e.code=="limited" else "needs_auth",e.message)
                    store.pause_queued_for_account(aid,e.message)
                raise

    @app.post("/api/accounts/{aid}/finish-review",dependencies=secured)
    async def finish_review(aid:str):
        if get_account(aid)["status"]!="review":raise HTTPException(409,"Không có job đang theo dõi.")
        async with lock(aid):
            try:
                state=await browser.finish_review(aid)
                store.save_session(aid,state,True)
                wake.set()
            except GatewayError as e:
                if e.code=="busy":raise
                status="limited" if e.code=="limited" else "needs_auth"
                store.set_account(aid,status,e.message)
                store.pause_queued_for_account(aid,e.message)
                raise
        return get_account(aid)

    @app.post("/api/accounts/{aid}/disconnect",dependencies=secured)
    async def disconnect(aid:str):
        a=get_account(aid)
        if a["status"]=="review":raise HTTPException(409,"Kết thúc theo dõi trước khi ngắt kết nối.")
        if account_busy(aid):raise HTTPException(409,"Đang có job xử lý.")
        async with lock(aid):
            await browser.close_login(aid)
            if a["status"]=="limited":
                raise HTTPException(429,"Không dùng ngắt kết nối để đặt lại hạn mức.")
            store.clear_session(aid)
            store.pause_queued_for_account(aid,"Tài khoản đã ngắt kết nối.")
        return get_account(aid)

    @app.get("/api/jobs",dependencies=secured)
    def jobs():return [public_job(j) for j in store.list_jobs()]

    @app.post("/api/jobs",dependencies=secured,status_code=202)
    async def create_job(account_id:str=Form(...),kind:str=Form(...),prompt:str=Form(...),
                         ratio:str=Form(""),duration:str=Form(""),images:list[UploadFile]|None=File(None),
                         idempotency_key:str|None=Header(default=None)):
        if kind not in ("image","video"):raise HTTPException(400,"Loại job không hợp lệ.")
        if not settings.capabilities().get(kind):raise HTTPException(503,f"Chưa cấu hình selector {kind}.")
        if not prompt.strip() or len(prompt)>12000:raise HTTPException(400,"Prompt không hợp lệ.")
        if ratio and ratio not in ("9:16","16:9","1:1","4:3","3:4"):raise HTTPException(400,"Tỷ lệ không hợp lệ.")
        if duration and (not duration.isdigit() or not 1<=int(duration)<=60):raise HTTPException(400,"Thời lượng không hợp lệ.")
        if kind=="image" and duration:raise HTTPException(400,"Ảnh không có thời lượng.")
        if idempotency_key and len(idempotency_key)>128:raise HTTPException(400,"Idempotency key quá dài.")
        if idempotency_key:
            previous=store.job_by_idem(idempotency_key)
            if previous:
                if previous["account_id"]!=account_id or previous["kind"]!=kind or previous["prompt"]!=prompt or previous["options"]!={"ratio":ratio,"duration":duration}:
                    raise HTTPException(409,"Idempotency key đã dùng cho job khác.")
                return public_job(previous)
        acc=get_account(account_id)
        if acc["status"]=="limited":raise HTTPException(429,"Kết nối đang giới hạn.")
        if acc["status"]!="ready" or not acc["has_session"]:raise HTTPException(409,"Tài khoản chưa xác minh.")
        images=images or []
        if len(images)>10:raise HTTPException(400,"Tối đa 10 ảnh.")
        if images and not getattr(settings,kind).reference_selector:raise HTTPException(503,"Chưa cấu hình ô ảnh tham chiếu.")
        jid=str(uuid.uuid4())
        folder=store.root/"uploads"/jid
        folder.mkdir()
        paths=[]
        try:
            for index,upload in enumerate(images):
                content=await upload.read(MAX_UPLOAD+1)
                if len(content)>MAX_UPLOAD:raise HTTPException(413,"Ảnh vượt quá 20 MB.")
                ext=image_ext(content)
                if not ext:raise HTTPException(400,"Chỉ nhận PNG, JPEG, WebP.")
                name=str(index)+ext
                (folder/name).write_bytes(content);paths.append(name)
            job=store.add_job(jid,account_id,kind,prompt,{"ratio":ratio,"duration":duration},paths,idempotency_key)
        except sqlite3.IntegrityError:
            shutil.rmtree(folder,ignore_errors=True)
            previous=store.job_by_idem(idempotency_key)
            if previous:return public_job(previous)
            raise
        except Exception:
            shutil.rmtree(folder,ignore_errors=True);raise
        finally:
            for f in images:await f.close()
        wake.set()
        return public_job(job)

    @app.get("/api/jobs/{jid}",dependencies=secured)
    def job_status(jid:str):
        job=store.job(jid)
        if not job:raise HTTPException(404,"Không tìm thấy job.")
        return public_job(job)

    @app.post("/api/jobs/{jid}/cancel",dependencies=secured)
    def cancel_job(jid:str):
        if not store.cancel_queued(jid):raise HTTPException(409,"Chỉ hủy được job chưa gửi hoặc đang tạm dừng.")
        shutil.rmtree(store.root/"uploads"/jid,ignore_errors=True)
        return public_job(store.job(jid))

    @app.post("/api/jobs/{jid}/import-result",dependencies=secured)
    async def import_result(jid:str,file:UploadFile=File(...)):
        """Operator explicitly selects the downloaded file for this already-submitted job."""
        job=store.job(jid)
        if not job:raise HTTPException(404,"Không tìm thấy job.")
        if job["status"] not in ("submitted","submitted_unverified"):
            raise HTTPException(409,"Chỉ nhập file cho job đã gửi và chưa có kết quả.")
        folder=store.root/"outputs"
        temp=folder/("."+jid+"-"+uuid.uuid4().hex+".upload")
        try:
            size=0
            max_bytes=settings.max_media_mb*1024*1024
            with temp.open("wb") as f:
                while True:
                    chunk=await file.read(1024*1024)
                    if not chunk:break
                    size+=len(chunk)
                    if size>max_bytes:raise HTTPException(413,"File vượt giới hạn dung lượng.")
                    f.write(chunk)
            current=store.job(jid)
            if current["status"] not in ("submitted","submitted_unverified"):
                raise HTTPException(409,"Job đã có kết quả.")
            try:out,mime=save_result_file(temp,folder/jid,job["kind"],settings.max_media_mb)
            except ResultFileError as e:raise HTTPException(400,str(e))
            store.set_job(jid,"completed","Đã nhận file thành phẩm do admin chọn.",out.name,mime)
            return public_job(store.job(jid))
        finally:
            temp.unlink(missing_ok=True)
            await file.close()

    @app.get("/api/jobs/{jid}/result",dependencies=secured)
    def result(jid:str):
        job=store.job(jid)
        if not job or job["status"]!="completed" or not job["output"]:
            raise HTTPException(404,"Chưa có kết quả.")
        p=(store.root/"outputs"/job["output"]).resolve()
        if p.parent!=(store.root/"outputs").resolve() or not p.is_file():
            raise HTTPException(404,"File không còn.")
        return FileResponse(p,media_type=job["mime"],filename=p.name)

    app.include_router(build_v1_router(store,settings,wake,auth,image_ext))
    app.mount("/static",StaticFiles(directory=ROOT/"static"),name="static")
    return app
