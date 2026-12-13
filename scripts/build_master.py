"""Build the master database (students + staff) for Parnian school.

Base lists (user decision 2026-11-26): elementary classified file (231) + middle-school file (125) = 356
students; staff file (57 + per-branch sheets). Hana (1405-1406 list) supplies student national codes and
official name spelling; the elementary form responses fill blanks only.
Outputs: data/master/parnian.db, data/master/master_review.xlsx, reports/data_build_report.md
"""
import json
import re
import sqlite3
import sys
import warnings
from datetime import datetime

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from build_students import (ACADEMIC_YEAR, GRADE_NAMES, load_elementary, load_form, load_hana, load_middle,
                            match, mkey)
from common import (clean_text, digits, extract_postal, isnull, key, norm_education, norm_jalali, norm_job,
                    norm_mobile, norm_nc, norm_phone, ratio)

warnings.filterwarnings("ignore")
ROOT = "D:/parnian_school"
RAW = f"{ROOT}/data/raw"
OUT = f"{ROOT}/data/master"

from structure import (BRANCHES, BRANCH_LEVEL, LEVELS, ROLES, create_reference, map_position,  # noqa: E402
                       resolve_reporting)

ROLE_NAME = {r[0]: r[1] for r in ROLES}
LEVEL_NAME = {l[0]: l[1] for l in LEVELS}
COMPOUND_SECOND = {"زهرا", "سادات", "السادات"}

issues: list[dict] = []


def issue(entity, eid, name, code, detail, severity="warning"):
    issues.append(dict(entity=entity, entity_id=eid, name=name, code=code, severity=severity, detail=detail))


KNOWN_FIRST: set[str] = set()


def split_name(full: str | None) -> tuple[str | None, str | None]:
    if not full:
        return None, None
    t = full.split()
    if len(t) == 1:                                        # 'ویانانظریان': first + last written together
        w = t[0]
        for n in range(len(w) - 2, 1, -1):
            if w[:n] in KNOWN_FIRST and len(w) - n >= 3:
                return w[:n], w[n:]
        return w, None
    n = 2 if (len(t) >= 3 and t[1] in COMPOUND_SECOND) else 1
    return " ".join(t[:n]), " ".join(t[n:])


def strip_surname(father: str | None, surname: str | None) -> str | None:
    """'علی ملکی' -> 'علی' when the father cell repeats the family name."""
    f = clean_text(father)
    if not f or not surname:
        return f
    ks = key(surname)
    toks = f.split()
    if len(toks) >= 2 and key(toks[-1]) and (ks.startswith(key(toks[-1])) or key(toks[-1]).startswith(ks[:4])):
        return " ".join(toks[:-1])
    m = re.match(r"^(.+?)(" + re.escape(surname.split()[0]) + r")$", f.replace(" ", ""))
    if m and len(m.group(1)) >= 2 and len(toks) >= 2:
        return f[: len(f) - len(surname.split()[0])].strip()
    return f


