"""Class inventories from the school's paper sheets (photos of 1405-09-11): classes 1–11, all «سالم» on the sheets.
The unit is not written on the sheets → «دبستان - شعبه مرکز»; a room can be moved to another unit in «محل‌ها».
The computer site, office and warehouse sheets were not readable enough and are entered by the school."""
from django.db import migrations

CLASSES = {
    "کلاس ۱": [("1063", "کیس خوابیده", 1), ("1064", "کیبورد سیم‌دار", 1), ("1065", "صندلی معلم", 1), ("1066", "میز معلم", 1),
               ("1067", "سطل زباله دربدار", 1), ("1068", "تلویزیون LCD", 1),
               ("1069-1080", "نیمکت صورتی، سبز، آبی", 12), ("1081", "نیمکت صورتی صندلی‌دار", 1)],
    "کلاس ۲": [("1043", "کیس خوابیده", 1), ("1044", "کیبورد سیم‌دار", 1), ("1045", "موس سیم‌دار", 1), ("1046", "اسپیکر", 1),
               ("1047", "صندلی معلم مشکی", 1), ("1048", "دیتاشو", 1), ("1049", "تابلو هوشمند", 1),
               ("1050-1060", "نیمکت", 11), ("1061", "سطل زباله دربدار", 1), ("1062", "میز معلم", 1)],
    "کلاس ۳": [("1082", "کیس خوابیده", 1), ("1083", "تلویزیون LCD", 1)],
    "کلاس ۴": [("1091", "کیس جدید", 1), ("1092", "موس سیم‌دار", 1), ("1093", "تلویزیون LCD", 1)],
    "کلاس ۵": [("1106", "کیس جدید", 1), ("1107", "تلویزیون LCD", 1), ("1108", "موس سیم‌دار", 1)],
    "کلاس ۶": [("1121", "کیس خوابیده", 1), ("1122", "کیبورد سیم‌دار", 1), ("1123", "موس سیم‌دار", 1), ("1124", "تلویزیون LCD", 1)],
    "کلاس ۷": [("1136", "کیبورد سیم‌دار", 1), ("1137", "کیس خوابیده", 1), ("1138", "موس سیم‌دار", 1), ("1139", "تلویزیون LCD", 1)],
    "کلاس ۸": [("1151", "دیتاشو", 1), ("1152", "مانیتور", 1), ("1153", "موس سیم‌دار", 1), ("1154", "کیس خوابیده", 1)],
    "کلاس ۹": [("1166", "مانیتور", 1), ("1167", "کیبورد سیم‌دار", 1), ("1168", "کیس خوابیده", 1), ("1169-1171", "اسپیکر", 3),
               ("1172", "پروژکتور", 1)],
    "کلاس ۱۰": [("1181", "تلویزیون LCD", 1), ("1182", "کیس خوابیده", 1), ("1183", "کیبورد سیم‌دار", 1), ("1184", "موس سیم‌دار", 1)],
    "کلاس ۱۱": [("1196", "پروژکتور", 1), ("1197", "دیتاشو", 1), ("1198", "کیبورد سیم‌دار", 1), ("1199", "موس سیم‌دار", 1),
                ("1200", "کیس خوابیده", 1), ("1201-1203", "اسپیکر", 3)],
}
OTHER_ROOMS = [("سایت رایانه", "site"), ("دفتر", "office"), ("انبار", "store")]


def forward(apps, schema_editor):
    Branch = apps.get_model("core", "Branch")
    Room = apps.get_model("assets", "Room")
    Asset = apps.get_model("assets", "Asset")
    OrgRole = apps.get_model("core", "OrgRole")
    RolePermission = apps.get_model("core", "RolePermission")
    for code in ("general_manager", "branch_manager", "deputy", "purchasing"):
        for r in OrgRole.objects.filter(code=code):
            RolePermission.objects.get_or_create(role=r, code="assets.manage")
    b = Branch.objects.filter(name="دبستان - شعبه مرکز").first() or Branch.objects.order_by("id").first()
    if not b:
        return
    for i, (room, items) in enumerate(CLASSES.items(), start=1):
        rm, _ = Room.objects.get_or_create(branch=b, name=room, defaults={"kind": "class", "sort_order": i})
        for tag, name, qty in items:
            if not Asset.objects.filter(room__branch=b, tag=tag).exists():
                Asset.objects.create(room=rm, tag=tag, name=name, qty=qty, condition="good")
    for j, (room, kind) in enumerate(OTHER_ROOMS, start=20):
        Room.objects.get_or_create(branch=b, name=room, defaults={"kind": kind, "sort_order": j})


class Migration(migrations.Migration):
    dependencies = [("assets", "0001_initial"), ("core", "0009_deputy_roles")]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
