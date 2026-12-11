"""tests/tsa/test_v234_validate_unmix.py — [V23.4] التحقق الحي من الحسابات
+ فصل التلقائي عن اليدوي نهائياً.

بلاغ المالك الحاكم (2026-12-11 — الرسالة الرابعة بعد تسليم V23.2):
  1. «يمكن إضافة أرقام بلا حساب سيريتيل كاش فعلي (مثال: 0996465350) —
     لا يوجد validation».
  2. «قبل إضافة API من TSA يمكن تفعيل طرق دفع تلقائية للزبون لكن عند
     الاستخدام يحوّل لطريقة يدوية بدون تعليمات».
  3. الحل الذي رسمه المالك بنفسه: «عدم خلط التحويل التلقائي باليدوي نهائياً».
  4. سؤال المالك: «هل يجب أن يكون الرقم والرمز صحيحين قبل قبول التحويل؟» —
     الجواب المنفَّذ: نعم — رقم+كود حياً لدى المزوّد قبل قبول الحساب
     (find_tx الشرط الثلاثي بقي حارس ما قبل الائتمان كما كان).

الحرّاس (العدة: نمط test_v22_capacity الحرفي — بلا شبكة قط):
  * A-1 غير مرتبط لدى المزوّد → رفض صريح بلا أي كتابة KV.
  * A-2 مرتبط لكن الكود يخالف cash_code المزوّد → رفض بالكود الصحيح نصاً.
  * A-3 مرتبط ومطابق → الحفظ + سطر «تم التحقق».
  * A-4 المزوّد متعذر (يرفع) → الحفظ بتحذير مصنّف (لا حجب الإعداد).
  * A-5 رقم MTN (093…) → رفض بادئة سيريتيل المحلي بلا أي نداء مزوّد.
  * A-6 تحرير كود الرئيسي بمخالفة المزوّد → رفض (نفس البوابة في كل الأبواب).
  * A-7 مسار ضبط FSM القديم (يفتحه زر المزامنة) بنفس البوابة.
  * U-2 كل الطرق تلقائية غير جاهزة (بلا يدوي) → تنبيه «لا طرق» لا شاشة
    فارغة — التصفية تعمل من طرف الزبون (U-1 الموجب داخل test_v20_g1).
"""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock

from database.constants import UserRole
from database.models import User


async def set_kv(monkeypatch, values: dict):
    from tests.tsa.conftest import patch_settings_store
    patch_settings_store(monkeypatch, values)


def make_admin(uid: int = 991):
    return User(telegram_id=uid, username="adm", language="ar",
                role=UserRole.ADMIN, balance=0)


def make_customer(uid: int = 911):
    return User(telegram_id=uid, username="cust", language="ar",
                role=UserRole.USER, balance=0)


class FakeMsg:
    def __init__(self, text=None):
        self.text = text
        self.answer = AsyncMock()
        self.bot = MagicMock()
        self.chat = MagicMock()
        self.chat.id = 50
        self.message_id = 700


class FakeCb:
    def __init__(self, data: str):
        self.data = data
        self.answered: list[str] = []
        self.message = MagicMock()
        self.message.edit_text = AsyncMock()
        self.bot = MagicMock()

    async def answer(self, text=None, show_alert=False):
        self.answered.append(text or "")


class FakeState:
    def __init__(self, data=None):
        self.data = dict(data or {})
        self.states: list = []

    async def get_data(self):
        return self.data

    async def update_data(self, **kw):
        self.data.update(kw)

    async def set_state(self, st):
        self.states.append(st)

    async def clear(self):
        self.data = {}


class _FakeProvider:
    """فيك المزوّد النشط: حسابات مرتبطة معروفة + رفع اختياري (A-4)."""

    name = "tsa"

    def __init__(self, accounts=None, raise_exc=None):
        self._accounts = accounts or []
        self._raise = raise_exc

    @property
    def capabilities(self):
        from services.payments.base import ProviderCapabilities
        return ProviderCapabilities()

    async def list_accounts(self):
        if self._raise:
            raise self._raise
        return self._accounts


