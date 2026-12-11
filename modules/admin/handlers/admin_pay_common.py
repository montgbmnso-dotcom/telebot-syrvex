"""modules/admin/handlers/admin_pay_common.py — مشتركات شاشات دفع TSA
[V22-CAP-SPLIT — عرف V10-SPLIT: «الوظيفة الجديدة → ملف شقيق»].

جذر الانقسام: ``admin_pay_accounts`` كان يستورد (الرقم/كود التحقق +
TsaSetupState + مساعدات الصلاحية) من ``admin_pay_setup`` بينما
``admin_pay_setup`` يوصّل راوتر الحسابات **في نهايته** — دورة استيراد
تُفجَّر عند استيراد حسابات سيريتيل مباشرة (اختبارات V22 استوردتها أولاً
فانكشف العيب). المشتركات الآن في ورقة بلا استيراد أخوي — الدورة مكسورة
بالتصميم لا بترتيب الاستيراد (ADR-0003: كل مستورد قائم يعمل).

المحتوى: تعابير التحقق (رقم سيريتيل/كود العرض/طول عنوان شام) ·
TsaSetupState (FSM ضبط الوجهات والحسابات — كائن واحد مشترك) ·
``_lang_of`` و ``_is_manage_store`` (نمط FINAL-FIX MOD-005).

[V23.4 — بلاغ المالك 2026-12-11 «يمكن إضافة أرقام بلا حساب سيريتيل كاش
فعلي»]: ``classify_gsm`` (بادئة شبكة سيريتيل 096→099 حصراً — حسابات
سيريتيل كاش تقيم على أرقام سيريتيل لا أرقام MTN) + ``verify_account_live``
/``enforce_account_live`` (التحقق الحي من الثنائي رقم+كود لدى المزوّد
النشط عبر ``list_accounts`` — نداء واحد خارج جلسة DB، CORE-020) — تستهلكها
كل أبواب دخول الحسابات الثلاثة (اللوحة الموحّدة · التحرير · ضبط FSM
القديم الذي ما زال يفتحه زر المزامنة).
"""
from __future__ import annotations

import logging
import re

from aiogram.fsm.state import State, StatesGroup

logger = logging.getLogger(__name__)

# رقم سيريتيل السوري: 10 أرقام يبدأ بـ09 (شام 09{3,5,8}/سيريتيل 09{5,6,9})
_SYR_GSM_RE = re.compile(r"^09\d{8}$")
# [V23.4] بادئة شبكة سيريتيل حصراً: 096/097/098/099 (MTN = 093/094/095) —
# حساب سيريتيل كاش التاجر يقيم على رقم سيريتيل حصراً (بلاغ 2026-12-11).
_SYRIATEL_GSM_RE = re.compile(r"^09[6-9]\d{7}$")
_SHAM_ADDR_MAX = 128

# [V8-JOURNEY-FIX] كود العرض للزبون: 4..16 رقماً/حرفاً إنجليزياً (مثال 00293687)
_TSA_CODE_RE = re.compile(r"^[A-Za-z0-9]{4,16}$")


class TsaSetupState(StatesGroup):
    """FSM ضبط الوجهات والحسابات — قصير العمر (يُمسح فور الاستقبال).

    [V22-CAP] حالتا السعة: سقف المتجر الافتراضي + تحرير كود/سقف حساب قائم."""
    waiting_sham_address = State()
    waiting_syriatel_gsm = State()
    # [V8] سيريتيل: بعد الرقم (داخلي للتحقق) يُطلب كود العرض الذي يراه الزبون
    waiting_syriatel_code = State()
    # [V8] إدارة حسابات التناوب (تعدد حسابات سيريتيل — حد إيداع لكل حساب)
    waiting_acc_gsm = State()
    waiting_acc_code = State()
    # [V22-CAP] سقف الحساب الافتراضي + تحرير كود/سقف حساب قائم
    waiting_acc_cap = State()
    waiting_acc_edit = State()


def _lang_of(user) -> str:
    from config.settings import DEFAULT_LANGUAGE
    return user.language if user and user.language else DEFAULT_LANGUAGE


async def _is_manage_store(user) -> bool:
    """إعادة فحص داخلية (نمط FINAL-FIX MOD-005) — الميدلوير يفحص البادئة
    وهذا يفحص الدور للرسائل/الـ FSM."""
    from database.constants import UserRole
    return getattr(user, "role", None) in (UserRole.ADMIN, UserRole.SUPER_ADMIN)


# ── [V23.4] التحقق من صحة الحساب — محلياً (البادئة) وحياً (المزوّد) ─────────

