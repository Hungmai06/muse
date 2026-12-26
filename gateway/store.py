from __future__ import annotations
import json, os, sqlite3, time, uuid
from contextlib import contextmanager
from pathlib import Path
from cryptography.fernet import Fernet

def protected_file(path: Path, data: bytes) -> bytes:
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return path.read_bytes()
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return data

def utc():
    return int(time.time())

class Store:
    def __init__(self, directory: Path):
        self.root = directory.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.key = Fernet(protected_file(self.root/"session.key", Fernet.generate_key()))
        import secrets
        self.admin_token = protected_file(self.root/"admin.token", secrets.token_urlsafe(32).encode()).decode()
        self.db = self.root/"gateway.sqlite3"
        (self.root/"outputs").mkdir(exist_ok=True)
        (self.root/"uploads").mkdir(exist_ok=True)
        self.init()

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.db, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def init(self):
        with self.connect() as db:
            db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS accounts(
                id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE COLLATE NOCASE, label TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'unverified', state BLOB, updated INTEGER NOT NULL,
                message TEXT NOT NULL DEFAULT '', quota TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id),
                kind TEXT NOT NULL, prompt TEXT NOT NULL, options TEXT NOT NULL,
                inputs TEXT NOT NULL, status TEXT NOT NULL, message TEXT NOT NULL DEFAULT '',
                output TEXT, mime TEXT, created INTEGER NOT NULL, updated INTEGER NOT NULL,
                idem TEXT UNIQUE, thread_url TEXT NOT NULL DEFAULT '', text_output TEXT NOT NULL DEFAULT ''
            );
            """)
            cols={r["name"] for r in db.execute("PRAGMA table_info(jobs)")}
            if "thread_url" not in cols:
                db.execute("ALTER TABLE jobs ADD COLUMN thread_url TEXT NOT NULL DEFAULT ''")
            if "text_output" not in cols:
                db.execute("ALTER TABLE jobs ADD COLUMN text_output TEXT NOT NULL DEFAULT ''")
            acols={r["name"] for r in db.execute("PRAGMA table_info(accounts)")}
            if "quota" not in acols:
                db.execute("ALTER TABLE accounts ADD COLUMN quota TEXT NOT NULL DEFAULT ''")
            db.execute("UPDATE jobs SET status='resuming',message='Worker khởi động lại; tiếp tục theo dõi cuộc trò chuyện đã gửi.',updated=? WHERE status='processing' AND thread_url!=''",(utc(),))
            db.execute("UPDATE jobs SET status='interrupted',message='Worker khởi động lại; không tự gửi lại yêu cầu đã bắt đầu.',updated=? WHERE status='processing' AND (thread_url IS NULL OR thread_url='')",(utc(),))
            db.execute("UPDATE accounts SET status='unverified',message='Cần kiểm tra lại kết nối sau khi khởi động.',updated=? WHERE status IN ('connecting','review')",(utc(),))

    @staticmethod
    def _account(r):
        if not r:return None
        d=dict(r)
        raw=d.get("quota") or ""
        try:d["quota"]=json.loads(raw) if raw else None
        except Exception:d["quota"]=None
        return d

    def account(self, account_id):
        with self.connect() as db:
            r=db.execute("SELECT id,email,label,status,updated,message,quota,state IS NOT NULL AS has_session FROM accounts WHERE id=?",(account_id,)).fetchone()
            return self._account(r)

    def accounts(self):
        with self.connect() as db:
            return [self._account(r) for r in db.execute("SELECT id,email,label,status,updated,message,quota,state IS NOT NULL AS has_session FROM accounts ORDER BY updated DESC")]

    def set_account_quota(self,aid,quota:dict|None):
        with self.connect() as db:
            db.execute("UPDATE accounts SET quota=?,updated=? WHERE id=?",(json.dumps(quota,ensure_ascii=False) if quota else "",utc(),aid))

    def add_account(self,email,label):
        aid=str(uuid.uuid4())
        with self.connect() as db:
            db.execute("INSERT INTO accounts(id,email,label,status,updated) VALUES(?,?,?,'unverified',?)",(aid,email,label or email,utc()))
        return self.account(aid)

    def set_account(self,aid,status,message=""):
        with self.connect() as db:
            db.execute("UPDATE accounts SET status=?,message=?,updated=? WHERE id=?",(status,message[:350],utc(),aid))

    def save_session(self,aid,state,verified):
        value=self.key.encrypt(json.dumps(state).encode())
        with self.connect() as db:
            db.execute("UPDATE accounts SET state=?,status=?,message=?,updated=? WHERE id=?",
                       (value,'ready' if verified else 'unverified',
                        'Đã xác minh phiên.' if verified else 'Đã lưu phiên; chưa xác minh selector đăng nhập.',utc(),aid))

    def load_session(self,aid):
        with self.connect() as db:
            r=db.execute("SELECT state FROM accounts WHERE id=?",(aid,)).fetchone()
        if not r or r["state"] is None:
            return None
        return json.loads(self.key.decrypt(r["state"]))

    def clear_session(self,aid):
        with self.connect() as db:
            db.execute("UPDATE accounts SET state=NULL,status='unverified',message='Đã ngắt kết nối.',updated=? WHERE id=?",(utc(),aid))

    def job(self,jid):
        with self.connect() as db:
            r=db.execute("SELECT * FROM jobs WHERE id=?",(jid,)).fetchone()
        return self._job(r)

    def job_by_idem(self,idem):
        if not idem: return None
        with self.connect() as db:
            return self._job(db.execute("SELECT * FROM jobs WHERE idem=?",(idem,)).fetchone())

    @staticmethod
    def _job(r):
        if not r:return None
        d=dict(r)
        for key in ("options","inputs"):
            d[key]=json.loads(d[key])
        return d

    def list_jobs(self,limit=100):
        with self.connect() as db:
            return [self._job(r) for r in db.execute("SELECT * FROM jobs ORDER BY created DESC,rowid DESC LIMIT ?",(limit,))]

    def add_job(self,jid,aid,kind,prompt,opts,inputs,idem):
        with self.connect() as db:
            db.execute("INSERT INTO jobs(id,account_id,kind,prompt,options,inputs,status,created,updated,idem) VALUES(?,?,?,?,?,?,'queued',?,?,?)",
                       (jid,aid,kind,prompt,json.dumps(opts),json.dumps(inputs),utc(),utc(),idem))
        return self.job(jid)

    def claim(self):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            r=db.execute("SELECT j.* FROM jobs j JOIN accounts a ON j.account_id=a.id WHERE j.status IN ('queued','resuming') AND a.status='ready' ORDER BY j.created,j.rowid LIMIT 1").fetchone()
            if not r:return None
            db.execute("UPDATE jobs SET status='processing',updated=? WHERE id=?",(utc(),r["id"]))
            return self._job(r)

    def set_job(self,jid,status,message="",output=None,mime=None,text_output=None):
        with self.connect() as db:
            if text_output is not None:
                db.execute("UPDATE jobs SET status=?,message=?,output=?,mime=?,text_output=?,updated=? WHERE id=?",(status,message[:350],output,mime,text_output,utc(),jid))
            else:
                db.execute("UPDATE jobs SET status=?,message=?,output=?,mime=?,updated=? WHERE id=?",(status,message[:350],output,mime,utc(),jid))

    def set_job_thread(self,jid,thread_url):
        with self.connect() as db:
            db.execute("UPDATE jobs SET thread_url=?,updated=? WHERE id=?",(thread_url,utc(),jid))

    def pause_queued_for_account(self,aid,message):
        with self.connect() as db:
            db.execute("UPDATE jobs SET status='paused',message=?,updated=? WHERE status='queued' AND account_id=?",(message[:350],utc(),aid))

    def cancel_queued(self,jid):
        with self.connect() as db:
            return db.execute("UPDATE jobs SET status='cancelled',message='Đã hủy trước khi gửi.',updated=? WHERE id=? AND status IN ('queued','paused')",(utc(),jid)).rowcount==1
