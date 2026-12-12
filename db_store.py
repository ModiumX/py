"""
db_store.py — تخزين المشاريع على Neon (Postgres + Object Storage).

المتغيرات المطلوبة (لو ناقصة يتعطل التخزين والموقع يشتغل كما كان):
  DATABASE_URL           رابط الاتصال بقاعدة Neon (يفضل الـ pooled)
  S3_ENDPOINT            مثال: https://br-xxxx.storage.c-11.us-east-1.aws.neon.tech
  S3_ACCESS_KEY_ID / S3_SECRET_ACCESS_KEY
  S3_BUCKET              (افتراضي project-files)
  S3_REGION              (افتراضي us-east-1)
  EXPORT_RETENTION_HOURS (افتراضي 24) مدة بقاء الفيديوهات المصدّرة قبل حذفها تلقائيًا

الملفات الكبيرة (صوت/فيديو) تُرفع للـ Object Storage بالتدفق (multipart) بدون تحميلها كلها في الذاكرة،
والجداول تحفظ فقط البيانات الوصفية ومفتاح الملف.
"""
import os
import re
import uuid
import json
import threading
from typing import Any, Dict, List, Optional

def _env(name: str) -> str:
    """يقرأ المتغير ويشيل المسافات وعلامات التنصيص اللي ممكن تتلزق مع النسخ واللصق."""
    return os.getenv(name, "").strip().strip('"').strip("'").strip()


DATABASE_URL = _env("DATABASE_URL")
S3_ENDPOINT = _env("S3_ENDPOINT")
S3_KEY = _env("S3_ACCESS_KEY_ID")
S3_SECRET = _env("S3_SECRET_ACCESS_KEY")
S3_BUCKET = os.getenv("S3_BUCKET", "project-files").strip()
S3_REGION = os.getenv("S3_REGION", "us-east-1").strip()
try:
    EXPORT_RETENTION_HOURS = float(os.getenv("EXPORT_RETENTION_HOURS", "24"))
except ValueError:
    EXPORT_RETENTION_HOURS = 24.0

ENABLED = bool(DATABASE_URL and S3_ENDPOINT and S3_KEY and S3_SECRET)


def missing_vars() -> list:
    """أسماء المتغيرات الفاضية أو الناقصة (بدون عرض قيمها)."""
    return [n for n, v in (("DATABASE_URL", DATABASE_URL), ("S3_ENDPOINT", S3_ENDPOINT),
                           ("S3_ACCESS_KEY_ID", S3_KEY), ("S3_SECRET_ACCESS_KEY", S3_SECRET)) if not v]

_KINDS = {"audio", "video", "image", "font", "json", "overlay", "srt", "export"}
_s3 = None
_s3_lock = threading.Lock()
_project_lock = threading.Lock()


def _conn():
    import psycopg
    return psycopg.connect(DATABASE_URL, autocommit=True, connect_timeout=15)


def _client():
    global _s3
    if _s3 is None:
        with _s3_lock:
            if _s3 is None:
                import boto3
                from botocore.config import Config
                _s3 = boto3.client(
                    "s3", endpoint_url=S3_ENDPOINT, region_name=S3_REGION,
                    aws_access_key_id=S3_KEY, aws_secret_access_key=S3_SECRET,
                    config=Config(s3={"addressing_style": "path"}, signature_version="s3v4",
                                  retries={"max_attempts": 3}),
                )
    return _s3


def _safe(name: str) -> str:
    return re.sub(r"[^\w.\-\u0600-\u06FF]+", "_", name or "file")[:120] or "file"


