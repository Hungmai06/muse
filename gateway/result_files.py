"""Accept only the exact file chosen for a job; never scan old chat attachments."""
from pathlib import Path, PurePosixPath
from uuid import uuid4
from zipfile import ZipFile, is_zipfile

class ResultFileError(ValueError):pass

def save_result_file(source:Path, output_base:Path,kind:str,max_mb:int):
    """Validate a downloaded/uploaded file, move to a unique output filename.
    ZIP bundles are returned intact, not automatically extracted.
    """
    size=source.stat().st_size
    if not 0<size<=max_mb*1024*1024:
        raise ResultFileError("File rỗng hoặc vượt giới hạn dung lượng.")
    with source.open("rb") as f:head=f.read(32)
    ext=mime=None
    if kind=="image":
        if head.startswith(b"\x89PNG\r\n\x1a\n"):ext,mime=".png","image/png"
        elif head.startswith(b"\xff\xd8\xff"):ext,mime=".jpg","image/jpeg"
        elif head[:4]==b"RIFF" and head[8:12]==b"WEBP":ext,mime=".webp","image/webp"
    elif kind=="video":
        if len(head)>12 and head[4:8]==b"ftyp":ext,mime=".mp4","video/mp4"
        elif head[:4]==b"\x1a\x45\xdf\xa3":ext,mime=".webm","video/webm"
    if ext is None and head[:2]==b"PK" and is_zipfile(source):
        allowed={".png",".jpg",".jpeg",".webp"} if kind=="image" else {".mp4",".webm",".mov"}
        try:
            with ZipFile(source) as archive:
                files=archive.infolist()
                if len(files)>1000:raise ResultFileError("ZIP có quá nhiều file.")
                for info in files:
                    normalized=info.filename.replace("\\","/")
                    p=PurePosixPath(normalized)
                    if p.is_absolute() or ".." in p.parts or ":" in normalized:
                        raise ResultFileError("ZIP chứa đường dẫn không an toàn.")
                    if info.flag_bits & 1:
                        raise ResultFileError("ZIP được mã hóa, không xác minh được file.")
                if not any(not info.is_dir() and PurePosixPath(info.filename).suffix.lower() in allowed for info in files):
                    raise ResultFileError("ZIP không có file đúng loại job.")
                if sum(info.file_size for info in files)>max_mb*1024*1024*5:
                    raise ResultFileError("ZIP chứa dữ liệu giải nén quá lớn.")
        except ResultFileError:raise
        except Exception:raise ResultFileError("ZIP không hợp lệ.")
        ext,mime=".zip","application/zip"
    if not ext:raise ResultFileError("File không đúng định dạng ảnh/video của job.")
    out=output_base.parent/(output_base.name+"-"+uuid4().hex[:10]+ext)
    source.replace(out)
    return out,mime
