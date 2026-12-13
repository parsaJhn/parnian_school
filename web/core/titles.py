"""How people are called in profiles, messages and lists (the org chart keeps its own role names).

  elementary teacher → آموزگار        middle school teacher → دبیر <درس>      language institute → مدرس
  extracurricular (and elementary PE) → مربی ورزش / مربی کامپیوتر / مربی هنر و خلاقیت …
"""
COACH = {"ورزش": "مربی ورزش", "تربیت بدنی": "مربی ورزش", "تربیت‌بدنی": "مربی ورزش", "کامپیوتر": "مربی کامپیوتر",
         "رایانه": "مربی کامپیوتر", "خلاقیت": "مربی هنر و خلاقیت", "هنر": "مربی هنر و خلاقیت",
         "هنر و خلاقیت": "مربی هنر و خلاقیت", "موسیقی": "مربی موسیقی", "رباتیک": "مربی رباتیک"}


def role_title(sr):
    code = sr.role.code
    subject = (sr.subject or "").strip()
    branch = sr.branch.name if sr.branch_id else ""
    if code == "coach_extra":
        return COACH.get(subject, f"مربی {subject}".strip() if subject else "مربی")
    if code == "health_coach":
        return "مربی بهداشت"
    if sr.role.is_teacher:
        if branch.startswith("آموزشگاه"):
            return "مدرس"
        if branch.startswith("متوسطه"):
            return f"دبیر {subject}".strip()
        if subject in COACH:
            return COACH[subject]
        return "آموزگار" + (f" {subject}" if subject and subject not in ("", "پایه") else "")
    return sr.role.name


def staff_title(staff):
    roles = list(staff.roles.all())
    if not roles:
        return ""
    sr = roles[0]
    t = role_title(sr)
    return f"{t} · {sr.branch.name}" if sr.branch_id and sr.role.scope == "branch" else t


def user_title(user):
    if not user.is_authenticated:
        return ""
    if user.kind == "student":
        st = getattr(user, "student", None)
        if not st:
            return "دانش‌آموز"
        if st.branch.name.startswith("آموزشگاه"):
            return f"زبان‌آموز · {st.school_class.name if st.school_class else st.grade}"
        return f"دانش‌آموز {st.grade}" + (f" · کلاس {st.school_class.name}" if st.school_class else "")
    if user.kind == "parent":
        kids = [l.student.first_name for l in user.children_links.select_related("student")]
        return "ولیِ " + "، ".join(kids) if kids else "والدین"
    sf = getattr(user, "staff", None)
    if user.is_superuser and not sf:
        return "برنامه‌نویس"
    return staff_title(sf) if sf else ""
