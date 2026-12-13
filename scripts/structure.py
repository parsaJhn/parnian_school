"""Reference structure of the organisation (owner's definition, 2026-11-26).

Education:   level -> grade (school) | age group x term 1..20 (language institute)
Org chart:   founder -> general manager -> {branch managers, finance (accountant, auditor), IT team}
             branch manager -> {extracurricular coach, teacher, counsellor, deputy, service staff,
                                health coach, purchasing officer}
             teacher title by level: kindergarten=مربی, elementary=آموزگار, secondary=دبیر, language=مدرس
Reporting:   default = everyone reports to / takes orders from every role above them (branch-scoped roles
             only inside their own branch); overrides per role or per person in `reporting_rules`.
"""
import re

import pandas as pd

# ------------------------------------------------------------------ education structure
LEVELS = [  # level_id, name, kind, teacher title, sort
    (1, "کودکستان", "school", "مربی", 1),
    (2, "دبستان", "school", "آموزگار", 2),
    (3, "متوسطه اول", "school", "دبیر", 3),
    (4, "متوسطه دوم", "school", "دبیر", 4),
    (5, "آموزشگاه زبان", "language", "مدرس", 5),
]
GRADE_WORDS = {1: "اول", 2: "دوم", 3: "سوم", 4: "چهارم", 5: "پنجم", 6: "ششم", 7: "هفتم", 8: "هشتم",
               9: "نهم", 10: "دهم", 11: "یازدهم", 12: "دوازدهم"}
AGE_GROUPS = [(1, "کودک"), (2, "نوجوان"), (3, "جوان"), (4, "بزرگسال")]
LANGUAGE_TERMS = 20


def grade_rows():
    """grade_id, level_id, age_group_id, number, name, sort_order.
    School grades keep grade_id = grade number (1..12); preschool 101/102; language 1000+100*group+term."""
    rows = [(101, 1, None, 1, "پیش‌دبستانی ۱", 1), (102, 1, None, 2, "پیش‌دبستانی ۲", 2)]
    for g in range(1, 13):
        lvl = 2 if g <= 6 else (3 if g <= 9 else 4)
        rows.append((g, lvl, None, g, f"پایه {GRADE_WORDS[g]}", 10 + g))
    for gid, gname in AGE_GROUPS:
        for t in range(1, LANGUAGE_TERMS + 1):
            rows.append((1000 + 100 * gid + t, 5, gid, t, f"{gname} - ترم {t}", 100 + 100 * gid + t))
    return rows


BRANCHES = [  # branch_id, name, type, gender, active, [level ids]
    (1, "دبستان - شعبه مرکز", "مدرسه", "دخترانه", 1, [2]),
    (2, "متوسطه اول - هفده شهریور", "مدرسه", "دخترانه", 1, [3]),
    (3, "آموزشگاه زبان - مرکزی", "آموزشگاه", "دخترانه و پسرانه", 1, [5]),
]

# ------------------------------------------------------------------ org chart
ROLES = [  # role_id, name, parent_role_id, scope, unit, is_teacher, owner_defined, sort
    (1, "موسس", None, "organization", "مدیریت", 0, 1, 1),
    (2, "مدیر کل", 1, "organization", "مدیریت", 0, 1, 2),
    (3, "مدیر شعبه", 2, "branch", "شعبه", 0, 1, 3),
    (4, "حسابدار", 2, "organization", "امور مالی", 0, 1, 4),
    (5, "حسابرس", 2, "organization", "امور مالی", 0, 1, 5),
    (6, "عضو تیم فناوری", 2, "organization", "تیم فناوری", 0, 1, 6),
    (7, "معاون", 3, "branch", "شعبه", 0, 1, 7),
    (8, "مشاور", 3, "branch", "شعبه", 0, 1, 8),
    (9, "معلم", 3, "branch", "شعبه", 1, 1, 9),            # shown as آموزگار/دبیر/مدرس/مربی by level
    (10, "مربی فوق برنامه", 3, "branch", "شعبه", 0, 1, 10),
    (11, "مربی بهداشت", 3, "branch", "شعبه", 0, 1, 11),
    (12, "کارپرداز", 3, "branch", "شعبه", 0, 1, 12),
    (13, "نیروی خدمات", 3, "branch", "شعبه", 0, 1, 13),
    # added so every current employee fits; owner to confirm or rename (owner_defined = 0)
    (14, "امور دفتری", 3, "branch", "شعبه", 0, 0, 14),
    (15, "کارآموز", 3, "branch", "شعبه", 0, 0, 15),
]
ROLE_ID = {r[1]: r[0] for r in ROLES}
PARENT = {r[0]: r[2] for r in ROLES}
SCOPE = {r[0]: r[3] for r in ROLES}
BRANCH_LEVEL = {b[0]: b[5][0] for b in BRANCHES}
TEACHER_TITLE = {l[0]: l[3] for l in LEVELS}

