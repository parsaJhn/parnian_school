from django.db import migrations

BOOK = [("داستان و رمان", "📖"), ("کودک و نوجوان", "🧸"), ("علمی", "🔬"), ("تاریخی", "🏛️"), ("شعر و ادبیات", "🪶"),
        ("دینی", "🌙"), ("کمک‌درسی", "✏️"), ("مرجع و دانشنامه", "📚"), ("زبان انگلیسی", "🌍"),
        ("روانشناسی و تربیتی", "💡"), ("هنر", "🎨")]
AID = [("وسایل آزمایشگاهی", "🧪"), ("وسایل کمک‌آموزشی", "🧩"), ("مدل و ماکت", "🫀"), ("نقشه و پوستر", "🗺️"),
       ("کیت رباتیک و الکترونیک", "🤖"), ("تجهیزات صوتی و تصویری", "📽️"), ("وسایل ورزشی", "⚽"), ("وسایل هنری", "🎨")]


def forward(apps, schema_editor):
    Category = apps.get_model("library", "Category")
    for kind, rows in (("book", BOOK), ("aid", AID)):
        for i, (name, emoji) in enumerate(rows):
            Category.objects.get_or_create(kind=kind, name=name, defaults={"emoji": emoji, "sort_order": i})


class Migration(migrations.Migration):
    dependencies = [("library", "0001_initial")]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
