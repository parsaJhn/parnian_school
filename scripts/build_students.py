"""Build the master student table (base = elementary classified 231 + middle school 125)."""
import re
import sys
import warnings

import pandas as pd

from common import (clean_text, digits, extract_postal, isnull, key, norm_education, norm_jalali,
                    norm_job, norm_mobile, norm_nc, norm_phone, ratio)

warnings.filterwarnings("ignore")
RAW = "D:/parnian_school/data/raw"
GRADE_NAMES = {1: "اول", 2: "دوم", 3: "سوم", 4: "چهارم", 5: "پنجم", 6: "ششم", 7: "هفتم", 8: "هشتم", 9: "نهم"}
GRADE_NUM = {v: k for k, v in GRADE_NAMES.items()}
ACADEMIC_YEAR = "1405-1406"


# ----------------------------------------------------------------------------- Hana
def load_hana() -> pd.DataFrame:
    rows = []
    with open(f"{RAW}/hana/students_1405_1406.txt", encoding="utf-8") as f:
        for i, line in enumerate(f):
            p = line.rstrip("\n").split("|") + [""] * 8
            rows.append(dict(hana_row=i, hana_nc_raw=p[0], first=clean_text(p[1]), last=clean_text(p[2]),
                             father=clean_text(p[3]), grade=int(p[4]), hana_sn=p[5] or p[0],
                             mobile=p[6], father_mobile=p[7]))
    h = pd.DataFrame(rows)
    # national code: if the code field is broken but the student number is a valid code, use that
    ncs, st = [], []
    for raw, sn in zip(h.hana_nc_raw, h.hana_sn):
        nc, s = norm_nc(raw)
        if s != "ok":
            nc2, s2 = norm_nc(sn)
            if s2 == "ok":
                nc, s = nc2, "ok(from student no)"
        ncs.append(nc)
        st.append(s)
    h["hana_nc"], h["hana_nc_status"] = ncs, st
    h["k_full"] = (h["first"].fillna("") + h["last"].fillna("")).map(mkey)
    h["k_first"] = h["first"].map(mkey)
    h["k_father"] = h["father"].map(mkey)
    h["fm"] = h["father_mobile"].map(lambda v: norm_mobile(v)[0])
    return h


# ----------------------------------------------------------------------------- elementary
def load_elementary() -> pd.DataFrame:
    book = pd.read_excel(f"{RAW}/excel/elementary_classified.xlsx", sheet_name=None, dtype=str)
    out = []
    for sheet, df in book.items():
        df = df.dropna(how="all")
        df.columns = [str(c).strip() for c in df.columns]
        g_word, cls = sheet.split(" ", 1)
        for idx, r in df.iterrows():
            full = clean_text(r.get("نام و نام خانوادگی"))
            extra = clean_text(r.get("Unnamed: 1"))
            if extra and full and not key(full).endswith(key(extra)):
                full = f"{full} {extra}"
            elif extra and not full:
                full = extra
            out.append(dict(src="elementary_classified", src_sheet=sheet, src_row=int(idx) + 2,
                            full_name=strip_class_words(full), grade=GRADE_NUM[g_word], class_name=clean_text(cls),
                            grade_raw=clean_text(r.get("پایه")),
                            father_name=r.get("نام پدر"), father_nc=r.get("کد ملی پدر"),
                            father_mobile=r.get("شماره پدر"), father_education=r.get("تحصیلات پدر"),
                            father_job=r.get("شغل پدر"), mother_name=r.get("نام مادر"),
                            mother_nc=r.get("کد ملی مادر"), mother_mobile=r.get("شماره مادر"),
                            mother_education=r.get("تحصیلات مادر"), mother_job=r.get("شغل مادر"),
                            home_phone=r.get("تلفن"), address=r.get("آدرس"),
                            student_nc=None, birth_date=None))
    return pd.DataFrame(out)


def load_form() -> pd.DataFrame:
    fm = pd.read_excel(f"{RAW}/excel/elementary_form_responses.xls", dtype=str)
    fm.columns = [c.strip() for c in fm.columns]
    name_col = [c for c in fm.columns if "نام و نام خانوادگی دانش" in c][0]
    fm = fm[fm[name_col].notna()].copy()
    fm["__resp"] = pd.to_numeric(fm["شماره پاسخ"], errors="coerce")
    fm = fm.sort_values("__resp", ascending=False)          # latest answer first
    ren = {name_col: "full_name", "نام پدر": "father_name", "کدملی پدر": "father_nc",
           "شماره همراه پدر": "father_mobile", "تحصیلات پدر": "father_education", "شغل پدر": "father_job",
           "نام و نام خانوادگی مادر دانش آموز": "mother_name", "کدملی مادر": "mother_nc",
           "شماره همراه مادر": "mother_mobile", "تحصیلات مادر": "mother_education", "شغل مادر": "mother_job",
           "شماره تلفن  منزل": "home_phone", "آدرس و کدپستی دقیق": "address"}
    fm = fm.rename(columns=ren)[list(ren.values()) + ["__resp"]]
    fm["k_full"] = fm["full_name"].map(key)
    return fm


