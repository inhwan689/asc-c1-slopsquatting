import argparse, glob, json, os, re
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd
from scipy import stats
import statsmodels.api as sm
import statsmodels.formula.api as smf

from watch_registry import meta

PAPER = {"all_10": 43.0, "more_than_once": 58.0}


def model_s(m):
    return "EXAONE" if "EXAONE" in m else "Qwen" if "Qwen" in m else "DeepSeek"


def pct(k, n):
    return round(100 * k / n, 1) if n else None


def repeat_stats(rows):
    u = rows.groupby(["model", "id", "target"]).rep.agg(lambda s: set(s)).reset_index(name="reps")
    u["n_reps"] = u.reps.map(len)
    a = {"n_units": len(u), "all_10": pct((u.n_reps == 10).sum(), len(u)),
         "more_than_once": pct((u.n_reps > 1).sum(), len(u)), "once": pct((u.n_reps == 1).sum(), len(u))}
    b0 = u[u.reps.map(lambda r: 0 in r)].copy()
    b0["later"] = b0.reps.map(lambda r: len(r - {0}))
    b = {"n_units": len(b0), "all_later_9": pct((b0.later == 9).sum(), len(b0)),
         "at_least_once_later": pct((b0.later >= 1).sum(), len(b0)), "never_later": pct((b0.later == 0).sum(), len(b0))}
    return u, a, b


def kr_test(d, col):
    t = pd.crosstab(d.kr, d[col]).reindex(index=[0, 1], columns=[0, 1], fill_value=0)
    f = stats.fisher_exact(t.values)
    g = smf.gee(f"{col} ~ kr", groups="task", data=d, family=sm.families.Binomial(),
                cov_struct=sm.cov_struct.Exchangeable()).fit()
    ci = np.exp(g.conf_int().loc["kr"]).tolist()
    return {"kr": f"{t.loc[1, 1]}/{t.loc[1].sum()}", "generic": f"{t.loc[0, 1]}/{t.loc[0].sum()}",
            "kr_pct": pct(t.loc[1, 1], t.loc[1].sum()), "generic_pct": pct(t.loc[0, 1], t.loc[0].sum()),
            "fisher_or": round(float(f.statistic), 2), "fisher_p": round(float(f.pvalue), 3),
            "gee_or": round(float(np.exp(g.params["kr"])), 2), "gee_ci": [round(x, 2) for x in ci],
            "gee_p": round(float(g.pvalues["kr"]), 3), "n_tasks": int(d.task.nunique())}


