-- ═══════════════════════════════════════════════════════════════════════════
-- 0019_audit_bytea_repair.sql — إصلاح عطب سجل التدقيق (التريغر + الأعمدة)
-- ═══════════════════════════════════════════════════════════════════════════
-- [V23.3 / HOTFIX-AUDIT-DRIFT] جَذران مؤكَّدان بالاستنساخ على PostgreSQL حقيقي
-- (محرك اختبار مُسلَّم مع الحزمة — انظر tests/test_v233_audit_drift.py):
--
-- الجذر الأول (الأهم — عطب في نص التريغر نفسه):
--   compute_audit_hash في 0001 يحسب: digest(canonical_json::bytea, 'sha256').
--   cast «النص::bytea» في PostgreSQL تحليلُ escape-format لا تحويلُ بايتات:
--   أي نص يحوي backslash — وكل JSON يُهرِّب علاماته بـ \ — يُرفض:
--   «invalid input syntax for type bytea». تفاصيل تدقيق الإعدادات كلها
--   تحمل JSON بعلامات اقتباس («تغيير الإعداد … إلى [{"gsm": …}]») — أي أن
--   كل سجل تدقيق لإعداد كان يفشل حتمياً وينسحب بحفظ الإعداد كاملاً
--   (المعاملة الذرّية VULN-13.2) — المتجر عاجز عن حفظ أي إعداد إداري
--   (حسابات سيريتيل، الحدود، إلخ). العلاج: convert_to(canonical_json,'UTF8')
--   — تحويل بايتات حقيقي (بلا تحليل نص) — وهو أصلح الدلالة المقصودة
--   أصلاً ( hashing بايتات UTF-8 للنص، مطابقٌ لحساب طبقة التطبيق
--   _compute_audit_row_hash التي تشفّر بـ encode('utf-8') — الآن الطبقتان
--   تتفقان بنيوياً).
--
-- الجذر الثاني (انحراف مخطط ممكن في القاعدة الحية — عُجز عن التحقق عن بُعد):
--   أعمدة audit_logs ربما انحرفت إلى BYTEA (نسخة تريغر/مخطط أقدم من
--   phase-6) بينما المستودع يتعاقد على VARCHAR/TEXT. الترميز المشروط
--   أدناه يوحّدها على عقد المستودع إن وُجد الانحراف، ويعيد تركيب تريغرات
--   0001 كلها بنص المستودع الحالي (المُصحَح).
--
-- Idempotency: كل فرع ALTER محاط بفحص information_schema (لا يعمل إلا لو
-- العمود فعلاً bytea) — إعادة التشغيل على قاعدة سليمة no-op بالكامل،
-- والتيريغرات DROP+CREATE idempotent بذاتها (عرف 0001 نفسه).
-- العدّاء يغلّف الملف بـ BEGIN/COMMIT — لا BEGIN/COMMIT هنا (عرف المستودع).
-- ═══════════════════════════════════════════════════════════════════════════

-- ── 1. تعطيل تريغرات المستخدم مؤقتاً (المنع يرفض أي UPDATE إدراجي) ──────────
ALTER TABLE audit_logs DISABLE TRIGGER USER;

-- ── 2. توحيد الأعمدة الثلاثة على عقد المستودع (شرطي — فقط لو انحرفت) ───────
DO $$
DECLARE
    v_dt TEXT;
BEGIN
    SELECT data_type INTO v_dt FROM information_schema.columns
     WHERE table_schema = 'public' AND table_name = 'audit_logs'
       AND column_name = 'details';
    IF v_dt = 'bytea' THEN
        ALTER TABLE audit_logs ALTER COLUMN details TYPE TEXT
            USING CASE WHEN details IS NULL THEN NULL
                       ELSE encode(details, 'escape') END;
    END IF;

    SELECT data_type INTO v_dt FROM information_schema.columns
     WHERE table_schema = 'public' AND table_name = 'audit_logs'
       AND column_name = 'prev_hash';
    IF v_dt = 'bytea' THEN
        ALTER TABLE audit_logs ALTER COLUMN prev_hash TYPE VARCHAR(64)
            USING CASE WHEN prev_hash IS NULL THEN NULL
                       ELSE encode(prev_hash, 'escape') END;
    END IF;

    SELECT data_type INTO v_dt FROM information_schema.columns
     WHERE table_schema = 'public' AND table_name = 'audit_logs'
       AND column_name = 'row_hash';
    IF v_dt = 'bytea' THEN
        ALTER TABLE audit_logs ALTER COLUMN row_hash TYPE VARCHAR(64)
            USING CASE WHEN row_hash IS NULL THEN NULL
                       ELSE encode(row_hash, 'escape') END;
    END IF;
