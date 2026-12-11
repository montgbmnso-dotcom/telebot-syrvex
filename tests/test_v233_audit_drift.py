"""tests/test_v233_audit_drift.py — حرّاس V23.3 / HOTFIX-AUDIT-DRIFT.

التشخيص الميداني المؤكَّد (سجل السيرفر الحي 2026-12-11):
    services.settings_service - ERROR - set_setting failed for key=
    tsa_syriatel_accounts: asyncpg.exceptions.InvalidTextRepresentationError:
    invalid input syntax for type bytea
    [SQL: INSERT INTO audit_logs (… details, prev_hash, row_hash) …]

الجذر: انحراف مخطط في القاعدة الحية — أعمدة audit_logs منحرفة إلى BYTEA
بينما المستودع يتعاقد على VARCHAR/TEXT (database/models.py و 0001). ولأن
set_setting ينفّذ (الإعداد + سجل التدقيق) في معاملة واحدة [VULN-13.2]،
فشل إدراج التدقيق كان ينسحب بحفظ الإعداد كله — فكانت إضافة حساب سيريتيل
كاش تُعلن «فشل الحفظ» رغم سلامة الكتابة نفسها.

الإصلاح المزدوج المُختبَر هنا:
  1. وضع التدهور المُعلَن في SettingsService.set_setting: فشل التدقيق
     وحده لا يُسقط حفظ الإعداد — يُحفظ الإعداد ويسجَّل CRITICAL واضح
     («AUDIT-DEGRADED»). العلاج الجذري (ترحيل 0019) يعيد الذرّية.
  2. ترحيل 0019_audit_bytea_repair: توحيد الأعمدة المنحرفة على عقد
     المستودع + إعادة تركيب تريغرات 0001.

الحرّاس:
  G-1 (SQLite): فشل إدراج التدقيق وحده → الإعداد يُحفظ + True +
       CRITICAL «AUDIT-DEGRADED» مسجَّل (الفقد معلَن لا صامت).
  G-2 (SQLite): فشل كتابة الإعداد نفسه → False صادق (عقد V23.1
       «الحفظ الصادق» محفوظ — لا نجاح كاذب جديد).
  G-3 (SQLite): بلا admin_id لا مسار تدهور أصلاً → فشل الكتابة = False.
  G-4 (SQLite): المسار الذرّي السليم كما هو: True + صف AuditLog فعلي
       (لا انحدار للذرّية على القاعدة السليمة).
  P-1 (PostgreSQL حقيقي، يتخطى إن غاب pgserver): إعادة إنتاج الانحراف
       حرفياً (أعمدة BYTEA + تريغرات 0001) → إثبات فشل الإدراج
       («bytea») → الوضع المتدهر يحفظ الإعداد → تطبيق 0019 → الأعمدة
       توحّدت (text/varchar) → الإدراج الذرّي بالعربية ينجح مع سلسلة
       الهاش مرتبطة (prev_hash الصف الثاني = row_hash الأول).
"""
from __future__ import annotations

import json
import logging
import os
import pathlib
import tempfile

import pytest

from database.manager import db_manager
from database.models import AuditLog, User
from services.settings_service import SettingsService

try:  # P-1 يحتاج خادم PostgreSQL حقيقياً مدمجاً — يتخطى إن غاب
    from pgserver import get_server as _pg_get_server
    _HAS_PG = True
except Exception:  # pragma: no cover — بيئة بدون pgserver
    _pg_get_server = None
    _HAS_PG = False


# ───────── G-1..G-4: وضع التدهور (SQLite — عرف البطارية) ──────────────

DRIFT_ERR = ("simulated drift: asyncpg InvalidTextRepresentationError "
             "invalid input syntax for type bytea")


async def _audit_rows():
    from sqlalchemy import select
    async with db_manager.get_session() as session:
        return (await session.execute(
            select(AuditLog).where(AuditLog.action == "UPDATE_SETTING")
            .order_by(AuditLog.id))).scalars().all()


async def _boom_audit(*args, **kwargs):
    raise RuntimeError(DRIFT_ERR)


async def _boom_write(*args, **kwargs):
    raise RuntimeError("real db write failure")


async def test_g1_audit_drift_degrades_but_saves(caplog):
    """G-1: فشل التدقيق وحده لا يُسقط حفظ الإعداد — ويُعلَن بصوت عال."""
    with caplog.at_level(logging.CRITICAL, logger="services.settings_service"):
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(db_manager, "add_audit_log", _boom_audit)
            ok = await SettingsService.set_setting(
                "tsa_syriatel_accounts",
                json.dumps([{"gsm": "0992688777", "code": "0096648"}]),
                admin_id=7906295654,
            )
    assert ok is True
    # الإعداد محفوظ فعلاً — لا نجاح كاذب (عقد V23.1)
    stored = await db_manager.get_setting("tsa_syriatel_accounts")
    assert stored is not None and "0992688777" in stored
    # صف تدقيق غير موجود (الفشل حقيقي) والفقد معلَن بصوت CRITICAL
    assert await _audit_rows() == []
    assert any("AUDIT-DEGRADED" in r.getMessage() for r in caplog.records)


