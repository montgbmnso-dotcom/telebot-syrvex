#!/usr/bin/env python3
"""scripts/v234_texts.py — [V23.4] ترقيع مفاتيح اللغتين مرة واحدة آلياً.

+6 مفاتيح (تحقق الحساب الحي + غير المتاحة للزبون) · −1 (wallet_manual_notice
تقاعد مع قرار «لا خلط التلقائي باليدوي» — صفر مستدعين).

الترتيب محفوظ حرفياً: الإدراج عند مرساة مجاورة مفهومياً (tsaadm_acc_*
مع مفاتيح الحسابات · setup_invalid_gsm_syr بعد أخيها · wallet_method_
unavailable مكان رسالة الإشعار المتقاعدة).
"""
from __future__ import annotations

import json
from collections import OrderedDict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

NEW_KEYS = {
    # ── التحقق الحي من حساب سيريتيل عند الإضافة/التحرير (بلاغ 2026-12-11) ──
    "tsaadm_acc_not_linked": {
        "ar": "❌ هذا الرقم غير مرتبط بواجهة الدفع (TSA) — لا يمكن قبوله.\n"
              "اربط الحساب أولاً من لوحة TSA (صفحة الحسابات المرتبطة) ثم أعد الإضافة. لم يُحفظ شيء.",
        "en": "❌ This number is not linked to the payment gateway (TSA) — it cannot be accepted.\n"
              "Link the account in the TSA panel (linked accounts page) first, then add it again. Nothing was saved.",
    },
    "tsaadm_acc_code_mismatch": {
        "ar": "❌ الكود المرسل لا يطابق كود هذا الحساب لدى المزوّد — الكود الصحيح للرقم هو {code}.\n"
              "أعد الإرسال بالكود الصحيح. لم يُحفظ شيء.",
        "en": "❌ The sent code does not match this account's code at the provider — the correct code for this number is {code}.\n"
              "Send it again with the correct code. Nothing was saved.",
    },
    "tsaadm_acc_verified": {
        "ar": "✅ تم التحقق من الحساب لدى المزوّد (مرتبط والكود مطابق).",
        "en": "✅ Account verified with the provider (linked, code matches).",
    },
    "tsaadm_acc_unverified": {
        "ar": "⚠️ تعذّر التحقق الحي من الحساب لدى المزوّد ({reason}) — حُفظ محلياً؛ "
              "تحقق منه يدوياً (🔄 مزامنة الأرصدة أو 🩺 فحص الاتصال) عند عودة الواجهة.",
        "en": "⚠️ Live verification with the provider failed ({reason}) — saved locally; "
              "verify it manually (🔄 balances sync or 🩺 connection check) once the gateway is back.",
    },
    # ── بادئة سيريتيل (096→099) — رسالة تعليمية أدق من العامة ──
    "tsaadm_setup_invalid_gsm_syr": {
        "ar": "❌ الرقم صيغته سورية سليمة لكنه ليس من شبكة سيريتيل — حسابات سيريتيل كاش "
              "تكون على أرقام سيريتيل حصراً (096 / 097 / 098 / 099)",
        "en": "❌ Valid Syrian format, but not a Syriatel-network number — Syriatel Cash "
              "accounts live on Syriatel numbers only (096 / 097 / 098 / 099)",
    },
    # ── قرار «لا خلط تلقائي/يدوي»: طريقة تلقائية غير جاهزة → غير متاحة ──
    "wallet_method_unavailable": {
        "ar": "⛔ هذه الطريقة غير متاحة مؤقتاً — اختر طريقة أخرى من القائمة.",
        "en": "⛔ This method is temporarily unavailable — please choose another one from the list.",
    },
}

# مراسي الإدراج (بعد هذا المفتاح بالترتيب القائم حرفياً)
ANCHORS = {
    "tsaadm_acc_not_linked": "tsaadm_acc_codes_now_multi",
    "tsaadm_acc_code_mismatch": "tsaadm_acc_not_linked",
    "tsaadm_acc_verified": "tsaadm_acc_code_mismatch",
    "tsaadm_acc_unverified": "tsaadm_acc_verified",
    "tsaadm_setup_invalid_gsm_syr": "tsaadm_setup_invalid_gsm",
    "wallet_method_unavailable": "wallet_method_legend",
}
RETIRED = ["wallet_manual_notice"]


def patch(lang: str) -> None:
    path = ROOT / "utils" / "locales" / f"{lang}.json"
    data = json.loads(path.read_text(encoding="utf-8"),
                     object_pairs_hook=OrderedDict)
    for key in RETIRED:
        assert key in data, f"{key} يجب أن يكون موجوداً قبل الترقيع ({lang})"
        del data[key]
    for key, texts in NEW_KEYS.items():
        assert key not in data, f"{key} موجود أصلاً ({lang})"
        anchor = ANCHORS[key]
        assert anchor in data, f"المرساة {anchor} غير موجودة ({lang})"
        out = OrderedDict()
        for k, v in data.items():
            out[k] = v
            if k == anchor:
                out[key] = texts[lang]
        data = out
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    print(f"{lang}: +{len(NEW_KEYS)} -{len(RETIRED)} → {len(data)} مفتاحاً")


if __name__ == "__main__":
    patch("ar")
    patch("en")