# ============================================================================ students
def build_students():
    hana = load_hana()
    KNOWN_FIRST.update(x for x in hana["first"].dropna() if " " not in x)
    el, ms, form = load_elementary(), load_middle(), load_form()
    base = pd.concat([el, ms], ignore_index=True)
    base["student_nc_norm"] = base["student_nc"].map(lambda v: norm_nc(v)[0] if not isnull(v) else None)
    mres = match(base, hana)

    # form responses -> elementary rows (fill blanks only)
    form_used, form_link = set(), {}
    for i, b in base[base.src == "elementary_classified"].iterrows():
        kb, fnc = mkey(b.full_name), norm_nc(b.father_nc)[0]
        best = None
        for j, f in form.iterrows():
            if j in form_used:
                continue
            s = ratio(kb, mkey(f.full_name))
            if fnc and norm_nc(f.father_nc)[0] == fnc:
                s += 0.3
            if s >= 0.85 and (best is None or s > best[0]):
                best = (s, j)
        if best:
            form_used.add(best[1])
            form_link[i] = best[1]

    rows = []
    for i, b in base.iterrows():
        sid = i + 1
        h = hana.loc[mres[i][0]] if i in mres else None
        f = form.loc[form_link[i]] if i in form_link else None

        def pick(col):
            v = b.get(col)
            if isnull(v) and f is not None:
                return f.get(col), "form"
            return v, "base"

        # --- names
        if h is not None:
            first, last = h["first"], h["last"]
        else:
            first, last = split_name(b.full_name)
            if last is None:
                issue("student", sid, b.full_name, "NAME_SPLIT", "نام و نام خانوادگی جدا نشد", "warning")
        father = h.father if (h is not None and h.father) else strip_surname(b.father_name, last)
        # --- national code
        nc_x, st_x = (norm_nc(b.student_nc) if not isnull(b.student_nc) else (None, "missing"))
        nc_h, st_h = (h.hana_nc, h.hana_nc_status) if h is not None else (None, "missing")
        if nc_x and nc_h and nc_x != nc_h:
            ok_x, ok_h = st_x == "ok", st_h.startswith("ok")
            nc = nc_h if (ok_h and not ok_x) or (ok_h and ok_x) else nc_x
            issue("student", sid, b.full_name, "NC_CONFLICT",
                  f"کد ملی اکسل {nc_x} ({'معتبر' if ok_x else 'نامعتبر'}) ≠ هانا {nc_h} ({'معتبر' if ok_h else 'نامعتبر'}); انتخاب‌شده: {nc}",
                  "error")
        else:
            nc = nc_x or nc_h
        nc_status = "missing" if not nc else ("ok" if norm_nc(nc)[1] == "ok" else "invalid")
        if nc_status == "missing":
            issue("student", sid, b.full_name, "NO_STUDENT_NC",
                  "کد ملی دانش‌آموز موجود نیست (در هانا یافت نشد) — برای ورود به سامانه لازم است", "error")
        elif nc_status == "invalid":
            issue("student", sid, b.full_name, "NC_INVALID", f"کد ملی {nc} رقم کنترل نامعتبر دارد", "error")
        if h is None:
            issue("student", sid, b.full_name, "NOT_IN_HANA", "در لیست هانا ۱۴۰۵-۱۴۰۶ پیدا نشد", "warning")
        elif int(h.grade) != int(b.grade):
            issue("student", sid, b.full_name, "GRADE_DIFFERS",
                  f"پایه در لیست: {b.grade}، در هانا: {h.grade}", "warning")
        # --- parents
        rec = {}
        for p in ("father", "mother"):
            v, srcv = pick(f"{p}_nc")
            pnc, pst = norm_nc(v)
            rec[f"{p}_nc"], rec[f"{p}_nc_status"] = pnc, pst
            if pst == "invalid":
                issue("student", sid, b.full_name, f"{p.upper()}_NC_INVALID", f"کد ملی {'پدر' if p == 'father' else 'مادر'}: {v}", "warning")
            v, _ = pick(f"{p}_mobile")
            m1, m2, mst = norm_mobile(v)
            if mst != "ok" and p == "father" and h is not None and h.fm:
                m1, mst = h.fm, "ok"
            rec[f"{p}_mobile"], rec[f"{p}_mobile_alt"], rec[f"{p}_mobile_status"] = m1, m2, mst
            if mst == "invalid":
                issue("student", sid, b.full_name, f"{p.upper()}_MOBILE_INVALID", f"موبایل {'پدر' if p == 'father' else 'مادر'}: {v}", "warning")
            rec[f"{p}_education"] = norm_education(pick(f"{p}_education")[0])
            rec[f"{p}_education_raw"] = clean_text(pick(f"{p}_education")[0])
            rec[f"{p}_job"] = norm_job(pick(f"{p}_job")[0])
        if rec["father_mobile_status"] != "ok" and rec["mother_mobile_status"] != "ok":
            issue("student", sid, b.full_name, "NO_PARENT_MOBILE",
                  "هیچ موبایل معتبری از والدین نیست — ثبت‌نام/بازیابی رمز با پیامک ممکن نیست", "error")
        mother_name = clean_text(pick("mother_name")[0])
        phone, phone_st = norm_phone(pick("home_phone")[0])
        address = clean_text(pick("address")[0])
        postal = extract_postal(address)
        bd, bd_st = norm_jalali(b.birth_date) if not isnull(b.birth_date) else (None, "missing")
        if bd_st == "invalid":
            issue("student", sid, b.full_name, "BIRTH_DATE_INVALID", f"تاریخ تولد: {b.birth_date}", "warning")
        branch_id = 1 if b.grade <= 6 else 2
        rows.append(dict(
            student_id=sid, national_code=nc, national_code_status=nc_status,
            first_name=first, last_name=last, name_in_source=b.full_name, gender="دختر",
            father_name=father, birth_date=bd,
            branch_id=branch_id, level_id=BRANCH_LEVEL[branch_id], level=LEVEL_NAME[BRANCH_LEVEL[branch_id]], grade=int(b.grade),
            grade_name=f"پایه {GRADE_NAMES[int(b.grade)]}", class_name=b.class_name,
            academic_year=ACADEMIC_YEAR, status="فعال",
            father_national_code=rec["father_nc"], father_mobile=rec["father_mobile"],
            father_mobile_alt=rec["father_mobile_alt"], father_education=rec["father_education"],
            father_education_detail=rec["father_education_raw"], father_job=rec["father_job"],
            mother_name=mother_name, mother_national_code=rec["mother_nc"], mother_mobile=rec["mother_mobile"],
            mother_mobile_alt=rec["mother_mobile_alt"], mother_education=rec["mother_education"],
            mother_education_detail=rec["mother_education_raw"], mother_job=rec["mother_job"],
            home_phone=phone if phone_st in ("ok", "mobile") else None,
            home_phone_raw=None if phone_st in ("ok", "mobile", "missing") else phone,
            address=address, postal_code=postal,
            hana_student_no=(h.hana_sn if h is not None else None),
            hana_match=(mres[i][2] if i in mres else None),
            source=f"{b.src}:{b.src_sheet}:{b.src_row}", form_enriched=(i in form_link),
        ))
    st = pd.DataFrame(rows)
    # families: siblings share a valid father NC, else the father mobile
    fam = st.father_national_code.where(st.father_national_code.map(lambda v: norm_nc(v)[1] == "ok" if v else False))
    fam = fam.fillna(st.father_mobile)
    st["family_key"] = fam
    st["siblings_in_school"] = st.groupby("family_key")["student_id"].transform("count").where(fam.notna(), 1) - 1
    # duplicate national codes inside the base list
    d = st[st.national_code.notna() & st.national_code.duplicated(keep=False)]
    for _, r in d.iterrows():
        issue("student", r.student_id, r.name_in_source, "DUP_NC", f"کد ملی {r.national_code} تکراری", "error")
    if st.class_name.isna().any():
        n = st.class_name.isna().sum()
        for _, r in st[st.class_name.isna()].iterrows():
            issue("student", r.student_id, r.name_in_source, "NO_CLASS", "کلاس تعیین نشده", "info")
    used_h = {v[0] for v in mres.values()}
    extra = hana[~hana.index.isin(used_h)][["hana_nc", "first", "last", "father", "grade", "hana_sn"]].copy()
    extra["branch"] = extra.grade.map(lambda g: BRANCHES[0][1] if g <= 6 else BRANCHES[1][1])
    stats = dict(form_links=len(form_link), hana_matched=len(mres),
                 match_methods=pd.Series([v[2] for v in mres.values()]).value_counts().to_dict())
    return st, extra, stats


