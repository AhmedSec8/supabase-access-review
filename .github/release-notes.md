0.2.1 repairs the picture and the links of the page on PyPI. The program is the same as 0.2.0.

**New since 0.1.2**

- Install by name: `uvx supabase-access-review demo --open`, or `pip install supabase-access-review`.
- On GitHub without a terminal: `supabase-access-review init` writes a workflow that drafts the table of permissions while there is no `access.yaml`, and reviews once there is one. The Action takes `task: draft`.
- The result in the pull request: with `comment: true`, one comment that says what the change opens, what it closes and what could not be decided.
- The draft works on more apps of other people, and says what to do when it cannot start one.

**Limits, as measured**

- The draft made 2 of 9 open source Supabase apps ready to review by itself. The others need a correction or fail, for the reasons in `docs/COMPATIBILITY.md`.
- A draft made from the intact invoice desk found 2 of the 4 changes made on purpose in the comparison. The last two are found only when a person writes who may remove documents and what an assistant may do.
- A pull request from a fork gets no comment, because GitHub does not let it write. The result is still on the page of its run.
- rlsautotest and supashield are faster and need no file. What each does better is in `docs/COMPARISON.md`.

**The files**

- `supabase-access-review-VERSION.zip`: the complete source code, with the invoice desk, all tests, the documents and the examples.
- The `.whl` and the `.tar.gz`: the same packages as on PyPI. It needs Python 3.10 or newer, and Docker and Node.js for a Supabase on your computer.
- `sample-report-before.html` and `sample-report-after.html`: a real run after four rules of the invoice desk were changed on purpose, and after the repair. Each has Arabic and English.
- `SHA256SUMS.txt`: the checksums of these files.

More in the [README](https://github.com/AhmedSec8/supabase-access-review#readme).

---

الإصدار 0.2.1 يصلح الصورة والروابط في صفحة PyPI. البرنامج نفسه كما في 0.2.0.

**الجديد منذ 0.1.2**

- التثبيت بالاسم: <code dir="ltr">uvx supabase-access-review demo --open</code> أو <code dir="ltr">pip install supabase-access-review</code>.
- على GitHub دون طرفية: الأمر <code dir="ltr">supabase-access-review init</code> يكتب ملف عمل يصوغ مسودة جدول الصلاحيات ما دام <code dir="ltr">access.yaml</code> غير موجود، ثم يراجع بعد إضافته. والـ Action يقبل <code dir="ltr">task: draft</code>.
- النتيجة داخل طلب التعديل: مع <code dir="ltr">comment: true</code> يظهر تعليق واحد يقول ماذا يفتح التعديل، وماذا يغلق، وما لم يمكن الحكم عليه.
- المسودة تعمل على تطبيقات أكثر، وتقول ما العمل حين لا تستطيع تشغيل تطبيق.

**الحدود كما قيست**

- جهّزت المسودة وحدها تطبيقين من 9 تطبيقات Supabase مفتوحة المصدر للمراجعة. البقية تحتاج تصحيحًا أو تفشل، والأسباب في <code dir="ltr">docs/COMPATIBILITY.md</code>.
- المسودة المأخوذة من مكتب الفواتير السليم كشفت 2 من 4 تغييرات مقصودة في المقارنة. الأخيران لا يُكشفان إلا إذا كتب شخص من يحق له حذف المستندات وماذا يحق للمساعد.
- لا يُكتب تعليق في طلب تعديل قادم من نسخة مستقلة (fork)، لأن GitHub لا يسمح له بالكتابة. النتيجة تبقى في صفحة التشغيل.
- rlsautotest وsupashield أسرع ولا يحتاجان ملفًا. ما يتفوق فيه كل منهما في <code dir="ltr">docs/COMPARISON.md</code>.

**الملفات**

- <code dir="ltr">supabase-access-review-VERSION.zip</code>: الكود المصدري الكامل مع مكتب الفواتير والاختبارات والوثائق والأمثلة.
- ملفا <code dir="ltr">.whl</code> و<code dir="ltr">.tar.gz</code>: نفس الحزمتين على PyPI. تحتاج Python 3.10 أو أحدث، وDocker وNode.js لتشغيل Supabase على جهازك.
- <code dir="ltr">sample-report-before.html</code> و<code dir="ltr">sample-report-after.html</code>: تشغيل حقيقي بعد تغيير أربع قواعد في مكتب الفواتير عن قصد، ثم بعد الإصلاح. كل ملف بالعربية والإنجليزية.
- <code dir="ltr">SHA256SUMS.txt</code>: بصمة كل ملف.

والتفاصيل في [الشرح بالعربية](https://github.com/AhmedSec8/supabase-access-review/blob/main/README.ar.md).
