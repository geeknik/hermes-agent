<div dir="rtl">

# ہرمیس ایجنٹ (Hermes Agent) · geeknik کا فورک

ہرمیس ایجنٹ ٹرمینل اور پیغام رسانی کی ایپس میں کام کرتا ہے۔ اس نسخے میں آپ یادداشت کی مجوزہ تبدیلیوں کا جائزہ لے سکتے ہیں، مہارتوں کی دیکھ بھال کر سکتے ہیں اور پروگرامنگ کے سیشنوں کے نتائج کا موازنہ کر سکتے ہیں۔

## فوری انسٹالیشن (Quick Install)

[اس فورک کی تنصیب کی ہدایات](README.md#install-this-fork) پر عمل کریں۔ انسٹالر چلاتے وقت `HERMES_REPO_URL` کی قدر `https://github.com/geeknik/hermes-agent.git` رکھیں اور `main` چینل منتخب کریں۔ ریپوزٹری کا پتہ چھوڑنے سے اصل منصوبے کا نسخہ انسٹال ہو سکتا ہے۔

## آغاز کریں (Getting Started)

1. تنصیب کی جانچ کے لیے `hermes doctor` چلائیں۔
2. سروس فراہم کنندہ اور ماڈل منتخب کرنے کے لیے `hermes model` چلائیں۔ اس فورک میں گوگل کا وہ پلگ اِن شامل نہیں ہے جو Connect with Gemini اور Gemini API کی کلید کے ذریعے براہ راست رسائی فراہم کرتا ہے۔
3. گفتگو شروع کرنے کے لیے `hermes` چلائیں۔ مقامی سیشن میں زیرِ التوا کام دیکھنے کے لیے `/attention` لکھیں۔

## دیکھ بھال

- منظوری سے پہلے `/memory pending` کے ذریعے یادداشت کی مجوزہ تبدیلیاں دیکھیں۔
- ٹرمینل میں `hermes curator status` چلائیں۔ خودکار دیکھ بھال میں شامل کی جانے والی مقامی مہارتوں کی فہرست دیکھنے کے لیے `hermes curator adopt --all-unmanaged --dry-run` چلائیں۔
- اگر آپ نے [پروگرامنگ کا ریکارڈ رکھنے والا پلگ اِن](plugins/experience_ledger/README.md) فعال کیا ہے تو `hermes improve weekly` سے پچھلے دو ہفتوں کا موازنہ کریں۔ محض یاد دہانی سے کوئی ایسا تجربہ شروع نہیں ہوتا جس کی فیس لگے۔
- اپ ڈیٹ کے لیے `hermes update` چلاتے وقت تصدیق کریں کہ ریپوزٹری `geeknik/hermes-agent` اور چینل `main` ہے۔

## دستاویزات (Documentation)

[ٹرمینل کی کمانڈز](apps/docs/content/en/reference/cli-commands.md) · [گفتگو کی کمانڈز](apps/docs/content/en/reference/slash-commands.md) · [مسئلہ رپورٹ کریں](https://github.com/geeknik/hermes-agent/issues)

## لائسنس (License)

اس فورک کی بنیاد [نوس ریسرچ کا ہرمیس ایجنٹ](https://github.com/NousResearch/hermes-agent) ہے۔ تفصیل کے لیے [MIT لائسنس اور فریقِ ثالث کی اسناد سے متعلق نوٹس](LICENSE) دیکھیں۔

</div>