async def test_g2_setting_write_failure_stays_honest():
    """G-2: فشل كتابة الإعداد نفسه (مرتين) → False صادق — لا تدهر زائف."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(db_manager, "set_setting", _boom_write)
        ok = await SettingsService.set_setting(
            "any_key", "any_value", admin_id=7906295654)
    assert ok is False


async def test_g3_no_admin_no_degradation():
    """G-3: بلا admin_id لا تدقيق أصلاً — فشل الكتابة = False مباشرة."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(db_manager, "set_setting", _boom_write)
        ok = await SettingsService.set_setting("any_key", "any_value")
    assert ok is False


async def test_g4_atomic_path_intact():
    """G-4: المسار الذرّي السليم بلا تغيير — True + صف تدقيق فعلي."""
    ok = await SettingsService.set_setting(
        "tsa_syriatel_accounts",
        json.dumps([{"gsm": "0992601782", "code": "00293687"}]),
        admin_id=7906295654,
    )
    assert ok is True
    stored = await db_manager.get_setting("tsa_syriatel_accounts")
    assert "00293687" in stored
    rows = await _audit_rows()
    assert len(rows) == 1


# ───────── P-1: إعادة إنتاج كاملة على PostgreSQL حقيقي (منحرف ثم مُصلَح) ──

_MIGRATIONS = (pathlib.Path(__file__).resolve().parents[1]
               / "ops" / "db" / "migrations")
_M0001 = (_MIGRATIONS / "0001_auditing.sql").read_text(encoding="utf-8")
_M0019 = (_MIGRATIONS / "0019_audit_bytea_repair.sql").read_text(encoding="utf-8")

# خادم pgserver المدمج بلا contrib/pgcrypto — نفس منطق التريغر ببديل md5
# (64 hex حتمي) مع convert_to (نفس علاج الجذر — لا «::bytea» cast).
# على سيرفر المالك الحي يعمل digest الحقيقي (pgcrypto موجود — 0001 مُطبَّق).
_DIGEST_MD5_CANON = ("md5(convert_to(canonical_json, 'UTF8'))"
                    " || md5(convert_to('v233', 'UTF8')"
                    " || convert_to(canonical_json, 'UTF8'))")
_DIGEST_MD5_LOOP = ("md5(convert_to(canon, 'UTF8'))"
                   " || md5(convert_to('v233', 'UTF8')"
                   " || convert_to(canon, 'UTF8'))")


def _shim_no_pgcrypto(sql: str) -> str:
    sql = sql.replace("CREATE EXTENSION IF NOT EXISTS pgcrypto;", "")
    # النسخة الجديدة المُصحَحة (0019): convert_to — اكتُشف أن «::bytea» cast
    # يُحلّل النص كـ escape-format فيرفض backslash (كل JSON يُهرّب علاماته)
    sql = sql.replace(
        "encode(digest(convert_to(canonical_json, 'UTF8'), 'sha256'), 'hex')",
        _DIGEST_MD5_CANON)
    # النسخة القديمة (0001 الأصلي): «canonical_json::bytea» — نفس الدلالة
    sql = sql.replace(
        "encode(digest(canonical_json::bytea, 'sha256'), 'hex')",
        _DIGEST_MD5_CANON)
    sql = sql.replace(
        "encode(digest(canon::bytea, 'sha256'), 'hex')",
        _DIGEST_MD5_LOOP)
    return sql


def _audit_col_types(psql) -> str:
    out = psql(
        "SELECT string_agg(column_name || '=' || data_type, ','"
        " ORDER BY column_name) FROM information_schema.columns"
        " WHERE table_name='audit_logs'"
        "   AND column_name IN ('details','prev_hash','row_hash');")
    return out.replace(" ", "").strip()


@pytest.fixture
def live_pg():
    if not _HAS_PG:
        pytest.skip("pgserver not installed — P-1 requires a real PostgreSQL")
    tmp = tempfile.mkdtemp(prefix="v233_pg_")
    server = _pg_get_server(os.path.join(tmp, "data"), cleanup_mode=None)
    yield server
    server.cleanup()