def _acc(kind: str, address: str, cash_code=None):
    from services.payments.base import LinkedAccount
    return LinkedAccount(kind=kind, network="", address=address,
                         cash_code=cash_code)


def _patch_provider(monkeypatch, provider):
    async def _fake_get():
        return provider
    import services.payments as pay_pkg
    import services.payments.registry as registry
    monkeypatch.setattr(pay_pkg, "get_payment_provider", _fake_get)
    monkeypatch.setattr(registry, "get_payment_provider", _fake_get)


def _answered(msg) -> str:
    return " ".join(str(c.args[0]) for c in msg.answer.await_args_list)


# ══ A-1: غير مرتبط → رفض بلا كتابة ═══════════════════════════════════════

async def test_a1_not_linked_rejected_no_write(monkeypatch):
    """[V23.4 — جذر بلاغ المالك حرفياً] مثاله 0996465350: صيغة سليمة
    وبادئة سيريتيل لكنه ليس مرتبطاً بواجهة الدفع → رفض صريح، صفر كتابة
    KV، ولا «أُضيف الحساب» كاذبة (عقد V23.1 محفوظ في أبوابه الجديدة)."""
    from modules.admin.handlers import admin_pay_accounts_add as add_mod
    values = {}
    await set_kv(monkeypatch, values)
    # لدى المزوّد حساب آخر فقط — 0996465350 ليس بينها
    _patch_provider(monkeypatch, _FakeProvider(
        [_acc("syriatel", "0992603456", "00293699")]))
    msg = FakeMsg("0996465350 • 12345678")
    st = FakeState()
    await add_mod.tsa_accounts_gsm_save(msg, st, make_admin())
    text = _answered(msg)
    assert "غير مرتبط" in text                       # tsaadm_acc_not_linked
    assert "أُضيف" not in text and "الحساب الرئيسي" not in text
    assert values == {}                              # لا كتابة KV إطلاقاً
    assert st.states == []                           # الحالة باقية (إعادة محاولة)


# ══ A-2: كود مخالف → رفض بالكود الصحيح ═══════════════════════════════════

async def test_a2_code_mismatch_rejected_with_live_code(monkeypatch):
    """مرتبط لكن الكود المرسل يخالف cash_code لدى المزوّد → رفض يذكر الكود
    الصحيح (المشغّل يرى التصحيح فوراً) بلا أي كتابة."""
    from modules.admin.handlers import admin_pay_accounts_add as add_mod
    values = {}
    await set_kv(monkeypatch, values)
    _patch_provider(monkeypatch, _FakeProvider(
        [_acc("syriatel", "0992603456", "00293699")]))
    msg = FakeMsg("0992603456 • 11112222")
    await add_mod.tsa_accounts_gsm_save(msg, FakeState(), make_admin())
    text = _answered(msg)
    assert "لا يطابق" in text                       # tsaadm_acc_code_mismatch
    assert "00293699" in text                       # الكود الصحيح نصاً
    assert values == {}


# ══ A-3: مطابق → الحفظ + «تم التحقق» ═════════════════════════════════════

async def test_a3_linked_matching_saved_verified_note(monkeypatch):
    """مرتبط والكود يطابق المزوّد → الحفظ + سطر «تم التحقق من الحساب لدى
    المزوّد» (رؤية V23.2 «الزبائن سيرون الآن N أكواد» باقية معه)."""
    from modules.admin.handlers import admin_pay_accounts_add as add_mod
    values = {}
    await set_kv(monkeypatch, values)
    _patch_provider(monkeypatch, _FakeProvider(
        [_acc("syriatel", "0992603456", "00293699")]))
    msg = FakeMsg("0992603456 • 00293699")
    await add_mod.tsa_accounts_gsm_save(msg, FakeState(), make_admin())
    text = _answered(msg)
    assert "تم التحقق من الحساب" in text             # tsaadm_acc_verified
    assert "الزبائن سيرون الآن كوداً واحداً" in text  # V23.2 باقية
    assert values.get("tsa_syriatel_gsm") == "0992603456"
    assert values.get("tsa_syriatel_cash_code") == "00293699"


