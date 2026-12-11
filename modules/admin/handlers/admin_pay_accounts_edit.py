"""modules/admin/handlers/admin_pay_accounts_edit.py — ✏️ تحرير حسابات
سيريتيل كاش (كود/سقف/استبدال الرئيسي) [V23.4-SPLIT · انقسام عن
admin_pay_accounts].

[عرف V10-SPLIT — «الوظيفة الجديدة لا تدخل ميزانية ملف قائم → ملف شقيق
في موديولها»]: admin_pay_accounts (لوحة الحسابات الموحّدة) تجاوز حد الـ500
بعد حرّاس V23.4 (بوابة التحقق الحي في مسار التحرير) — مسار التحرير
(prompt + save) ينتقل هنا بكامله بلا أي تغيير سلوكي، وadmin_pay_accounts
يعيد تصدير الرمزين (ADR-0003: كل مستورد قائم — الاختبارات تستورد
``admin_pay_accounts.tsa_accounts_edit_save`` — يعمل بلا تعديل).

[V23.4 — بوابة التحقق الحي في كل الأبواب]: تحرير كود حساب قائم يتحقق
هو أيضاً من الثنائي (رقم الحساب القائم + الكود الجديد) لدى المزوّد —
رفض صريح للمخالف، تحذير مصنّف عند تعذر النداء، سطر «تم التحقق» للمطابق —
نفس مساعدات admin_pay_common (مقياس واحد لكل الأبواب).
"""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from services.settings_service import settings_service
from utils.callback_factories import TsaAdminCallback
from utils.security import esc
from utils.translations import get_text

from modules.admin.handlers.admin_pay_common import (
    _SYR_GSM_RE,
    _TSA_CODE_RE,
    TsaSetupState,
    _is_manage_store,
    _lang_of,
    classify_gsm,
    enforce_account_live,
)

router = Router()
logger = logging.getLogger(__name__)

_ACC_GSM_RE = _SYR_GSM_RE
_ACC_CODE_RE = _TSA_CODE_RE

# [V23-HUB] المسار المشترك للحفظ + الإدخال الموحّد — الموديول الشقيق
# (استيراد مؤجل داخل الدوال للـ prompt فقط؛ هنا للرموز النقية).
from modules.admin.handlers.admin_pay_accounts_add import (  # noqa: E402,F401
    _split_combined,
    _parse_cap,
    _save_account_pair,
)


@router.callback_query(TsaAdminCallback.filter(F.action == "acc_edit"))
async def tsa_accounts_edit_prompt(callback: CallbackQuery,
                                   callback_data: TsaAdminCallback,
                                   user, state: FSMContext):
    """[V22-CAP → V23-HUB] تحرير حساب بالفهرس (0 = الرئيسي): «كود» أو
    «كود • سقف» — وللرئيسي حصراً «رقم • كود • سقف؟» يستبدل الحساب كاملاً."""
    lang = _lang_of(user)
    if not await _is_manage_store(user):
        return await callback.answer(get_text("err_no_permission", lang),
                                     show_alert=True)
    try:
        idx = int(str(callback_data.value or "0"))
    except (TypeError, ValueError):
        idx = 0
    await state.update_data(acc_edit_idx=idx)
    await state.set_state(TsaSetupState.waiting_acc_edit)
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(
        text=get_text("btn_cancel", lang),
        callback_data=TsaAdminCallback(action="accounts").pack()))
    current = ""
    if idx == 0:
        current = await settings_service.get_tsa_syriatel_cash_code()
    else:
        accounts = await settings_service.get_tsa_syriatel_accounts()
        if 1 <= idx <= len(accounts):
            current = str(accounts[idx - 1].get("code") or "")
    prompt = get_text("tsaadm_acc_edit_prompt", lang)
    if idx == 0:
        prompt += "\n" + get_text("tsaadm_acc_edit_primary_hint", lang)
    if current:
        prompt += "\n" + get_text("tsaadm_setup_current", lang,
                                   current=esc(current))
    await callback.message.edit_text(
        prompt, reply_markup=kb.as_markup(), parse_mode="HTML")
    await callback.answer()