END $$;

-- ── 3. إعادة تمكين التريغرات ────────────────────────────────────────────────
ALTER TABLE audit_logs ENABLE TRIGGER USER;

-- ── 4. إعادة تركيب التريغرات بالنص المُصحَح (idempotent — عرف 0001) ─────────
--    الفرق عن نص 0001 الأصلي: convert_to() بدل «::bytea» cast — علاج الجذر
--    الأول أعلاه. دالة المنع كما هي حرفياً.
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE OR REPLACE FUNCTION compute_audit_hash()
RETURNS TRIGGER AS $$
DECLARE
    canonical_json TEXT;
    prev_row_hash  CHAR(64);
BEGIN
    BEGIN
        SELECT row_hash INTO prev_row_hash
          FROM audit_logs
         WHERE row_hash IS NOT NULL
         ORDER BY id DESC
         LIMIT 1;
    EXCEPTION WHEN OTHERS THEN
        prev_row_hash := NULL;
    END;

    NEW.prev_hash := prev_row_hash;

    canonical_json := json_build_object(
        'id',          NEW.id,
        'admin_id',    NEW.admin_id,
        'action',      NEW.action,
        'target_type', NEW.target_type,
        'target_id',   NEW.target_id,
        'details',     NEW.details,
        'created_at',  NEW.created_at,
        'prev_hash',   NEW.prev_hash
    )::text;

    -- [V23.3] convert_to بدل «canonical_json::bytea»: تحويل بايتات حقيقي —
    -- cast «::bytea» كان يُحلِّل النص كـ escape-format فيرفض أي backslash
    -- (كل JSON يُهرِّب علاماته بـ \) — «invalid input syntax for type bytea».
    BEGIN
        NEW.row_hash := encode(digest(convert_to(canonical_json, 'UTF8'), 'sha256'), 'hex');
    EXCEPTION WHEN feature_not_supported THEN
        NEW.row_hash := NULL;
    END;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS audit_hash_trigger ON audit_logs;
CREATE TRIGGER audit_hash_trigger
BEFORE INSERT ON audit_logs
FOR EACH ROW EXECUTE FUNCTION compute_audit_hash();

CREATE OR REPLACE FUNCTION prevent_audit_modify()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'VULN-6.6: audit_logs is immutable — UPDATE and DELETE are not allowed';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS prevent_audit_update ON audit_logs;
CREATE TRIGGER prevent_audit_update
BEFORE UPDATE ON audit_logs
FOR EACH ROW EXECUTE FUNCTION prevent_audit_modify();

DROP TRIGGER IF EXISTS prevent_audit_delete ON audit_logs;
CREATE TRIGGER prevent_audit_delete
BEFORE DELETE ON audit_logs
FOR EACH ROW EXECUTE FUNCTION prevent_audit_modify();

DROP TRIGGER IF EXISTS prevent_audit_truncate ON audit_logs;
CREATE TRIGGER prevent_audit_truncate
BEFORE TRUNCATE ON audit_logs
FOR EACH STATEMENT EXECUTE FUNCTION prevent_audit_modify();

REVOKE UPDATE, DELETE, TRUNCATE ON audit_logs FROM PUBLIC;

-- ── 5. تحقق يدوي بعد التطبيق (من psql — خارج الملف): ──────────────────────
--   SELECT column_name, data_type FROM information_schema.columns
--    WHERE table_name = 'audit_logs'
--      AND column_name IN ('details', 'prev_hash', 'row_hash');
--   التوقع: text / character varying — لا bytea.
--   INSERT تجريبي لقيمة تحوي JSON بعلامات اقتباس يجب أن ينجح الآن
--   (كان يُرفض بـ «invalid input syntax for type bytea» قبل الإصلاح).