# ============================================================================ staff
ROLE_RULES = [  # regex on cleaned position -> (role, detail regex group or None)
    (r"^مدیر", "مدیر"), (r"معاون پرورشی", "معاون پرورشی"), (r"^معاون", "معاون"), (r"مشاور", "مشاور"),
    (r"^آموزگار", "آموزگار"), (r"^دبیر", "دبیر"), (r"مدرس زبان|مربی زبان", "مدرس زبان"),
    (r"^مربی", "مربی"), (r"مادر\s*یار", "مادریار"), (r"حسابدار", "حسابدار"), (r"کارپرداز", "کارپرداز"),
    (r"خدمتگزار|خدمات", "خدمات"), (r"امور دفتری", "امور دفتری"), (r"ادمین|تولید محتوا", "ادمین / تولید محتوا"),
    (r"کار\s*آموز", "کارآموز"),
]
GRADE_WORD = {v: k for k, v in GRADE_NAMES.items()}


def norm_role(pos: str | None) -> tuple[str, str | None]:
    p = clean_text(pos) or ""
    for pat, role in ROLE_RULES:
        if re.search(pat, p):
            rest = re.sub(pat, "", p).strip() or None
            return role, rest
    return "سایر", p or None


def iban_check(v) -> tuple[str | None, str | None, str]:
    """Return (iban, account_no, status)."""
    if isnull(v):
        return None, None, "missing"
    s = str(v).translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")).upper()
    d = re.sub(r"[^0-9]", "", s)
    if len(d) == 24:
        iban = "IR" + d
        num = int((iban[4:] + "1827" + iban[2:4]))           # I=18, R=27
        return iban, None, ("ok" if num % 97 == 1 else "invalid")
    return None, d or None, "account_only"