# position text in the staff file -> (role, subject/title, needs owner review?)
POSITION_MAP = [
    (r"^مدیر$", "مدیر شعبه", None, False),
    (r"معاون پرورشی", "معاون", "پرورشی", False),
    (r"معاون زبان", "معاون", None, False),
    (r"^معاون", "معاون", None, False),
    (r"مشاور", "مشاور", None, False),
    (r"^آموزگار\s*(.*)$", "معلم", None, False),
    (r"^دبیر\s*(.*)$", "معلم", "{1}", False),
    (r"مدرس زبان|مربی زبان", "معلم", None, False),
    (r"مربی بهداشت", "مربی بهداشت", None, False),
    (r"مربی (خلاقیت|کامپیوتر)", "مربی فوق برنامه", "{1}", False),
    (r"خدمتگزار", "نیروی خدمات", None, False),
    (r"مادر\s*یار", "نیروی خدمات", "مادریار", True),
    (r"کارپرداز", "کارپرداز", None, False),
    (r"حسابدار", "حسابدار", None, False),
    (r"ادمین|تولید محتوا", "عضو تیم فناوری", "ادمین / تولید محتوا", False),
    (r"امور دفتری", "امور دفتری", None, True),
    (r"کار\s*آموز", "کارآموز", None, True),
]


def map_position(pos: str | None, branch_ids: list[int]):
    """Return (role_id, teacher_type, subject, teaching_grade, review_note)."""
    p = pos.strip() if isinstance(pos, str) else ""
    if not p:                                    # only in the language branch list
        return ROLE_ID["معلم"], "مدرس", None, None, "سمت در فایل نیامده؛ مدرس زبان فرض شد"
    for pat, role, sub, review in POSITION_MAP:
        m = re.search(pat, p)
        if not m:
            continue
        rid = ROLE_ID[role]
        subject = sub.format(*([m.group(0)] + list(m.groups()))) if sub else None
        subject = (subject or "").strip() or None
        teacher_type, grade, note = None, None, None
        if role == "معلم":
            lvl = BRANCH_LEVEL.get(branch_ids[0]) if branch_ids else None
            teacher_type = TEACHER_TITLE.get(lvl)
            if p.startswith("آموزگار"):
                rest = m.group(1).strip() if m.groups() else ""
                grade = {v: k for k, v in GRADE_WORDS.items()}.get(rest)
            if p.startswith("دبیر") and teacher_type == "آموزگار":
                note = f"عنوان «{p}» در دبستان؛ به‌عنوان آموزگار درس {subject or '-'} ثبت شد"
        if review and not note:
            note = f"«{p}» در چارت سازمانی تعریف نشده بود؛ موقتاً «{role}{' - ' + subject if subject else ''}» ثبت شد"
        return rid, teacher_type, subject, grade, note
    return None, None, None, None, f"سمت «{p}» به هیچ نقشی نگاشت نشد"


def ancestors(role_id: int) -> list[int]:
    out, r = [], PARENT.get(role_id)
    while r:
        out.append(r)
        r = PARENT.get(r)
    return out


SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE levels (level_id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, kind TEXT NOT NULL,
                     teacher_title TEXT NOT NULL, sort_order INTEGER);
