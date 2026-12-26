"""OpenAI-compatible /v1/* endpoints for MuseGateway."""
from __future__ import annotations
import asyncio, base64, json, mimetypes, shutil, time, uuid
from pathlib import Path
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.datastructures import UploadFile

class ChatCompletionBody(BaseModel):
    model: str = "muse-chat"
    messages: list[dict[str, Any]] = Field(min_length=1)
    stream: bool = False
    user: str | None = None

class ImageGenBody(BaseModel):
    prompt: str = Field(min_length=1, max_length=12000)
    model: str = "muse-image"
    size: str | None = None
    n: int = 1
    response_format: str = "url"
    image: str | list[str] | None = None

class VideoCreateBody(BaseModel):
    prompt: str = Field(min_length=1, max_length=12000)
    model: str = "muse-video"
    size: str | None = None
    seconds: int | None = None
    duration: int | None = None
    image: str | None = None
    input_reference: str | None = None

def _public_base(request: Request) -> str:
    return str(request.base_url).rstrip("/")

def _pick_ready_account(store) -> dict[str, Any]:
    for acc in store.accounts():
        if acc["status"] == "ready" and acc["has_session"]:
            return acc
    raise HTTPException(503, "Không có tài khoản Muse nào ở trạng thái sẵn sàng.")

def _size_to_ratio(size: str | None) -> str:
    if not size:
        return ""
    if size in ("9:16", "16:9", "1:1", "4:3", "3:4"):
        return size
    if "x" in size.lower():
        try:
            w, h = [int(x) for x in size.lower().split("x", 1)]
            if w == h:
                return "1:1"
            if w * 16 == h * 9:
                return "9:16"
            if w * 9 == h * 16:
                return "16:9"
            if w * 3 == h * 4:
                return "4:3"
            if w * 4 == h * 3:
                return "3:4"
        except ValueError:
            pass
    return ""

def _decode_data_url(ref: str) -> tuple[bytes, str] | None:
    if not ref.startswith("data:image/"):
        return None
    head, _, b64 = ref.partition(",")
    if ";base64" not in head:
        return None
    data = base64.b64decode(b64, validate=True)
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return data, ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return data, ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return data, ".webp"
    return None

def _flatten_messages(messages: list[dict[str, Any]]) -> tuple[str, list[tuple[bytes, str]]]:
    parts: list[str] = []
    imgs: list[tuple[bytes, str]] = []
    for msg in messages:
        role = msg.get("role", "user")
        content = msg.get("content", "")
        if isinstance(content, str):
            if content.strip():
                parts.append(f"{role}: {content}" if len(messages) > 1 else content)
        elif isinstance(content, list):
            txt_bits: list[str] = []
            for item in content:
                if not isinstance(item, dict):
                    continue
                if item.get("type") == "text" and item.get("text"):
                    txt_bits.append(str(item["text"]))
                elif item.get("type") == "image_url":
                    url = (item.get("image_url") or {}).get("url", "") if isinstance(item.get("image_url"), dict) else str(item.get("image_url") or "")
                    decoded = _decode_data_url(url)
                    if decoded:
                        imgs.append(decoded)
            if txt_bits:
                joined = "\n".join(txt_bits)
                parts.append(f"{role}: {joined}" if len(messages) > 1 else joined)
    return "\n\n".join(parts).strip(), imgs

async def _wait_job(store, jid: str, timeout: int) -> dict[str, Any]:
    deadline = time.monotonic() + timeout + 15
    while time.monotonic() < deadline:
        job = store.job(jid)
        if not job:
            raise HTTPException(404, "Job không tồn tại.")
        if job["status"] == "completed":
            return job
        if job["status"] in ("failed", "paused", "interrupted", "cancelled"):
            code = 429 if "429" in (job["message"] or "") or "hạn mức" in (job["message"] or "").lower() else 502
            raise HTTPException(code, job["message"] or "Job thất bại.")
        await asyncio.sleep(0.5)
    raise HTTPException(504, "Hết thời gian chờ kết quả.")

