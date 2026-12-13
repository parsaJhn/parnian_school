"""«پیگیری دستورات موسس» → «پیگیری کارهای ارجاعی موسس» (owner: no «دستور» wording)."""
from django.db import migrations


def forward(apps, schema_editor):
    T = apps.get_model("workflow", "FormTemplate")
    t = T.objects.filter(code="founder-order").first()
    if not t:
        return
    if "دستور" in t.title:
        t.title = "پیگیری کارهای ارجاعی موسس"
    for f in t.fields:
        if f.get("key") == "order" and f.get("label") == "دستور":
            f["label"] = "موضوع"
    t.save()


class Migration(migrations.Migration):
    dependencies = [("workflow", "0004_alter_formtemplate_category")]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