def classify_gsm(gsm: str) -> tuple[bool, str | None]:
    """[V23.4] (صالح؟, مفتاح رسالة الخطأ) لرقم حساب سيريتيل كاش:
    صالح = بادئة سيريتيل 096→099 حصراً · صيغة سورية سليمة على شبكة أخرى
    (093/094/095 = MTN) → مفتاح البادئة · غير ذلك → المفتاح العام.
    كلا المفتاحين بنفس عرف tsaadm_setup_invalid_gsm القائم (رسالة خطأ،
    الحالة باقية لإعادة المحاولة)."""
    if _SYRIATEL_GSM_RE.match(gsm or ""):
        return True, None
    if _SYR_GSM_RE.match(gsm or ""):
        return False, "tsaadm_setup_invalid_gsm_syr"
    return False, "tsaadm_setup_invalid_gsm"


async def verify_account_live(gsm: str, code: str) -> tuple[str, str | None]:
    """[V23.4 — بلاغ المالك 2026-12-11 «يمكن إضافة أرقام بلا حساب فعلي +
    هل يجب أن يكون الرقم والكود صحيحين قبل قبول التحويل؟»] التحقق الحي من
    الثنائي لدى المزوّد النشط: نداء ``list_accounts`` **واحد** (خارج أي
    جلسة DB — CORE-020) يُقارن بما هو مرتبط فعلاً بواجهة الدفع:

    * ``("ok", None)`` — الرقم مرتبط والكود يطابق ``cash_code`` المزوّد
      (أو المزوّد لا يُرجع كوداً لهذا الحساب — الرقم مثبت وحده يكفي).
    * ``("code_mismatch", live_code)`` — الرقم مرتبط لكن الكود المرسل يخالف
      الكود الحي — رفض صريح بالكود الصحيح.
    * ``("not_linked", None)`` — الرقم غير مرتبط أصلاً (جذر بلاغ المالك —
      مثاله 0996465350: قبل اليوم كان يُحفظ ويَعِد الزبائن بكود وهمي).

    أخطاء نداء المزوّد (مفتاح/شبكة/اشتراك) **ترفع** ليتولى المستدعي
    التصنيف والسياسة (``enforce_account_live`` يحفظ بتحذير صريح — المزوّد
    قد يكون متوقفاً لحظة الإعداد الأولي، والحجب الكامل كان سيعيد بلاغ
    V23.1 «لم يُضف ولا أعرف السبب»)."""
    from services.payments import get_payment_provider
    provider = await get_payment_provider()
    for acc in await provider.list_accounts():
        if (getattr(acc, "kind", "") == "syriatel"
                and str(getattr(acc, "address", "")).strip() == gsm):
            live_code = getattr(acc, "cash_code", None)
            if live_code is not None and str(live_code).strip() != code:
                return "code_mismatch", str(live_code).strip()
            return "ok", None
    return "not_linked", None


async def enforce_account_live(message, lang: str, gsm: str,
                               code: str) -> tuple[bool, str]:
    """[V23.4] بوابة التحقق الحي عند دخول أي حساب (إضافة/تحرير/ضبط FSM):
    تُرسل رسالة الرفض هنا وتعيد ``(تابع؟, سطر النتيجة)`` يدمجه المستدعي
    برسالة التأكيد — الرفض لا يمس KV ولا الحالة (المشغّل يعيد المحاولة
    مباشرة). الحالات الأربع صادقة كلٌّ بسببها المسمّى:

    * غير مرتبط → رفض (tsaadm_acc_not_linked) · كود مخالف → رفض بالكود
      الصحيح (tsaadm_acc_code_mismatch).
    * مزوّد متعذر → حفظ **بتحذير مصنَّف** (tsaadm_acc_unverified — تصنيف
      _classify_balance_error نفسه: مفتاح 401/اشتراك 403/معدل 429/5xx/شبكة).
    * مطابق → سطر «تم التحقق» (tsaadm_acc_verified)."""
    try:
        verdict, detail = await verify_account_live(gsm, code)
    except Exception as exc:
        from utils.log_redaction import redact_sensitive
        from utils.translations import get_text
        logger.warning(
            "V23.4: تعذر التحقق الحي من حساب سيريتيل (gsm=%s, code=[REDACTED])"
            " — %s", gsm, redact_sensitive(str(exc))[:160])
        from modules.admin.handlers.admin_pay_balances import (
            _classify_balance_error)
        reason = _classify_balance_error(exc, lang)
        return True, "\n" + get_text("tsaadm_acc_unverified", lang,
                                     reason=reason)
    from utils.translations import get_text
    if verdict == "not_linked":
        logger.warning("V23.4: رفض إضافة حساب غير مرتبط بواجهة الدفع (gsm=%s)",
                       gsm)
        await message.answer(get_text("tsaadm_acc_not_linked", lang),
                             parse_mode="HTML")
        return False, ""
    if verdict == "code_mismatch":
        from utils.security import esc
        logger.warning("V23.4: رفض كود مخالف للمزوّد (gsm=%s, live=%s)",
                       gsm, detail)
        await message.answer(
            get_text("tsaadm_acc_code_mismatch", lang, code=esc(detail)),
            parse_mode="HTML")
        return False, ""
    return True, "\n" + get_text("tsaadm_acc_verified", lang)