@pytest.mark.skipif(not _HAS_PG, reason="pgserver not installed")
async def test_p1_full_drift_repro_degrade_repair(live_pg, caplog):
    """P-1: الانحراف حرفياً → الوضع المتدهر يُنقذ الحفظ → 0019 يعيد الذرّية."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from database.models import Base

    uri = live_pg.get_uri()                     # postgresql://…@host:port/db
    async_uri = uri.replace("postgresql://", "postgresql+asyncpg://", 1)
    engine = create_async_engine(async_uri, echo=False)

    # 1) المخطط الكامل (settings وaudit_logs وغيرها) ثم تريغرات 0001
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    live_pg.psql(_shim_no_pgcrypto(_M0001))     # idempotent — الجدول موجود

    # 2) حقن الانحراف نفسه الموجود على السيرفر الحي: الأعمدة الثلاثة → BYTEA
    live_pg.psql(
        "ALTER TABLE audit_logs DISABLE TRIGGER USER;"
        "ALTER TABLE audit_logs ALTER COLUMN details TYPE BYTEA"
        "  USING convert_to(details, 'UTF8');"
        "ALTER TABLE audit_logs ALTER COLUMN prev_hash TYPE BYTEA"
        "  USING convert_to(prev_hash, 'UTF8');"
        "ALTER TABLE audit_logs ALTER COLUMN row_hash TYPE BYTEA"
        "  USING convert_to(row_hash, 'UTF8');"
        "ALTER TABLE audit_logs ENABLE TRIGGER USER;")
    types_after_drift = _audit_col_types(live_pg.psql)
    assert "bytea" in types_after_drift            # الانحراف مثبت فعلاً

    # 3) توجيه db_manager الحقيقي إلى PostgreSQL الحقيقي
    orig_engine = db_manager.engine
    orig_sessions = db_manager.AsyncSessionLocal
    db_manager.engine = engine
    db_manager.AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)
    try:
        # 3-أ) إثبات الانحراف يكسر إدراج التدقيق — نفس جذر السجل الحي
        with pytest.raises(Exception, match=r"(?i)bytea"):
            await db_manager.add_audit_log(
                admin_id=7906295654, action="UPDATE_SETTING",
                target_type="SETTING", target_id="probe",
                details="تغيير الإعداد probe إلى 1")

        # 3-ب) الوضع المتدهر: الإعداد يُحفظ رغم انكسار التدقيق
        with caplog.at_level(logging.CRITICAL, logger="services.settings_service"):
            ok = await SettingsService.set_setting(
                "tsa_syriatel_accounts",
                json.dumps([{"gsm": "0992688777", "code": "0096648"}]),
                admin_id=7906295654,
            )
        assert ok is True
        stored = await db_manager.get_setting("tsa_syriatel_accounts")
        assert stored and "0992688777" in stored
        assert any("AUDIT-DEGRADED" in r.getMessage() for r in caplog.records)
        assert await _audit_rows() == []          # التدقيق لم يُدرج — معلَن

        # 4) العلاج الجذري: ترحيل 0019 → توحيد الأعمدة على عقد المستودع
        live_pg.psql(_shim_no_pgcrypto(_M0019))
        types_after_repair = _audit_col_types(live_pg.psql)
        assert "bytea" not in types_after_repair, types_after_repair
        assert "details=text" in types_after_repair
        assert "prev_hash=charactervarying" in types_after_repair
        assert "row_hash=charactervarying" in types_after_repair

        # 4-ب) [درس نشر حقيقي] الاتصالات المفتوحة تحتفظ بخطط مُعدّة على
        # المخطط القديم (InvalidCachedStatementError — ظهر فعلاً في هذا
        # الحارس) — بعد تطبيق الترحيل يلزم محرك جديد كما تُعاد هيكلة حاوية
        # البوت في النشر (docker compose up -d --force-recreate bot).
        await engine.dispose()
        engine = create_async_engine(async_uri, echo=False)
        db_manager.engine = engine
        db_manager.AsyncSessionLocal = async_sessionmaker(
            engine, expire_on_commit=False)

        # 5) الذرّية الكاملة عادت: إدراجان بالعربية ينجحان والسلسلة مرتبطة
        # (المستخدم ضروري — audit_logs.admin_id مفتاح خارجي إلى users؛
        # على السيرفر الحي موجود أصلاً كصاحب المتجر)
        async with db_manager.get_session() as session:
            session.add(User(telegram_id=7906295654))
            await session.commit()
        for accounts in (
            [{"gsm": "0992688777", "code": "0096648"}],
            [{"gsm": "0992688777", "code": "0096648"},
             {"gsm": "0992601782", "code": "00293687"}],
        ):
            ok = await SettingsService.set_setting(
                "tsa_syriatel_accounts",
                json.dumps(accounts, ensure_ascii=False),
                admin_id=7906295654,
            )
            assert ok is True
        rows = await _audit_rows()
        assert len(rows) == 2
        first, second = rows
        assert first.details and "0992688777" in first.details   # العربية سليمة
        assert str(first.row_hash) and len(str(first.row_hash)) == 64
        assert str(second.row_hash) and len(str(second.row_hash)) == 64
        # سلسلة الهاش: prev الصف الثاني = row_hash الأول (التريغر يعمل)
        assert str(second.prev_hash) == str(first.row_hash)
    finally:
        await engine.dispose()
        db_manager.engine = orig_engine
        db_manager.AsyncSessionLocal = orig_sessions
