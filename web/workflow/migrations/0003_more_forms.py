from django.db import migrations


def forward(apps, schema_editor):
    from workflow.seed2 import TEMPLATES2
    FormTemplate = apps.get_model("workflow", "FormTemplate")
    for i, t in enumerate(TEMPLATES2):
        d = {k: v for k, v in t.items() if k != "code"}
        d.setdefault("sort_order", 100 + i)
        FormTemplate.objects.get_or_create(code=t["code"], defaults=d)


class Migration(migrations.Migration):
    dependencies = [("workflow", "0002_seed")]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