CREATE TABLE age_groups (age_group_id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE grades (grade_id INTEGER PRIMARY KEY, level_id INTEGER NOT NULL REFERENCES levels,
                     age_group_id INTEGER REFERENCES age_groups, number INTEGER NOT NULL, name TEXT NOT NULL,
                     sort_order INTEGER, UNIQUE (level_id, age_group_id, number));
CREATE TABLE branches (branch_id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, type TEXT, gender TEXT,
                       active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE branch_levels (branch_id INTEGER REFERENCES branches, level_id INTEGER REFERENCES levels,
                            PRIMARY KEY (branch_id, level_id));
CREATE TABLE classes (class_id INTEGER PRIMARY KEY, branch_id INTEGER NOT NULL REFERENCES branches,
                      grade_id INTEGER NOT NULL REFERENCES grades, name TEXT NOT NULL, academic_year TEXT NOT NULL,
                      teacher_staff_id INTEGER, UNIQUE (branch_id, grade_id, name, academic_year));
CREATE TABLE org_roles (role_id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
                        parent_role_id INTEGER REFERENCES org_roles, scope TEXT NOT NULL CHECK (scope IN
                        ('organization','branch')), unit TEXT, is_teacher INTEGER NOT NULL DEFAULT 0,
                        owner_defined INTEGER NOT NULL DEFAULT 1, sort_order INTEGER);
CREATE TABLE staff_roles (staff_id INTEGER NOT NULL, role_id INTEGER NOT NULL REFERENCES org_roles,
                          branch_id INTEGER REFERENCES branches, teacher_type TEXT, subject TEXT,
                          teaching_grade_id INTEGER REFERENCES grades, is_primary INTEGER NOT NULL DEFAULT 1);
-- owner overrides of the default chain; subject/target = a role or a single person
CREATE TABLE reporting_rules (rule_id INTEGER PRIMARY KEY, subject_type TEXT CHECK (subject_type IN ('role','staff')),
                              subject_id INTEGER, target_type TEXT CHECK (target_type IN ('role','staff')),
                              target_id INTEGER, relation TEXT CHECK (relation IN ('reports_to','takes_orders_from','both')),
                              effect TEXT CHECK (effect IN ('add','remove')), branch_id INTEGER, note TEXT);
-- resolved lines (default chain + rules); manager_staff_id NULL = role not yet filled
CREATE TABLE reporting_lines (staff_id INTEGER NOT NULL, manager_role_id INTEGER NOT NULL,
                              manager_staff_id INTEGER, branch_id INTEGER, relation TEXT NOT NULL,
                              source TEXT NOT NULL);
"""


def create_reference(con):
    con.executescript(SCHEMA)
    con.executemany("INSERT INTO levels VALUES (?,?,?,?,?)", LEVELS)
    con.executemany("INSERT INTO age_groups VALUES (?,?)", AGE_GROUPS)
    con.executemany("INSERT INTO grades VALUES (?,?,?,?,?,?)", grade_rows())
    con.executemany("INSERT INTO branches VALUES (?,?,?,?,?)", [b[:5] for b in BRANCHES])
    con.executemany("INSERT INTO branch_levels VALUES (?,?)", [(b[0], l) for b in BRANCHES for l in b[5]])
    con.executemany("INSERT INTO org_roles VALUES (?,?,?,?,?,?,?,?)", ROLES)


def resolve_reporting(staff_roles: pd.DataFrame, rules: pd.DataFrame | None = None) -> pd.DataFrame:
    """Default: every ancestor role; branch-scoped ancestors only within the same branch."""
    holders = {}
    for r in staff_roles.itertuples():
        holders.setdefault((r.role_id, r.branch_id if SCOPE[r.role_id] == "branch" else None), []).append(r.staff_id)
    lines = []
    for r in staff_roles.itertuples():
        for anc in ancestors(r.role_id):
            b = r.branch_id if SCOPE[anc] == "branch" else None
            mgrs = holders.get((anc, b)) or [None]
            for m in mgrs:
                if m == r.staff_id:
                    continue
                lines.append(dict(staff_id=r.staff_id, manager_role_id=anc, manager_staff_id=m, branch_id=b,
                                  relation="both", source="default"))
    out = pd.DataFrame(lines).drop_duplicates()
    # rules (none yet): 'remove' drops matching lines, 'add' appends — applied by the app the same way
    return out