# ----------------------------------------------------------------------------- middle school
def load_middle() -> pd.DataFrame:
    ms = pd.read_excel(f"{RAW}/excel/middle_school.xlsx", dtype=str).dropna(how="all")
    ms.columns = [c.strip() for c in ms.columns]
    out = []
    for idx, r in ms.iterrows():
        out.append(dict(src="middle_school", src_sheet="Sheet1", src_row=int(idx) + 2,
                        full_name=clean_text(r["نام ونام خانوادگی"]), grade=GRADE_NUM[clean_text(r["پایه"])],
                        class_name=None, grade_raw=clean_text(r["پایه"]),
                        father_name=r["نام پدر"], father_nc=None, father_mobile=r["شماره پدر"],
                        father_education=None, father_job=None, mother_name=r["نام مادر"], mother_nc=None,
                        mother_mobile=r["شماره مادر"], mother_education=None, mother_job=None,
                        home_phone=r.get("تلفن"), address=r.get("ادرس"),
                        student_nc=r["کدملی"], birth_date=r["تاریخ تولد"]))
    return pd.DataFrame(out)


# ----------------------------------------------------------------------------- matching
TITLE_RE = re.compile(r"(سادات|سیده|سید)")
CLASS_WORDS = set(GRADE_NUM) | {"کلاس", "پایه", "ابتدایی", "پانیا", "پریسا", "پوپک", "پرتو", "پگاه", "پونه",
                                "پادینا", "پژواک", "پویش", "پیشرو", "پیشگام"}


def strip_class_words(name: str | None) -> str | None:
    """'آیسان حجاری اول پانیا' -> 'آیسان حجاری' (grade/class words typed into the name cell)."""
    if not name:
        return name
    toks = name.split()
    while len(toks) > 2 and toks[-1] in CLASS_WORDS:
        toks.pop()
    return " ".join(toks)


def mkey(v) -> str:
    """Matching key without honorifics (سادات/سید)."""
    return TITLE_RE.sub("", key(v))


def name_score(k_excel: str, h: pd.Series) -> float:
    full = h.k_full
    s1 = ratio(k_excel, full)
    s2 = ratio(k_excel, full[: len(k_excel)]) * 0.97       # Excel often drops the suffix (…ورنوسفادرانی)
    s3 = ratio(k_excel, h.k_first + full[len(h.k_first):len(h.k_first) + max(0, len(k_excel) - len(h.k_first))])
    first_ok = k_excel.startswith(h.k_first) or ratio(k_excel[: len(h.k_first)], h.k_first) >= 0.75
    return max(s1, s2, s3 * 0.97) * (1.0 if first_ok else 0.8)


def father_score(fe: str, fh: str) -> float:
    if not fe or not fh:
        return 0.5
    short, long_ = sorted((fe, fh), key=len)
    if short in long_ and len(short) >= 0.7 * len(long_):
        return 1.0
    if long_.startswith(short) and len(short) >= 3:       # 'غلامرضا' vs 'غلامرضاقاسمی' (father + surname)
        return 0.95
    return ratio(fe, fh)


def match(base: pd.DataFrame, hana: pd.DataFrame) -> pd.DataFrame:
    cands = []
    for i, b in base.iterrows():
        kb = mkey(b.full_name)
        kf = mkey(clean_text(b.father_name))
        fmob = norm_mobile(b.father_mobile)[0]
        for j, h in hana.iterrows():
            if b.student_nc_norm and h.hana_nc == b.student_nc_norm:
                cands.append((2.0, i, j, "national_code"))
                continue
            if abs(int(h.grade) - int(b.grade)) > 1:      # siblings share father/surname: grade must fit
                continue
            ns = name_score(kb, h)
            if ns < 0.70:
                continue
            fs = father_score(kf, h.k_father)
            g = 1.0 if h.grade == b.grade else 0.0
            mob = 1.0 if (fmob and h.fm and fmob == h.fm) else 0.0
            score = 0.6 * ns + 0.25 * fs + 0.15 * g + 0.3 * mob
            ok = ((ns >= 0.85 and fs >= 0.6 and score >= 0.80)
                  or (ns >= 0.80 and fs >= 0.9 and g)
                  or (ns >= 0.95 and fs == 0.5 and g)
                  or (mob and ns >= 0.75))
            if ok:
                cands.append((score, i, j, "name+father" + ("+mobile" if mob else "") + ("" if g else " (grade differs)")))
    cands.sort(reverse=True)
    used_b, used_h, res = set(), set(), {}
    for score, i, j, how in cands:
        if i in used_b or j in used_h:
            continue
        used_b.add(i)
        used_h.add(j)
        res[i] = (j, round(min(score, 2.0), 3), how)
    return res


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    hana = load_hana()
    el = load_elementary()
    ms = load_middle()
    base = pd.concat([el, ms], ignore_index=True)
    base["student_nc_norm"] = base["student_nc"].map(lambda v: norm_nc(v)[0] if not isnull(v) else None)
    m = match(base, hana)
    base["hana_row"] = [m[i][0] if i in m else None for i in base.index]
    base["match_score"] = [m[i][1] if i in m else None for i in base.index]
    base["match_method"] = [m[i][2] if i in m else None for i in base.index]
    print("matched", len(m), "of", len(base))
    print(base.groupby("src")["hana_row"].apply(lambda s: s.notna().sum()).to_dict())
    print(base["match_method"].value_counts(dropna=False).to_dict())
    pd.to_pickle((base, hana), "D:/parnian_school/data/master/_match_stage.pkl")


if __name__ == "__main__":
    main()
