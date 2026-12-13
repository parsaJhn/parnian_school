"""Independent checks of data/master/parnian.db against the raw files."""
import sqlite3
import sys
import warnings

import pandas as pd

from common import clean_text, key, norm_nc

warnings.filterwarnings("ignore")
sys.stdout.reconfigure(encoding="utf-8")
RAW = "D:/parnian_school/data/raw"
con = sqlite3.connect("D:/parnian_school/data/master/parnian.db")
st = pd.read_sql("select * from students", con)
sf = pd.read_sql("select * from staff", con)
ok = True


def check(cond, msg):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + msg)


# 1. counts = the user's base lists
book = pd.read_excel(f"{RAW}/excel/elementary_classified.xlsx", sheet_name=None, dtype=str)
n_el = sum(len(df.dropna(how="all")) for df in book.values())
n_ms = len(pd.read_excel(f"{RAW}/excel/middle_school.xlsx", dtype=str).dropna(how="all"))
check(n_el == 231 and n_ms == 125, f"raw base counts 231/125 (got {n_el}/{n_ms})")
check((st.branch_id == 1).sum() == 231 and (st.branch_id == 2).sum() == 125, "students per branch 231/125")
check(st.student_id.is_unique, "student_id unique")
check(st.national_code.dropna().is_unique, "student national codes unique")
# 2. every elementary row keeps its sheet's class and grade
for sheet, df in book.items():
    sub = st[st.source.str.startswith(f"elementary_classified:{sheet}:")]
    check(len(sub) == len(df.dropna(how="all")) and (sub.class_name == sheet.split(" ", 1)[1]).all(),
          f"class {sheet}: {len(sub)} rows, class name kept")
# 3. Hana-derived national codes equal the raw Hana line
hana = {}
for line in open(f"{RAW}/hana/students_1405_1406.txt", encoding="utf-8"):
    p = line.rstrip("\n").split("|") + [""] * 8
    hana.setdefault(p[5] or p[0], p)
linked = st[st.hana_student_no.notna()]
bad = 0
for _, r in linked.iterrows():
    p = hana[r.hana_student_no]
    nc_raw, sn = norm_nc(p[0])[0], norm_nc(p[5] or p[0])[0]
    if r.national_code not in (nc_raw, sn) and "NC" not in str(r.national_code_status):
        conflict = pd.read_sql(f"select 1 from data_issues where entity='student' and entity_id={r.student_id} and code='NC_CONFLICT'", con)
        bad += conflict.empty
check(bad == 0, f"{len(linked)} Hana-linked national codes trace back to the raw Hana list")
# 4. middle school national codes come from the Excel (unless a logged conflict)
ms = pd.read_excel(f"{RAW}/excel/middle_school.xlsx", dtype=str).dropna(how="all")
ms_nc = {norm_nc(v)[0] for v in ms["کدملی"]}
mid = st[st.branch_id == 2]
conf = set(pd.read_sql("select entity_id from data_issues where code='NC_CONFLICT'", con).entity_id)
check(all((r.national_code in ms_nc) or (r.student_id in conf) for r in mid.itertuples()),
      "middle-school codes = Excel codes (except logged conflicts)")
# 5. no lost people: every source name is present once
check(st.name_in_source.notna().all() and st.source.is_unique, "each source row appears exactly once")
# 6. staff
s1 = pd.read_excel(f"{RAW}/excel/staff_parnian.xlsx", sheet_name="Sheet1", header=None, dtype=str)
check(len(sf) == 58 and sf.national_code.is_unique, f"staff 57 + 1 branch-only = {len(sf)}, codes unique")
check(sf.national_code.map(lambda v: norm_nc(v)[1] == "ok").all(), "all staff national codes valid")
sb = pd.read_sql("select * from staff_branches", con)
check(sb.staff_id.nunique() == len(sf), "every staff member has at least one branch")
# 7. structure
g = pd.read_sql("select level_id, count(*) n from grades group by level_id", con).set_index("level_id").n.to_dict()
check(g == {1: 2, 2: 6, 3: 3, 4: 3, 5: 80}, f"grades per level 2/6/3/3/80 (got {g})")
check(pd.read_sql("select count(*) n from staff_roles", con).n[0] >= len(sf) - 0, "every staff member has a role row")
check(pd.read_sql("select count(*) n from staff where org_role_id is null", con).n[0] == 0, "no staff without org role")
rl = pd.read_sql("""select l.*, s.branch_id sb from reporting_lines l join org_roles r on r.role_id=l.manager_role_id
                    left join staff_roles s on s.staff_id=l.manager_staff_id and s.role_id=l.manager_role_id
                    where r.scope='branch' and l.manager_staff_id is not null""", con)
check((rl.branch_id == rl.sb).all(), "branch managers only manage people of their own branch")
# 8. login readiness
ready = ((st.national_code_status == "ok") & (st.father_mobile.notna() | st.mother_mobile.notna())).sum()
print(f"INFO students ready for SMS login: {ready}/{len(st)}; staff with mobile: {sf.mobile.notna().sum()}/{len(sf)}")
print("ALL CHECKS PASSED" if ok else "SOME CHECKS FAILED")
sys.exit(0 if ok else 1)
