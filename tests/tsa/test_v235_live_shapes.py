"""tests/tsa/test_v235_live_shapes.py — [V23.5] الأشكال الحية لردود TSA.

بلاغ المالك (2026-12-11 — لقطات شاشة بعد نشر V23.4):
  * «عندما اضغط تحديث الرصيد…» — تنبيه «شبكة/مهلة» على خطأ TSA 400
    (رفض دائم من المزوّد، لا شبكة) + رصيد «0.0» معروض بجانبه.
  * «الآن يظهر التالي فقط» — رقم واحد يظهر للإضافة رغم أن لوحة
    tsa-api.com تعرض حسابين مربوطين فعلاً (0992601782 • 00293687
    رئيسي + 0996465350 • 72919207) — إضافة الثاني تُرفض «غير مرتبط».

الجذران المُبرهَنان هنا (بـ MockTransport على العميل الحقيقي — لا فيك
على المستوى الأعلى يخفي علة التحليل):
  1. رد ``accounts&action=list`` الحي ``data`` **قاموس مفاتيحه أنواع
     المزودات** (syriatel/shamcash/…) — عقد الشقيقة API SYRIA §3.2 —
     بينما كان القارئ يتوقع قائمة مسطحة → قائمة فارغة دائماً →
     ``verify_account_live`` يرفض كل رقم «غير مرتبط» → لا إضافة حساب
     منذ V23.4 (جذر «رقم واحد فقط»).
  2. ``success:false`` مع HTTP 200 على ``balance`` = فشل أعمال معلوم كان
     يُقرأ «رصيد 0.0» صامتاً (لا فحص للغلاف قط — الشحن أُصلح بF-O5/V18.1
     والرصيد لا) + 400 كان يُصنَّف «شبكة/مهلة» مضللاً بلا نص المزوّد.
"""
from __future__ import annotations

import httpx
import pytest

from services.tsa_errors import TsaPermanentError
from tests.tsa.conftest import make_client

# ── الرد الحي كما تعيده TSA لحساب المالك (لوحة شاشته 2026-12-11) ────────────
# حسابان سيريتيل مربوطان فعلاً (الأول رئيسي/«优先») + حقول حية إضافية
# (line_name/login_gsm/is_primary — لا يمسها التحليل: الفرز بحقول الصف).
LIVE_ACCOUNTS = {
    "success": True,
    "data": {
        "syriatel": [
            {"gsm": "0992601782", "cash_code": "00293687",
             "line_name": "2", "group_label": "bot",
             "login_gsm": "0992601782", "is_primary": True},
            {"gsm": "0996465350", "cash_code": "72919207",
             "line_name": "2", "group_label": "bot",
             "login_gsm": "0992601782", "is_primary": False},
        ],
        "shamcash": [
            {"account_address": "a8f3e2b1c9d04f5678901234abcdef01"}],
    },
}


# ══ G-1: الشكل الحي المتداخل يُفكَّك (جذر «غير مرتبط» لكل رقم) ═══════════

async def test_g1_client_parses_nested_live_shape():
    """رد الحي المتداخل (قاموس مفاتيحه أنواع المزودات) → الصفوف كلها."""
    client = make_client(lambda r: httpx.Response(200, json=LIVE_ACCOUNTS))
    rows = await client.list_accounts()
    gsms = [row.get("gsm") for row in rows if row.get("gsm") is not None]
    assert "0992601782" in gsms and "0996465350" in gsms
    assert any(row.get("account_address") for row in rows)


async def test_g1b_flat_legacy_shape_still_parsed():
    """توافق الشكل المسطح القديم (نمط V14-LIVE-ENVELOPE — الاختبارات القائمة)."""
    client = make_client(lambda r: httpx.Response(200, json={
        "data": [{"type": "shamcash", "account_address": "0x1"},
                 {"type": "syriatel", "gsm": "09", "cash_code": "11"}]}))
    rows = await client.list_accounts()
    assert len(rows) == 2 and rows[1]["gsm"] == "09"


# ══ G-3: حالة المالك حرفياً من طرف إلى طرف عبر المزوّد الحقيقي ════════════

