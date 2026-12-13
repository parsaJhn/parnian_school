"""«رویدادها» for the branch manager: only the events of their own branch's teachers, deputies, counsellor, students."""
from django.db import migrations


def forward(apps, schema_editor):
    OrgRole = apps.get_model("core", "OrgRole")
    RolePermission = apps.get_model("core", "RolePermission")
    r = OrgRole.objects.filter(code="branch_manager").first()
    if r and not RolePermission.objects.filter(role=r, code="audit.view_branch").exists():
        RolePermission.objects.create(role=r, code="audit.view_branch")


class Migration(migrations.Migration):
    dependencies = [("core", "0011_person_no")]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