def build_staff():
    book = pd.read_excel(f"{RAW}/excel/staff_parnian.xlsx", sheet_name=None, header=None, dtype=str)
    s1 = book["Sheet1"].dropna(how="all").dropna(axis=1, how="all")
    hdr = s1.index[s1.iloc[:, 0].astype(str).str.contains("ردیف")][0]
    s1.columns = [str(c).strip() for c in s1.loc[hdr]]
    s1 = s1.loc[hdr + 1:]
    s1 = s1[s1["نام و نام خانوادگی"].notna()]
    branch_of = {}
    sheet_branch = {"Sheet3": (1, None), "Sheet2": (2, None), "Sheet4": (3, "دخترانه"), "Sheet5": (3, "پسرانه")}
    extra_people = []
    main_nc = {norm_nc(v)[0] for v in s1["کد ملی"]}
    for sh, (bid, section) in sheet_branch.items():
        df = book[sh].dropna(how="all").dropna(axis=1, how="all")
        for _, r in df.iloc[1:].iterrows():
            vals = [v for v in r.tolist() if not isnull(v)]
            if len(vals) < 3:
                continue
            nc = norm_nc(vals[-1])[0]
            if not nc or len(nc) != 10:
                continue
            branch_of.setdefault(nc, []).append((bid, section))
            if nc not in main_nc:
                extra_people.append(dict(name=vals[-3], father=vals[-2], nc=nc))
    rows = []
    for n, (_, r) in enumerate(s1.iterrows(), start=1):
        full = clean_text(r["نام و نام خانوادگی"])
        first, last = split_name(full)
        nc, nc_st = norm_nc(r["کد ملی"])
        role, detail = norm_role(r["سمت"])
        mob, mob2, mob_st = norm_mobile(r["تلفن همراه"])
        bd, bd_st = norm_jalali(r["تاریخ تولد"])
        iban, acc, iban_st = iban_check(r["شماره شبا/شماره حساب"])
        addr = clean_text(r["آدرس"])
        postal = digits(r["کد پستی"]) or extract_postal(addr)
        grade = None
        if role == "آموزگار" and detail:
            grade = GRADE_WORD.get(detail.replace("پایه", "").strip())
        brs = list(dict.fromkeys(branch_of.get(nc, [])))
        rows.append(dict(
            staff_id=n, national_code=nc, national_code_status=nc_st, first_name=first, last_name=last,
            full_name=full, father_name=clean_text(r["نام پدر"]),
            id_number=digits(r["شماره شناسنامه"]) or None, birth_date=bd, birth_place=clean_text(r["محل تولد"]),
            id_issue_place=clean_text(r["محل صدور"]), position_raw=clean_text(r["سمت"]), role=role,
            role_detail=detail, teaching_grade=grade,
            education=norm_education(r["مدرک تحصیلی"]), education_raw=clean_text(r["مدرک تحصیلی"]),
            field_of_study=clean_text(r["رشته تحصیلی"]), marital_status=clean_text(r["متاهل و مجرد"]),
            children=pd.to_numeric(digits(r["تعداد فرزندان"]) or None, errors="coerce"),
            experience_years=pd.to_numeric(digits(r["سابقه"]) or None, errors="coerce"),
            residence_city=clean_text(r["محل اقامت"]), postal_code=postal or None, address=addr,
            mobile=mob, mobile_status=mob_st, insurance_days=clean_text(r["تعداد روز بیمه"]),
            salary=clean_text(r["حقوق و توافقی"]), insurance_7pct=clean_text(r["7%بیمه"]),
            iban=iban, bank_account=acc, iban_status=iban_st, bank_name=clean_text(r["نام بانک"]),
            branches=json.dumps([b for b, _ in brs], ensure_ascii=False),
            language_section=next((s for b, s in brs if s), None), source=f"staff_parnian:Sheet1:row{n}"))
        nm = full
        if nc_st != "ok":
            issue("staff", n, nm, "NC_INVALID", f"کد ملی: {r['کد ملی']}", "error")
        if mob_st != "ok":
            issue("staff", n, nm, "NO_MOBILE", "موبایل ثبت نشده — ورود پرسنل با پیامک ممکن نیست", "error")
        if bd_st != "ok":
            issue("staff", n, nm, "BIRTH_DATE_INVALID", f"تاریخ تولد: {r['تاریخ تولد']}", "warning")
        if iban_st == "invalid":
            issue("staff", n, nm, "IBAN_INVALID", f"شبا نامعتبر: {r['شماره شبا/شماره حساب']}", "warning")
        elif iban_st == "account_only":
            issue("staff", n, nm, "IBAN_MISSING", "فقط شماره حساب ثبت شده (شبا نیست)", "info")
        elif iban_st == "missing":
            issue("staff", n, nm, "IBAN_MISSING", "شبا/شماره حساب ثبت نشده", "info")
        if not brs:
            issue("staff", n, nm, "NO_BRANCH", "در هیچ لیست شعبه‌ای نیامده", "warning")
        if role == "سایر":
            issue("staff", n, nm, "ROLE_UNKNOWN", f"سمت: {r['سمت']}", "warning")
    st = pd.DataFrame(rows)
    nid = len(st)
    for p in extra_people:
        nid += 1
        first, last = split_name(clean_text(p["name"]))
        brs = branch_of.get(p["nc"], [])
        st.loc[len(st)] = dict(staff_id=nid, national_code=p["nc"], national_code_status=norm_nc(p["nc"])[1],
                               first_name=first, last_name=last, full_name=clean_text(p["name"]),
                               father_name=clean_text(p["father"]), role="مدرس زبان",
                               branches=json.dumps([b for b, _ in brs]),
                               language_section=next((s for b, s in brs if s), None),
                               source="staff_parnian:Sheet4 (only in branch list)")
        issue("staff", nid, p["name"], "ONLY_IN_BRANCH_LIST",
              "فقط در لیست پرسنل زبان آمده؛ مشخصات کامل در فایل اصلی نیست (سمت فرضی: مدرس زبان)", "warning")
    # ---- org chart roles (owner's chart)
    mapped = []
    for r in st.itertuples():
        bids = json.loads(r.branches or "[]")
        rid, ttype, subject, grade, note = map_position(r.position_raw, bids)
        mapped.append((rid, ROLE_NAME.get(rid), ttype, subject, grade))
        if note:
            issue("staff", r.staff_id, r.full_name, "ROLE_REVIEW", note, "warning" if rid else "error")
    st["org_role_id"], st["org_role"], st["teacher_type"], st["subject"], st["teaching_grade_id"] = zip(*mapped)
    st["org_role_title"] = [t or n for n, t in zip(st.org_role, st.teacher_type)]
    st = st.drop(columns=["role", "role_detail", "teaching_grade"])
    for rid, rname in ((1, "موسس"), (2, "مدیر کل"), (5, "حسابرس"), (6, "عضو تیم فناوری")):
        if (st.org_role_id == rid).sum() == 0:
            issue("organization", 0, rname, "ROLE_VACANT", f"هیچ‌کس با نقش «{rname}» ثبت نشده", "warning")
    for b in BRANCHES:
        has = any((r.org_role_id == 3) and (b[0] in json.loads(r.branches or "[]")) for r in st.itertuples())
        if not has:
            issue("organization", b[0], b[1], "ROLE_VACANT", f"شعبه «{b[1]}» مدیر شعبه ندارد", "warning")
    dm = st[st.mobile.notna() & st.mobile.duplicated(keep=False)]
    for _, r in dm.iterrows():
        issue("staff", r.staff_id, r.full_name, "DUP_MOBILE",
              f"موبایل {r.mobile} برای بیش از یک نفر ثبت شده — یکی اشتباه است", "error")
    dup = st[st.national_code.duplicated(keep=False)]
    for _, r in dup.iterrows():
        issue("staff", r.staff_id, r.full_name, "DUP_NC", f"کد ملی تکراری {r.national_code}", "error")
    return st