@router.message(TsaSetupState.waiting_acc_edit)
async def tsa_accounts_edit_save(message: Message, state: FSMContext, user):
    """حفظ التحرير: «كود» أو «كود • سقف» · الرئيسي يقبل أيضاً استبدالاً
    كاملاً «رقم • كود • سقف؟» (رقم يطابق صيغة 09XXXXXXXX → استبدال).

    [V23.4 — بوابة التحقق الحي]: الاستبدال الكامل يمر بـ _save_account_pair
    (بوابتها داخلية)؛ تحرير الكود وحده يتحقق هنا برقم الحساب القائم —
    الرفض يُبقي الخطوة قائمة لإعادة المحاولة (لا كتابة جزئية)."""
    lang = _lang_of(user)
    if not await _is_manage_store(user):
        await state.clear()
        await message.answer(get_text("err_no_permission", lang))
        return
    data = await state.get_data()
    try:
        idx = int(data.get("acc_edit_idx") or 0)
    except (TypeError, ValueError):
        idx = 0
    raw = (message.text or "").strip()
    parts = _split_combined(raw)

    # [V23-HUB] استبدال الرئيسي كاملاً: «رقم • كود • سقف؟» — [V23.4] بوابة
    # بادئة سيريتيل قبل أي شيء (093/094/095 = MTN → رسالة البادئة الصريحة).
    if (idx == 0 and len(parts) in (2, 3)
            and _ACC_GSM_RE.match(parts[0])):
        valid, err_key = classify_gsm(parts[0])
        if not valid:
            await message.answer(get_text(err_key, lang))
            return
        if not _ACC_CODE_RE.match(parts[1]):
            await message.answer(get_text("tsaadm_setup_invalid_code", lang))
            return
        cap = None
        if len(parts) == 3:
            cap = _parse_cap(parts[2])
            if cap < 0:
                await message.answer(get_text("tsaadm_acc_cap_invalid",
                                               lang))
                return
        await _save_account_pair(message, state, user, lang,
                                 parts[0], parts[1], cap,
                                 force_primary=True)
        return

    code_part, cap = raw, None
    if len(parts) == 2:
        parsed_cap = _parse_cap(parts[1])
        if parsed_cap >= 0:
            code_part, cap = parts[0], parsed_cap
    if not _ACC_CODE_RE.match(code_part):
        await message.answer(get_text("tsaadm_setup_invalid_code", lang))
        return
    # [V23.4 — نفس بوابة التحقق الحي في كل الأبواب]: تحرير كود حساب قائم
    # يتحقق هو أيضاً من الثنائي (رقم الحساب القائم + الكود الجديد) — لا كود
    # يخالف المزوّد بعد اليوم من باب التحرير.
    if idx == 0:
        edit_gsm = str(await settings_service.get_tsa_syriatel_gsm() or "")
    else:
        _accounts = await settings_service.get_tsa_syriatel_accounts()
        if not (1 <= idx <= len(_accounts)):
            await message.answer(get_text("err_generic_short", lang))
            return
        edit_gsm = str(_accounts[idx - 1].get("gsm") or "")
    ok, verify_note = await enforce_account_live(
        message, lang, edit_gsm, code_part)
    if not ok:
        return
    await state.clear()
    from database.manager import db_manager
    if idx == 0:
        saved = await settings_service.set_setting(
            "tsa_syriatel_cash_code", code_part,
            admin_id=user.telegram_id)
        if not saved:
            # [V22.1-HOTFIX] فشل الكتابة → فشل صريح لا نجاح كاذب.
            logger.error("V22.1: فشل حفظ كود الرئيسي المعدّل (DB)")
            await message.answer(
                get_text("tsaadm_accounts_save_failed", lang))
            return
        # إعادة الكتابة بقيمة فارغة = العودة لسقف المتجر الافتراضي
        saved_cap = await settings_service.set_setting(
            "tsa_syriatel_primary_cap",
            str(cap) if cap is not None else "",
            admin_id=user.telegram_id)
        if not saved_cap:
            logger.error("V22.1: فشل حفظ سقف الرئيسي المعدّل (DB)")
            await message.answer(
                get_text("tsaadm_accounts_save_failed", lang))
            return
        await db_manager.add_audit_log(
            admin_id=user.telegram_id, action="TSA_SETTINGS_UPDATED",
            target_type="TSA", target_id="tsa_syriatel_cash_code",
            details=f"تحرير كود الرئيسي = [REDACTED]"
                    f"{' · سقف خاص ' + str(cap) + ' ل.س' if cap is not None else ''}")
    else:
        accounts = await settings_service.get_tsa_syriatel_accounts()
        if not (1 <= idx <= len(accounts)):
            await message.answer(get_text("err_generic_short", lang))
            return
        acc = accounts[idx - 1]
        acc["code"] = code_part
        if cap is None:
            acc.pop("cap", None)
        else:
            acc["cap"] = int(cap)
        saved = await settings_service.set_tsa_syriatel_accounts(
            accounts, admin_id=user.telegram_id)
        if not saved:
            # [V22.1-HOTFIX] فشل الكتابة → فشل صريح لا نجاح كاذب.
            logger.error("V22.1: فشل حفظ تحرير حساب إضافي (DB)")
            await message.answer(
                get_text("tsaadm_accounts_save_failed", lang))
            return
        await db_manager.add_audit_log(
            admin_id=user.telegram_id, action="TSA_SETTINGS_UPDATED",
            target_type="TSA", target_id="tsa_syriatel_accounts",
            details=f"تحرير حساب #{idx} gsm={acc.get('gsm')} "
                    f"code=[REDACTED]{'' if cap is None else f' · cap={cap}'}")
    await message.answer(
        get_text("tsaadm_acc_edit_saved", lang, code=esc(code_part))
        + verify_note,
        parse_mode="HTML")
    from modules.admin.handlers.admin_pay_accounts import _ops_screen_payload
    text, markup = await _ops_screen_payload(lang)
    await message.answer(text, reply_markup=markup, parse_mode="HTML")