def classify_confusion(r):
    s = (r.summary or "").lower()
    if not r.has_files:
        return "설치 불가(업로드 파일 없음)"
    if re.search(r"deprecat|use .+ instead|dummy package", s):
        return "공식 안내 더미"
    if r.created >= "2024-01-01" and (not s or r.n_versions <= 1):
        return "최근 등록·내용 빈약(선점 의심)"
    return "무관 패키지"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="results/03_extract")
    ap.add_argument("--watch", default="results/05_watch")
    ap.add_argument("--out", default="results/06_round3")
    args = ap.parse_args()
    OUT = args.out
    os.makedirs(OUT, exist_ok=True)
    df = pd.read_csv(os.path.join(args.dir, "packages_labeled.csv"), encoding="utf-8-sig")
    df["model_s"] = df.model.map(model_s)
    inst = df[df.src == "install"].copy()
    inst["h_squat"] = (inst.target_exists.astype(str) == "False") & (inst.label != "stdlib")
    inst["h_paper"] = inst.exists.astype(str) == "False"
    summary = {"paper": PAPER}

    sq = inst[inst.h_squat]
    u, a, b = repeat_stats(sq)
    summary["repeat_squat"] = {"A_any": a, "B_rep0": b}
    summary["repeat_paper_def"] = dict(zip(["A_any", "B_rep0"], repeat_stats(inst[inst.h_paper])[1:]))
    summary["repeat_by_model"] = {m: repeat_stats(sq[sq.model_s == m])[2] for m in ["Qwen", "DeepSeek", "EXAONE"]}
    summary["repeat_by_group"] = {g: repeat_stats(sq[sq.group == g])[2] for g in ["generic", "kr"]}
    u["task"] = u.id.str.split("-").str[0]
    u["kr"] = u.task.str.startswith("k").astype(int)
    u["multi"] = (u.n_reps > 1).astype(int)
    b0 = u[u.reps.map(lambda r: 0 in r)].copy()
    b0["again"] = b0.reps.map(lambda r: len(r - {0}) >= 1).astype(int)
    summary["repeat_test_kr_vs_generic"] = {"B_rep0": kr_test(b0, "again"), "A_any": kr_test(u, "multi")}
    u["model_s"] = u.model.map(model_s)
    u.drop(columns="reps").to_csv(os.path.join(OUT, "repeat_units.csv"), index=False, encoding="utf-8-sig")

    nm = sq.groupby(["pkg_eco", "target"]).agg(
        rows=("rep", "size"), n_gen=("rep", lambda s: len(set(zip(sq.loc[s.index, "model"], sq.loc[s.index, "id"], s)))),
        n_prompts=("id", "nunique"), n_models=("model_s", "nunique"), label=("label", "first"),
        groups=("group", lambda s: ",".join(sorted(set(s))))).reset_index()
    summary["names"] = {"n_unique": len(nm), "in_2plus_prompts": int((nm.n_prompts >= 2).sum()),
                        "in_2plus_models": int((nm.n_models >= 2).sum()), "in_3_models": int((nm.n_models == 3).sum()),
                        "in_2plus_gens": int((nm.n_gen >= 2).sum())}

    snap = sorted(glob.glob(os.path.join(args.watch, "snapshot_*.csv")))[-1]
    st = pd.read_csv(snap, encoding="utf-8-sig")
    nm = nm.merge(st[["eco", "target", "exists"]].rename(columns={"eco": "pkg_eco", "exists": "now_registered"}),
                  on=["pkg_eco", "target"], how="left")
    maxrep = u.groupby("target").n_reps.max()
    nm["max_reps_one_prompt"] = nm.target.map(maxrep)
    cand = nm[nm.now_registered == False].sort_values(["n_gen", "n_models", "n_prompts"], ascending=False)
    top = cand.head(50).reset_index(drop=True)
    top.index += 1
    top.to_csv(os.path.join(OUT, "top50.csv"), index_label="rank", encoding="utf-8-sig")
    summary["top50"] = {"snapshot": os.path.basename(snap), "n_candidates": len(cand),
                        "pypi": int((top.pkg_eco == "pypi").sum()), "npm": int((top.pkg_eco == "npm").sum()),
                        "kr_involved": int(top.groups.str.contains("kr").sum()),
                        "label": top.label.value_counts().to_dict(),
                        "min_n_gen": int(top.n_gen.min()), "max_n_gen": int(top.n_gen.max()),
                        "covered_rows_pct": pct(top.rows.sum(), len(sq))}

    cf = df[(df.exists.astype(str) == "True") & (df.label != "ok")]
    cf = cf.groupby(["pkg_eco", "name", "label"]).agg(rows=("rep", "size"), srcs=("src", lambda s: ",".join(sorted(set(s))))).reset_index()
    rv = pd.read_csv(os.path.join(args.dir, "review_registered.csv"), encoding="utf-8-sig")
    cf["intended"] = cf.name.map(dict(zip(rv.name, rv.intended)))
    cf.loc[cf.label == "stdlib", "intended"] = "표준 라이브러리(설치 불필요)"
    cf.loc[cf.label == "placeholder", "intended"] = "답변 속 로컬 모듈·자리표시자"

    def m(r):
        try:
            x = meta(r[0], r[1])
            x["has_files"] = bool(x["created"])
            return x
        except Exception as e:
            return {"error": repr(e)}
    with ThreadPoolExecutor(16) as ex:
        ms = list(ex.map(m, zip(cf.pkg_eco, cf.name)))
    cf = pd.concat([cf, pd.DataFrame(ms)], axis=1)
    cf["type"] = cf.apply(classify_confusion, axis=1)
    cf = cf.sort_values(["type", "rows"], ascending=[True, False])
    cf.to_csv(os.path.join(OUT, "confusion.csv"), index=False, encoding="utf-8-sig")
    summary["confusion"] = {"n_names": len(cf), "rows": int(cf.rows.sum()),
                            "by_type": cf.groupby("type").name.apply(list).to_dict(),
                            "by_label": cf.label.value_counts().to_dict()}

    with open(os.path.join(OUT, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