# ============================================================================ outputs


def write_outputs(students, hana_extra, staff, stats):
    import os
    os.makedirs(OUT, exist_ok=True)
    db = f"{OUT}/parnian.db"
    if os.path.exists(db):
        os.remove(db)
    con = sqlite3.connect(db)
    create_reference(con)
    cls = students[students.class_name.notna()][["branch_id", "grade", "class_name"]].drop_duplicates()
    cls = cls.sort_values(["grade", "class_name"]).reset_index(drop=True)
    cls["class_id"] = cls.index + 1
    con.executemany("INSERT INTO classes (class_id, branch_id, grade_id, name, academic_year) VALUES (?,?,?,?,?)",
                    [(int(r.class_id), int(r.branch_id), int(r.grade), r.class_name, ACADEMIC_YEAR) for r in cls.itertuples()])
    students = students.merge(cls[["grade", "class_name", "class_id"]], on=["grade", "class_name"], how="left")
    students = students.sort_values("student_id")
    students.to_sql("students", con, index=False)
    staff.to_sql("staff", con, index=False)
    sb = [(int(r.staff_id), int(b)) for r in staff.itertuples() for b in json.loads(r.branches or "[]")]
    con.execute("CREATE TABLE staff_branches (staff_id INTEGER, branch_id INTEGER REFERENCES branches, PRIMARY KEY (staff_id, branch_id))")
    con.executemany("INSERT OR IGNORE INTO staff_branches VALUES (?,?)", sb)
    # one role row per (person, branch); organisation-wide roles have no branch
    srows = []
    for r in staff.itertuples():
        if pd.isna(r.org_role_id):
            continue
        rid = int(r.org_role_id)
        bids = json.loads(r.branches or "[]") if ROLES[rid - 1][3] == "branch" else [None]
        for k, b in enumerate(bids):
            srows.append(dict(staff_id=int(r.staff_id), role_id=rid, branch_id=b, teacher_type=r.teacher_type,
                              subject=r.subject,
                              teaching_grade_id=None if pd.isna(r.teaching_grade_id) else int(r.teaching_grade_id),
                              is_primary=int(k == 0)))
    sr = pd.DataFrame(srows)
    sr.to_sql("staff_roles", con, index=False, if_exists="append")
    rl = resolve_reporting(sr)
    rl.to_sql("reporting_lines", con, index=False, if_exists="append")
    iss = pd.DataFrame(issues)
    iss.to_sql("data_issues", con, index=False)
    hana_extra.to_sql("hana_not_in_base_list", con, index=False)
    for t, c in (("students", "national_code"), ("students", "class_id"), ("students", "family_key"),
                 ("staff", "national_code")):
        con.execute(f"CREATE INDEX ix_{t}_{c} ON {t}({c})")
    con.execute("CREATE TABLE build_info (key TEXT PRIMARY KEY, value TEXT)")
    con.executemany("INSERT INTO build_info VALUES (?,?)", [
        ("built_at", datetime.now().isoformat(timespec="seconds")), ("academic_year", ACADEMIC_YEAR),
        ("stats", json.dumps(stats, ensure_ascii=False, default=str))])
    con.commit()
    con.close()

    # ---------------- review workbook (RTL, Persian headers)
    FA_ST = {"student_id": "شناسه", "national_code": "کد ملی", "national_code_status": "وضعیت کد ملی",
             "first_name": "نام", "last_name": "نام خانوادگی", "name_in_source": "نام در فایل اکسل",
             "gender": "جنسیت", "father_name": "نام پدر", "birth_date": "تاریخ تولد", "level": "مقطع",
             "grade_name": "پایه", "class_name": "کلاس", "branch_name": "شعبه", "father_national_code": "کد ملی پدر",
             "father_mobile": "موبایل پدر", "father_mobile_alt": "موبایل دوم پدر", "father_education": "تحصیلات پدر",
             "father_job": "شغل پدر", "mother_name": "نام مادر", "mother_national_code": "کد ملی مادر",
             "mother_mobile": "موبایل مادر", "mother_mobile_alt": "موبایل دوم مادر",
             "mother_education": "تحصیلات مادر", "mother_job": "شغل مادر", "home_phone": "تلفن منزل",
             "address": "آدرس", "postal_code": "کد پستی", "siblings_in_school": "تعداد خواهر/برادر در مدرسه",
             "hana_match": "روش تطبیق با هانا", "issues": "موارد نیازمند بررسی"}
    bname = {b[0]: b[1] for b in BRANCHES}
    iss = pd.DataFrame(issues)
    s_iss = iss[iss.entity == "student"].groupby("entity_id")["detail"].apply(" | ".join)
    sv = students.copy()
    sv["branch_name"] = sv.branch_id.map(bname)
    sv["issues"] = sv.student_id.map(s_iss)
    sv = sv[list(FA_ST)].rename(columns=FA_ST)
    FA_SF = {"staff_id": "شناسه", "national_code": "کد ملی", "first_name": "نام", "last_name": "نام خانوادگی",
             "father_name": "نام پدر", "birth_date": "تاریخ تولد", "org_role_title": "نقش سازمانی", "subject": "درس / عنوان",
             "position_raw": "سمت در فایل", "branch_names": "شعبه‌ها", "language_section": "بخش زبان",
             "education": "مدرک", "field_of_study": "رشته", "experience_years": "سابقه (سال)",
             "mobile": "موبایل", "postal_code": "کد پستی", "address": "آدرس", "iban": "شبا",
             "bank_account": "شماره حساب", "bank_name": "بانک", "issues": "موارد نیازمند بررسی"}
    f_iss = iss[iss.entity == "staff"].groupby("entity_id")["detail"].apply(" | ".join)
    fv = staff.copy()
    fv["branch_names"] = fv.branches.map(lambda s: "، ".join(bname[b] for b in json.loads(s or "[]")))
    fv["issues"] = fv.staff_id.map(f_iss)
    fv = fv[list(FA_SF)].rename(columns=FA_SF)
    cl = students.groupby(["branch_id", "grade_name", "class_name"], dropna=False).size().reset_index(name="تعداد")
    cl["branch_id"] = cl.branch_id.map(bname)
    cl = cl.rename(columns={"branch_id": "شعبه", "grade_name": "پایه", "class_name": "کلاس"})
    iv = iss.copy()
    iv["entity"] = iv.entity.map({"student": "دانش‌آموز", "staff": "پرسنل"})
    iv["severity"] = iv.severity.map({"error": "مهم", "warning": "بررسی", "info": "اطلاع"})
    iv = iv.rename(columns={"entity": "نوع", "entity_id": "شناسه", "name": "نام", "code": "کد",
                            "severity": "اهمیت", "detail": "شرح"})
    iv = iv[iv["کد"] != "NO_CLASS"]
    hx = hana_extra.rename(columns={"hana_nc": "کد ملی", "first": "نام", "last": "نام خانوادگی", "father": "نام پدر",
                                    "grade": "پایه", "hana_sn": "شماره دانش‌آموزی هانا", "branch": "شعبه"})
    path = f"{OUT}/master_review.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        for name, df in (("دانش‌آموزان", sv), ("پرسنل", fv), ("کلاس‌ها", cl), ("موارد نیازمند بررسی", iv),
                         ("در هانا، نه در لیست", hx)):
            df.to_excel(xw, sheet_name=name, index=False)
            ws = xw.sheets[name]
            ws.sheet_view.rightToLeft = True
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = ws.dimensions
            for c in ws[1]:
                c.font = Font(bold=True, color="FFFFFF")
                c.fill = PatternFill("solid", fgColor="1F4E79")
                c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            for i, col in enumerate(df.columns, start=1):
                w = max([len(str(col))] + [len(str(v)) for v in df[col].head(300) if not isnull(v)])
                ws.column_dimensions[get_column_letter(i)].width = min(max(10, w * 1.1), 60)
            for row in ws.iter_rows(min_row=2):
                for c in row:
                    c.number_format = "@"
    return students


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    students, extra, stats = build_students()
    staff = build_staff()
    students = write_outputs(students, extra, staff, stats)
    iss = pd.DataFrame(issues)
    print("students", len(students), students.groupby(["branch_id"]).size().to_dict())
    print("staff", len(staff))
    print("hana extra", len(extra), extra.grade.value_counts().sort_index().to_dict())
    print("stats", stats)
    print(iss.groupby(["entity", "code"]).size().to_string())
    print(students.national_code_status.value_counts().to_dict())


if __name__ == "__main__":
    main()