# ------------------------------------------------------- تجهيز القاعدة تلقائيًا
_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS projects (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(), owner text NOT NULL,
        name text NOT NULL DEFAULT 'مشروع جديد', settings jsonb NOT NULL DEFAULT '{}'::jsonb,
        texts jsonb NOT NULL DEFAULT '[]'::jsonb, media_plan jsonb,
        created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now())""",
    "CREATE INDEX IF NOT EXISTS projects_owner_idx ON projects (owner, updated_at DESC)",
    """CREATE TABLE IF NOT EXISTS project_files (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        kind text NOT NULL CHECK (kind IN ('audio','video','image','font','json','overlay','srt','export')),
        filename text NOT NULL, mime text, size_bytes bigint NOT NULL DEFAULT 0, data bytea, storage_key text,
        meta jsonb NOT NULL DEFAULT '{}'::jsonb, created_at timestamptz NOT NULL DEFAULT now(),
        CHECK (data IS NOT NULL OR storage_key IS NOT NULL))""",
    "CREATE INDEX IF NOT EXISTS project_files_project_idx ON project_files (project_id, kind)",
    """CREATE TABLE IF NOT EXISTS export_jobs (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','processing','completed','failed','cancelled')),
        progress int NOT NULL DEFAULT 0, message text,
        output_file_id uuid REFERENCES project_files(id) ON DELETE SET NULL,
        created_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz)""",
    "CREATE INDEX IF NOT EXISTS export_jobs_project_idx ON export_jobs (project_id, created_at DESC)",
]


def init_schema() -> None:
    """ينشئ الجداول (لو ناقصة) ويتأكد من وجود الـ bucket. آمن للتكرار، فيعمل مع أي مشروع Neon."""
    with _conn() as c:
        for stmt in _SCHEMA:
            c.execute(stmt)
    cl = _client()
    try:
        cl.head_bucket(Bucket=S3_BUCKET)
    except Exception:
        try:
            cl.create_bucket(Bucket=S3_BUCKET)
            print(f"[DB] تم إنشاء الـ bucket: {S3_BUCKET}")
        except Exception as exc:
            print(f"[DB] الـ bucket '{S3_BUCKET}' غير موجود وتعذر إنشاؤه تلقائيًا، أنشئه من Neon > Object storage: {exc}")


# ----------------------------------------------------------------- المشاريع
def ensure_project(owner: str, project_id: Optional[str] = None, name: Optional[str] = None) -> str:
    """يرجع معرّف مشروع موجود يخص نفس المالك، أو ينشئ مشروعًا جديدًا."""
    with _project_lock, _conn() as c:
        if project_id:
            row = c.execute("SELECT id FROM projects WHERE id=%s AND owner=%s", (project_id, owner)).fetchone()
            if row:
                return str(row[0])
        row = c.execute(
            "INSERT INTO projects (owner, name) VALUES (%s, COALESCE(%s, 'مشروع جديد')) RETURNING id",
            (owner, name),
        ).fetchone()
        return str(row[0])


def save_project_data(project_id: str, *, name: Optional[str] = None, settings: Optional[Dict[str, Any]] = None,
                      texts: Optional[List[Dict[str, Any]]] = None, media_plan: Optional[List[float]] = None) -> None:
    with _conn() as c:
        c.execute(
            """UPDATE projects SET
                 name = COALESCE(%s, name),
                 settings = COALESCE(%s::jsonb, settings),
                 texts = COALESCE(%s::jsonb, texts),
                 media_plan = COALESCE(%s::jsonb, media_plan),
                 updated_at = now()
               WHERE id = %s""",
            (name,
             json.dumps(settings, ensure_ascii=False, default=str) if settings is not None else None,
             json.dumps(texts, ensure_ascii=False, default=str) if texts is not None else None,
             json.dumps(media_plan) if media_plan is not None else None,
             project_id),
        )


def list_projects(owner: str, limit: int = 50) -> List[Dict[str, Any]]:
    with _conn() as c:
        rows = c.execute(
            """SELECT p.id, p.name, p.updated_at,
                      COALESCE(SUM(f.size_bytes), 0) AS bytes, COUNT(f.id) AS files
               FROM projects p LEFT JOIN project_files f ON f.project_id = p.id
               WHERE p.owner = %s GROUP BY p.id ORDER BY p.updated_at DESC LIMIT %s""",
            (owner, limit),
        ).fetchall()
    return [{"id": str(r[0]), "name": r[1], "updated_at": r[2].isoformat(), "bytes": int(r[3]), "files": int(r[4])}
            for r in rows]


def load_project(owner: str, project_id: str) -> Optional[Dict[str, Any]]:
    with _conn() as c:
        p = c.execute("SELECT id, name, settings, texts, media_plan FROM projects WHERE id=%s AND owner=%s",
                      (project_id, owner)).fetchone()
        if not p:
            return None
        files = c.execute(
            """SELECT id, kind, filename, size_bytes, meta FROM project_files
               WHERE project_id=%s AND kind <> 'export' ORDER BY created_at""", (project_id,)).fetchall()
    return {
        "id": str(p[0]), "name": p[1], "settings": p[2], "texts": p[3], "media_plan": p[4],
        "files": [{"id": str(f[0]), "kind": f[1], "filename": f[2], "size": int(f[3]), "meta": f[4]} for f in files],
    }


def delete_project(owner: str, project_id: str) -> bool:
    with _conn() as c:
        row = c.execute("SELECT 1 FROM projects WHERE id=%s AND owner=%s", (project_id, owner)).fetchone()
        if not row:
            return False
        _delete_prefix(f"{project_id}/")
        c.execute("DELETE FROM projects WHERE id=%s", (project_id,))   # الملفات والمهام تُحذف بالـ CASCADE
    return True


# ------------------------------------------------------------------ الملفات
def save_file(project_id: str, kind: str, local_path: str, filename: Optional[str] = None,
              meta: Optional[Dict[str, Any]] = None, replace_kind: bool = False) -> str:
    """يرفع ملفًا محليًا للتخزين ويسجله في الجدول. replace_kind=True يحذف الملفات القديمة من نفس النوع (مثل الصوت)."""
    if kind not in _KINDS:
        raise ValueError(f"kind غير مدعوم: {kind}")
    filename = filename or os.path.basename(local_path)
    key = f"{project_id}/{kind}/{uuid.uuid4().hex[:8]}_{_safe(filename)}"
    size = os.path.getsize(local_path)
    _client().upload_file(local_path, S3_BUCKET, key)
    with _conn() as c:
        if replace_kind:
            for (old,) in c.execute("SELECT storage_key FROM project_files WHERE project_id=%s AND kind=%s",
                                    (project_id, kind)).fetchall():
                _delete_key(old)
            c.execute("DELETE FROM project_files WHERE project_id=%s AND kind=%s", (project_id, kind))
        row = c.execute(
            """INSERT INTO project_files (project_id, kind, filename, size_bytes, storage_key, meta)
               VALUES (%s,%s,%s,%s,%s,%s::jsonb) RETURNING id""",
            (project_id, kind, filename, size, key, json.dumps(meta or {}, ensure_ascii=False)),
        ).fetchone()
        c.execute("UPDATE projects SET updated_at = now() WHERE id=%s", (project_id,))
    return str(row[0])


def download_file(file_id: str, dest_path: str) -> str:
    with _conn() as c:
        row = c.execute("SELECT storage_key FROM project_files WHERE id=%s", (file_id,)).fetchone()
    if not row:
        raise FileNotFoundError(file_id)
    os.makedirs(os.path.dirname(dest_path) or ".", exist_ok=True)
    _client().download_file(S3_BUCKET, row[0], dest_path)
    return dest_path


def presigned_download(file_id: str, filename: str, expires: int = 3600) -> Optional[str]:
    """رابط تنزيل مباشر من التخزين: لا يمر عبر السيرفر فلا يستهلك عرض النطاق منه."""
    with _conn() as c:
        row = c.execute("SELECT storage_key FROM project_files WHERE id=%s", (file_id,)).fetchone()
    if not row:
        return None
    return _client().generate_presigned_url(
        "get_object",
        Params={"Bucket": S3_BUCKET, "Key": row[0],
                "ResponseContentDisposition": "attachment; filename*=UTF-8''" + _urlquote(filename),
                "ResponseContentType": "video/mp4"},
        ExpiresIn=expires,
    )


def delete_file(file_id: str) -> None:
    with _conn() as c:
        row = c.execute("DELETE FROM project_files WHERE id=%s RETURNING storage_key", (file_id,)).fetchone()
    if row:
        _delete_key(row[0])


# ------------------------------------------------------------------ المهام
def start_export_job(project_id: str) -> str:
    with _conn() as c:
        return str(c.execute("INSERT INTO export_jobs (project_id, status) VALUES (%s,'processing') RETURNING id",
                             (project_id,)).fetchone()[0])


def queue_export_job(project_id: str) -> str:
    """يسجل المهمة في الطابور قبل بدء التنفيذ."""
    with _conn() as c:
        return str(c.execute("INSERT INTO export_jobs (project_id, status) VALUES (%s,'queued') RETURNING id",
                             (project_id,)).fetchone()[0])


def mark_job_processing(job_id: str) -> None:
    with _conn() as c:
        c.execute("UPDATE export_jobs SET status='processing' WHERE id=%s", (job_id,))


def fail_stale_jobs() -> int:
    """عند تشغيل السيرفر: أي مهمة معلقة من تشغيل سابق لن تكتمل (يفترض نسخة سيرفر واحدة)."""
    with _conn() as c:
        return c.execute("""UPDATE export_jobs SET status='failed', finished_at=now(), message=%s
                            WHERE status IN ('queued','processing')""",
                         ("السيرفر أعاد التشغيل قبل اكتمال المهمة",)).rowcount


def finish_export_job(job_id: str, ok: bool, file_id: Optional[str] = None, message: str = "") -> None:
    with _conn() as c:
        c.execute("""UPDATE export_jobs SET status=%s, progress=%s, output_file_id=%s, message=%s, finished_at=now()
                     WHERE id=%s""", ("completed" if ok else "failed", 100 if ok else 0, file_id, message, job_id))


# ------------------------------------------------------------------ التنظيف
def purge_old_exports(hours: Optional[float] = None) -> int:
    """يحذف الفيديوهات المصدّرة الأقدم من المدة المحددة (من التخزين ومن الجدول)."""
    hours = EXPORT_RETENTION_HOURS if hours is None else hours
    n = 0
    with _conn() as c:
        rows = c.execute("""SELECT id, storage_key FROM project_files
                            WHERE kind='export' AND created_at < now() - make_interval(secs => %s)""",
                         (hours * 3600,)).fetchall()
        for fid, key in rows:
            _delete_key(key)
            c.execute("DELETE FROM project_files WHERE id=%s", (fid,))
            n += 1
        c.execute("DELETE FROM export_jobs WHERE finished_at < now() - interval '7 days'")
    return n


def _delete_key(key: Optional[str]) -> None:
    if key:
        try:
            _client().delete_object(Bucket=S3_BUCKET, Key=key)
        except Exception as exc:           # الحذف best-effort
            print(f"[DB] تعذر حذف {key}: {exc}")


def _delete_prefix(prefix: str) -> None:
    cl = _client()
    token = None
    while True:
        kw = {"Bucket": S3_BUCKET, "Prefix": prefix}
        if token:
            kw["ContinuationToken"] = token
        resp = cl.list_objects_v2(**kw)
        objs = [{"Key": o["Key"]} for o in resp.get("Contents", [])]
        if objs:
            cl.delete_objects(Bucket=S3_BUCKET, Delete={"Objects": objs})
        if not resp.get("IsTruncated"):
            break
        token = resp.get("NextContinuationToken")


def _urlquote(s: str) -> str:
    from urllib.parse import quote
    return quote(s, safe="")