def build_v1_router(store, settings, wake: asyncio.Event, auth_dep, image_ext_fn) -> APIRouter:
    secured = [Depends(auth_dep)]
    router = APIRouter()

    @router.post("/v1/chat/completions", dependencies=secured)
    async def chat_completions(body: ChatCompletionBody):
        if not settings.capabilities().get("text"):
            raise HTTPException(503, "Chưa cấu hình selector text.")
        acc = _pick_ready_account(store)
        prompt, imgs = _flatten_messages(body.messages)
        if not prompt:
            raise HTTPException(400, "Nội dung messages trống.")
        jid = str(uuid.uuid4())
        folder = store.root / "uploads" / jid
        folder.mkdir(exist_ok=True)
        paths: list[str] = []
        try:
            for idx, (data, ext) in enumerate(imgs[:10]):
                name = f"{idx}{ext}"
                (folder / name).write_bytes(data)
                paths.append(name)
            store.add_job(jid, acc["id"], "text", prompt, {"ratio": "", "duration": ""}, paths, None)
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        wake.set()
        job = await _wait_job(store, jid, settings.text.seconds)
        text = job.get("text_output") or ""
        cid = f"chatcmpl-{jid[:12]}"
        created = int(time.time())
        if body.stream:
            async def sse():
                chunk = {
                    "id": cid, "object": "chat.completion.chunk", "created": created, "model": body.model,
                    "choices": [{"index": 0, "delta": {"role": "assistant", "content": text}, "finish_reason": None}],
                }
                yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode()
                end_chunk = {
                    "id": cid, "object": "chat.completion.chunk", "created": created, "model": body.model,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                }
                yield f"data: {json.dumps(end_chunk, ensure_ascii=False)}\n\n".encode()
                yield b"data: [DONE]\n\n"
            return StreamingResponse(sse(), media_type="text/event-stream")
        return {
            "id": cid,
            "object": "chat.completion",
            "created": created,
            "model": body.model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": max(1, len(prompt) // 4), "completion_tokens": max(1, len(text) // 4),
                      "total_tokens": max(1, len(prompt) // 4) + max(1, len(text) // 4)},
        }

    @router.post("/v1/images/generations", dependencies=secured)
    async def images_generations(body: ImageGenBody, request: Request):
        if not settings.capabilities().get("image"):
            raise HTTPException(503, "Chưa cấu hình selector image.")
        acc = _pick_ready_account(store)
        refs = body.image if isinstance(body.image, list) else ([body.image] if body.image else [])
        jid = str(uuid.uuid4())
        folder = store.root / "uploads" / jid
        folder.mkdir(exist_ok=True)
        paths: list[str] = []
        try:
            for idx, ref in enumerate(refs[:10]):
                decoded = _decode_data_url(ref)
                if not decoded:
                    raise HTTPException(400, "Chỉ hỗ trợ ảnh tham chiếu dạng data:image/...;base64,...")
                data, ext = decoded
                name = f"{idx}{ext}"
                (folder / name).write_bytes(data)
                paths.append(name)
            store.add_job(jid, acc["id"], "image", body.prompt, {"ratio": _size_to_ratio(body.size), "duration": ""}, paths, None)
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        wake.set()
        job = await _wait_job(store, jid, settings.image.seconds)
        out_path = store.root / "outputs" / job["output"]
        if body.response_format == "b64_json":
            item = {"b64_json": base64.b64encode(out_path.read_bytes()).decode(), "revised_prompt": body.prompt}
        else:
            item = {"url": f"{_public_base(request)}/v1/media/{job['output']}", "revised_prompt": body.prompt}
        return {"created": int(time.time()), "data": [item]}

    @router.post("/v1/images/edits", dependencies=secured)
    async def images_edits(request: Request):
        if not settings.capabilities().get("image"):
            raise HTTPException(503, "Chưa cấu hình selector image.")
        form = await request.form()
        prompt = str(form.get("prompt") or "").strip()
        if not prompt:
            raise HTTPException(400, "Thiếu prompt.")
        files = [f for key in ("image", "image[]") for f in form.getlist(key) if isinstance(f, UploadFile)]
        if not files:
            raise HTTPException(400, "Cần ít nhất một file ảnh ('image' hoặc 'image[]').")
        acc = _pick_ready_account(store)
        jid = str(uuid.uuid4())
        folder = store.root / "uploads" / jid
        folder.mkdir(exist_ok=True)
        paths: list[str] = []
        try:
            for idx, upload in enumerate(files[:10]):
                content = await upload.read(20 * 1024 * 1024 + 1)
                if len(content) > 20 * 1024 * 1024:
                    raise HTTPException(413, "Ảnh vượt quá 20 MB.")
                ext = image_ext_fn(content)
                if not ext:
                    raise HTTPException(400, "Chỉ nhận PNG, JPEG, WebP.")
                name = f"{idx}{ext}"
                (folder / name).write_bytes(content)
                paths.append(name)
            ratio = _size_to_ratio(str(form.get("size") or ""))
            resp_fmt = str(form.get("response_format") or "url")
            store.add_job(jid, acc["id"], "image", prompt, {"ratio": ratio, "duration": ""}, paths, None)
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        finally:
            for f in files:
                await f.close()
        wake.set()
        job = await _wait_job(store, jid, settings.image.seconds)
        out_path = store.root / "outputs" / job["output"]
        if resp_fmt == "b64_json":
            item = {"b64_json": base64.b64encode(out_path.read_bytes()).decode(), "revised_prompt": prompt}
        else:
            item = {"url": f"{_public_base(request)}/v1/media/{job['output']}", "revised_prompt": prompt}
        return {"created": int(time.time()), "data": [item]}

    @router.post("/v1/videos", dependencies=secured)
    async def create_video(body: VideoCreateBody, request: Request):
        if not settings.capabilities().get("video"):
            raise HTTPException(503, "Chưa cấu hình selector video.")
        acc = _pick_ready_account(store)
        ref = body.image or body.input_reference
        jid = str(uuid.uuid4())
        folder = store.root / "uploads" / jid
        folder.mkdir(exist_ok=True)
        paths: list[str] = []
        try:
            if ref:
                decoded = _decode_data_url(ref)
                if not decoded:
                    raise HTTPException(400, "Chỉ hỗ trợ ảnh tham chiếu dạng data:image/...;base64,...")
                data, ext = decoded
                (folder / f"0{ext}").write_bytes(data)
                paths.append(f"0{ext}")
            dur = body.duration or body.seconds
            opts = {"ratio": _size_to_ratio(body.size), "duration": str(dur) if dur else ""}
            job = store.add_job(jid, acc["id"], "video", body.prompt, opts, paths, None)
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        wake.set()
        return {
            "id": job["id"],
            "object": "video",
            "status": job["status"],
            "created_at": job["created"],
            "model": body.model,
            "result": None,
            "error": None,
        }

    @router.get("/v1/videos/{jid}", dependencies=secured)
    def get_video(jid: str, request: Request):
        job = store.job(jid)
        if not job or job["kind"] != "video":
            raise HTTPException(404, f"Không tìm thấy video job '{jid}'.")
        result = None
        if job["status"] == "completed" and job["output"]:
            result = {"url": f"{_public_base(request)}/v1/media/{job['output']}", "mime": job["mime"]}
        error = job["message"] if job["status"] in ("failed", "paused", "interrupted", "cancelled") else None
        return {
            "id": job["id"],
            "object": "video",
            "status": job["status"],
            "created_at": job["created"],
            "model": "muse-video",
            "result": result,
            "error": error,
        }

    @router.get("/v1/media/{name}")
    def get_media(name: str):
        outputs_dir = (store.root / "outputs").resolve()
        target = (outputs_dir / name).resolve()
        if target.parent != outputs_dir or not target.is_file():
            raise HTTPException(404, "Không tìm thấy file media.")
        mime, _ = mimetypes.guess_type(target.name)
        return FileResponse(target, media_type=mime or "application/octet-stream",
                            headers={"Cache-Control": "public, max-age=86400"})

    return router
