"""معاون آموزشی and معاون پرورشی roles + the new permissions (timetable of the school, library, lab)."""
from django.db import migrations

NEW_ROLES = [("deputy_edu", "معاون آموزشی", "#7c3aed"), ("deputy_cult", "معاون پرورشی", "#db2777")]
BASE = ["tasks.assign", "messages.send", "surveys.manage", "quizzes.manage", "online.manage", "timetable.view_branch",
        "students.view_branch", "staff.view_branch", "daily_report.write"]
PERMS = {"deputy_edu": BASE + ["lab.manage"], "deputy_cult": BASE + ["library.manage"]}
EXTRA = {"general_manager": ["timetable.view_branch", "library.manage", "lab.manage"],
         "branch_manager": ["timetable.view_branch", "library.manage", "lab.manage"],
         "deputy": ["timetable.view_branch", "library.manage", "lab.manage"]}


def forward(apps, schema_editor):
    OrgRole = apps.get_model("core", "OrgRole")
    RolePermission = apps.get_model("core", "RolePermission")
    parent = OrgRole.objects.filter(code="branch_manager").first()
    base = OrgRole.objects.filter(code="deputy").first()
    order = (base.sort_order if base else 6)
    for i, (code, name, color) in enumerate(NEW_ROLES, start=1):
        if OrgRole.objects.filter(code=code).exists() or OrgRole.objects.filter(name=name).exists():
            continue
        r = OrgRole.objects.create(code=code, name=name, parent=parent, scope="branch", unit="شعبه", is_teacher=False,
                                   color=color, sort_order=order)
        RolePermission.objects.bulk_create([RolePermission(role=r, code=c) for c in PERMS[code]])
    for code, perms in EXTRA.items():
        r = OrgRole.objects.filter(code=code).first()
        if r:
            have = set(RolePermission.objects.filter(role=r).values_list("code", flat=True))
            RolePermission.objects.bulk_create([RolePermission(role=r, code=c) for c in perms if c not in have])


class Migration(migrations.Migration):
    dependencies = [("core", "0008_maps_email_inquiry")]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