def _patch_real_tsa(monkeypatch, live_body: dict) -> None:
    """مزوّد TSA حقيقي (TSAProvider + TsaClient بMockTransport) — يفحص
    علة التحليل نفسها لا فيكا فوقها."""
    client = make_client(lambda r: httpx.Response(200, json=live_body))

    import services.tsa_client as tsa_client_mod
    monkeypatch.setattr(tsa_client_mod, "get_tsa_client", lambda: client)

    from services.payments.providers.tsa import TSAProvider
    provider = TSAProvider()

    async def _fake_get():
        return provider

    import services.payments as pay_pkg
    import services.payments.registry as registry
    monkeypatch.setattr(pay_pkg, "get_payment_provider", _fake_get)
    monkeypatch.setattr(registry, "get_payment_provider", _fake_get)


async def test_g3_owner_case_bound_second_wallet_now_ok(monkeypatch):
    """0996465350 • 72919207 (مربوطة فعلاً في لوحة tsa-api.com) → «ok» —
    كانت تُرفض «غير مرتبط» قبل V23.5 رغم ربطها الفعلي (لقطة المالك)."""
    _patch_real_tsa(monkeypatch, LIVE_ACCOUNTS)
    from modules.admin.handlers.admin_pay_common import verify_account_live
    assert await verify_account_live("0996465350", "72919207") == ("ok", None)
    assert await verify_account_live("0992601782", "00293687") == ("ok", None)


async def test_g3b_code_mismatch_reports_live_code(monkeypatch):
    """كود مخالف → الرفض يحمل الكود الحي الصحيح (عقد V23.4 A-2 محفوظ
    على الرد الحي المتداخل)."""
    _patch_real_tsa(monkeypatch, LIVE_ACCOUNTS)
    from modules.admin.handlers.admin_pay_common import verify_account_live
    verdict, detail = await verify_account_live("0996465350", "11111111")
    assert verdict == "code_mismatch" and detail == "72919207"


# ══ G-4/G-5: غلاف success:false مع HTTP 200 يرفع (لا «0.0» صامتة) ════════

async def test_g4_syriatel_balance_envelope_false_raises():
    """فشل أعمال بHTTP 200 (success:false) → رفع بنص المزوّد لا صفر صامت."""
    client = make_client(lambda r: httpx.Response(200, json={
        "success": False, "error": "لا يوجد حساب Syriatel مرتبط بهذا الرقم"}))
    with pytest.raises(TsaPermanentError) as ei:
        await client.syriatel_balance("0996465350")
    assert "لا يوجد حساب" in str(ei.value)


async def test_g5_sham_balances_envelope_false_raises():
    client = make_client(lambda r: httpx.Response(200, json={
        "success": False, "error": "تعذّر الوصول للمحفظة"}))
    with pytest.raises(TsaPermanentError):
        await client.sham_balances()


async def test_g5b_live_success_balance_still_read():
    """الشكل الحي الناجح data.balance يُقرأ (والتوافقي المسطح القائم)."""
    client = make_client(lambda r: httpx.Response(200, json={
        "success": True, "data": {"gsm": "0992601782", "balance": "482500"}}))
    from decimal import Decimal
    assert await client.syriatel_balance("0992601782") == Decimal("482500")


# ══ G-7: تصنيف 400/الرد المرفوض بنص المزوّد لا «شبكة/مهلة» ═══════════════

def test_g7_balance_error_classifier_rejected_bucket():
    """400 (رفض دائم) → صنف «رفض المزوّد» بنص الخطأ الحرفي من raw.error —
    كان يسقط في «شبكة/مهلة» المضلل (لقطة المالك: TSA 400 بشبكة/مهلة)."""
    from modules.admin.handlers.admin_pay_balances import (
        _classify_balance_error)
    exc = TsaPermanentError(
        'TSA 400: {"success":false,"error":"..."}',
        status_code=400,
        raw={"success": False, "error": "رفض عملية الرصيد لهذا الرقم"})
    text = _classify_balance_error(exc, "ar")
    assert "رفض المزوّد" in text          # tsaadm_bal_err_rejected
    assert "رفض عملية الرصيد" in text     # نص المزوّد حرفياً لا مبتلع
    assert "شبكة/مهلة" not in text       # التصنيف المضلل المتقاعد لهذه الحالة


def test_g7b_i18n_keys_present_both_languages():
    import json
    for path in ("utils/locales/ar.json", "utils/locales/en.json"):
        data = json.load(open(path, encoding="utf-8"))
        assert "tsaadm_bal_err_rejected" in data, path