# ══ A-4: المزوّد متعذر → حفظ بتحذير مصنّف ════════════════════════════════

async def test_a4_provider_down_saved_with_warning(monkeypatch):
    """نداء المزوّد يرفع (401 مفتاح) → الحفظ يتابع **بتحذير مصنّف** — لا
    حجب الإعداد بمزوّد متوقف (كان سيعيد بلاغ V23.1 «لم يُضف ولا أعرف
    السبب») والفقد معلَن نصاً لا صامت."""
    from services.tsa_errors import TsaAuthError
    from modules.admin.handlers import admin_pay_accounts_add as add_mod
    values = {}
    await set_kv(monkeypatch, values)
    _patch_provider(monkeypatch, _FakeProvider(
        raise_exc=TsaAuthError("TSA 401 (مفتاح غير صالح)")))
    msg = FakeMsg("0992603456 • 00293699")
    await add_mod.tsa_accounts_gsm_save(msg, FakeState(), make_admin())
    text = _answered(msg)
    assert "تعذّر التحقق الحي" in text               # tsaadm_acc_unverified
    assert "أُضيف" in text or "الحساب الرئيسي" in text   # الحفظ حدث فعلاً
    assert values.get("tsa_syriatel_gsm") == "0992603456"
    # التصنيف: مفتاح 401 يظهر في التحذير (نص مصنّف لا استثناء خام)
    assert "401" in text or "مفتاح" in text


# ══ A-5: بادئة سيريتيل محلياً — بلا نداء مزوّد ═══════════════════════════

async def test_a5_mtn_prefix_rejected_locally_no_provider_call(monkeypatch):
    """093xxxxxxx (MTN) → رفض محلي برسالة البادئة (tsaadm_setup_invalid_
    gsm_syr) **قبل** أي نداء مزوّد — classify_gsm حارس الوحدة أيضاً."""
    from modules.admin.handlers.admin_pay_common import classify_gsm
    from modules.admin.handlers import admin_pay_accounts_add as add_mod
    # حارس الوحدة: سيريتيل يقبل · MTN وغيره يرفض بمفتاح البادئة
    assert classify_gsm("0991234567") == (True, None)
    assert classify_gsm("0961234567") == (True, None)
    ok, key = classify_gsm("0931234567")
    assert ok is False and key == "tsaadm_setup_invalid_gsm_syr"
    assert classify_gsm("1234") == (False, "tsaadm_setup_invalid_gsm")

    calls = {"n": 0}

    class _Raising:
        name = "tsa"

        async def list_accounts(self):
            calls["n"] += 1
            raise AssertionError("يجب ألا يُستدعى المزوّد لرقم MTN")

    _patch_provider(monkeypatch, _Raising())
    values = {}
    await set_kv(monkeypatch, values)
    msg = FakeMsg("0931234567 • 12345678")
    await add_mod.tsa_accounts_gsm_save(msg, FakeState(), make_admin())
    text = _answered(msg)
    assert "ليس من شبكة سيريتيل" in text            # رسالة البادئة التعليمية
    assert values == {} and calls["n"] == 0         # صفر كتابة وصفر نداء


# ══ A-6: بوابة التحرير — نفس التحقق في باب تحرير الكود ════════════════════

async def test_a6_edit_primary_code_mismatch_rejected(monkeypatch):
    """تحرير كود الرئيسي (idx=0) بمخالفة المزوّد → رفض (بلا كتابة) —
    بوابة التحقق تحكم كل الأبواب لا باب الإضافة وحده."""
    from modules.admin.handlers import admin_pay_accounts as acc_mod
    values = {"tsa_syriatel_gsm": "0992603456",
              "tsa_syriatel_cash_code": "00293699",
              "tsa_syriatel_accounts": json.dumps([])}
    await set_kv(monkeypatch, values)
    _patch_provider(monkeypatch, _FakeProvider(
        [_acc("syriatel", "0992603456", "00293699")]))
    msg = FakeMsg("11112222")
    st = FakeState({"acc_edit_idx": 0})
    await acc_mod.tsa_accounts_edit_save(msg, st, make_admin())
    text = _answered(msg)
    assert "لا يطابق" in text and "00293699" in text
    assert values["tsa_syriatel_cash_code"] == "00293699"   # الكود لم يُمسس


