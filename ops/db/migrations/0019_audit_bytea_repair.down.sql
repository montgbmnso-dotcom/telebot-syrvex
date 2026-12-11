-- 0019_audit_bytea_repair.down.sql — عكس 0019 (نظري فقط — لا يُستعمل عملياً)
--
-- عقد المستودع هو VARCHAR/TEXT (0019 هو الأصلح)، والعكس يعيد الانحراف
-- عمداً — يُقدَّم فقط لاكتمال عرف «كل ترحيل له down» (مثل 0001 نفسه:
-- down يعيد بناء الحالة ما قبل الترحيل بأفضل جهد).
--
-- لا عكس فعلي للأعمدة (تحويل text→bytea يفقد ضمان UTF-8 ويكسر التطبيق) —
-- «العملية غير قابلة للعكس» موثّقة بذات أسلوب 0004_drop_legacy_tables.
SELECT '0019 audit bytea repair is intentionally irreversible: the repo contract (VARCHAR/TEXT) is the correct schema. To revert, restore from backup taken before 0019 was applied.' AS notice;
