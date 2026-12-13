from django.db import migrations

PERM_ROLES = ["general_manager", "branch_manager", "deputy"]


def forward(apps, schema_editor):
    from workflow.seed import seed
    seed(apps.get_model("workflow", "FormTemplate"))
    OrgRole = apps.get_model("core", "OrgRole")
    RolePermission = apps.get_model("core", "RolePermission")
    for r in OrgRole.objects.filter(code__in=PERM_ROLES):
        RolePermission.objects.get_or_create(role=r, code="forms.manage")


class Migration(migrations.Migration):
    dependencies = [("workflow", "0001_initial"), ("core", "0009_deputy_roles")]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