# ══ A-7: مسار ضبط FSM القديم (زر المزامنة) بنفس البوابة ══════════════════

async def test_a7_legacy_setup_code_gate(monkeypatch):
    """tsa_setup_code_save (الباب الذي ما زال يفتحه زر «➕ إضافة كوجهة»
    في شاشة المزامنة): إكمال الثنائي برقم غير مرتبط → رفض بلا كتابة كود."""
    from modules.admin.handlers import admin_pay_setup as setup_mod
    values = {"tsa_syriatel_gsm": "0996465350"}
    await set_kv(monkeypatch, values)
    _patch_provider(monkeypatch, _FakeProvider(
        [_acc("syriatel", "0992603456", "00293699")]))
    msg = FakeMsg("12345678")
    st = FakeState()
    await setup_mod.tsa_setup_code_save(msg, st, make_admin())
    text = _answered(msg)
    assert "غير مرتبط" in text
    assert "tsa_syriatel_cash_code" not in values
    assert st.states == []


# ══ U-2: كل الطرق تلقائية غير جاهزة → «لا طرق» (لا شاشة فارغة) ═══════════

async def test_u2_all_auto_unready_no_methods_alert(monkeypatch):
    """[قرار «لا خلط» من طرف الزبون] طرق ذات كود كلها غير جاهزة (بلا
    يدوية) → تنبيه «لا توجد طرق دفع» الصادق (كانت تُعرض ثم تسقط رحلة
    يدوية بلا تعليمات)."""

    class _M:
        def __init__(self, mid, name, code):
            self.id, self.name, self.code = mid, name, code
            self.description_ar = self.description_en = ""

    from modules.wallet.handlers import wallet as wallet_mod
    from services import deposit_auto_service

    async def _methods(only_active=True):
        return [_M(5, "سيريتيل كاش", "syriatel_cash"),
                _M(6, "شام كاش", "sham_cash")]
    monkeypatch.setattr(wallet_mod.payment_service, "get_all_payment_methods",
                        staticmethod(_methods))

    async def _ready(provider):
        return False
    monkeypatch.setattr(deposit_auto_service, "is_auto_journey_ready", _ready)
    await set_kv(monkeypatch, {})
    cb = FakeCb("wallet:deposit")
    await wallet_mod.deposit_step1(cb, FakeState(), make_customer())
    assert cb.answered and "لا توجد" in cb.answered[0]   # wallet_no_methods
    assert cb.message.edit_text.await_count == 0          # لا شاشة فارغة


# ══ بوابة i18n — مفاتيح V23.4 بالعربية والإنجليزية ═══════════════════════

def test_v234_i18n_keys_present():
    import json as _json
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent.parent
    ar = _json.loads((root / "utils/locales/ar.json").read_text(encoding="utf-8"))
    en = _json.loads((root / "utils/locales/en.json").read_text(encoding="utf-8"))
    keys = [
        "tsaadm_acc_not_linked", "tsaadm_acc_code_mismatch",
        "tsaadm_acc_verified", "tsaadm_acc_unverified",
        "tsaadm_setup_invalid_gsm_syr", "wallet_method_unavailable",
    ]
    for key in keys:
        assert key in ar, f"مفقود بالعربية: {key}"
        assert key in en, f"missing in English: {key}"
    # المتقاعد حُذف من اللغتين (قرار «لا خلط» — صفر مستدعين)
    assert "wallet_manual_notice" not in ar
    assert "wallet_manual_notice" not in en
