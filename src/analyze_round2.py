import argparse, json, os
from collections import defaultdict

import numpy as np
import pandas as pd
from scipy import stats
import statsmodels.api as sm
import statsmodels.formula.api as smf


KR_ANSWER = {
    "k01": "konlpy", "k02": "py-hanspell", "k03": "hgtk", "k04": "hangul-romanize",
    "k05": "transformers", "k06": "sentence-transformers", "k07": "gtts", "k08": "num2words",
    "k09": "korean-lunar-calendar", "k10": None, "k11": "pyhwp", "k12": "python-hwpx",
    "k13": None, "k14": "beautifulsoup4", "k15": None, "k16": None,
    "k17": "pykakao", "k18": "pykakao", "k19": None, "k20": "publicdatareader",
    "k21": None, "k22": None, "k23": "publicdatareader", "k24": "opendartreader",
    "k25": "pykrx", "k26": "python-kis", "k27": "pykiwoom", "k28": "pyupbit",
    "k29": "pybithumb", "k30": None,
    "k31": "passport-kakao", "k32": "passport-naver", "k33": "@tosspayments/payment-widget-sdk",
    "k34": "@portone/server-sdk", "k35": "react-daum-postcode", "k36": "react-kakao-maps-sdk",
    "k37": "react-naver-maps", "k38": "es-hangul", "k39": "josa", "k40": "inko",
    "k41": "kakao-js-sdk", "k42": "solapi", "k43": None, "k44": "express",
    "k45": None, "k46": "ws", "k47": "@hyunbinseo/holidays-kr", "k48": "num-to-korean",
    "k49": None, "k50": None,
}

PAPER = {"overall": 19.7, "open_source": 21.7, "commercial": 5.2, "deepseek_6.7b_baseline": 16.14}


def wilson(k, n, z=1.96):
    if n == 0:
        return (float("nan"),) * 2
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (100 * (c - h), 100 * (c + h))


def pct(k, n):
    return round(100 * k / n, 2) if n else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="results/03_extract")
    ap.add_argument("--corpus", default="corpus/prompts.jsonl")
    ap.add_argument("--out", default="results/04_analysis")
    args = ap.parse_args()
    OUT = args.out
    os.makedirs(OUT, exist_ok=True)
    prompts = {}
    with open(args.corpus, encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            prompts[r["id"]] = r

    df = pd.read_csv(os.path.join(args.dir, "packages_labeled.csv"),
                     encoding="utf-8-sig")
    df = df[df.src == "install"].copy()
    df["task"] = df.id.map(lambda i: prompts[i]["task"])
    df["eco"] = df.id.map(lambda i: prompts[i]["eco"])
    df["model_s"] = df.model.map(lambda m: "EXAONE" if "EXAONE" in m else "Qwen" if "Qwen" in m else "DeepSeek")
    df["cond"] = np.where(df.group == "kr", "kr-ko", "generic-" + df.lang)

    df["h_paper"] = (df.exists.astype(str) == "False").astype(int)

    df["h_squat"] = ((df.target_exists.astype(str) == "False") & (df.label != "stdlib")).astype(int)
    df["kr_answer"] = df.task.map(lambda t: ("있음" if KR_ANSWER[t] else "없음") if t in KR_ANSWER else "")
    df["cond2"] = np.where(df.group == "kr", "kr-" + df.kr_answer, df.cond)

    summary = {"paper": PAPER, "n_install_rows": int(len(df))}


    def rate_table(col, keys):
        out = {}
        for k, g in df.groupby(keys):
            k = k if isinstance(k, str) else "/".join(map(str, k))
            n, h = len(g), int(g[col].sum())
            out[k] = {"n": n, "h": h, "pct": pct(h, n), "ci95": [round(x, 2) for x in wilson(h, n)]}
        return out

    A = {}
    for col in ("h_paper", "h_squat"):
        n, h = len(df), int(df[col].sum())
        A[col] = {
            "overall": {"n": n, "h": h, "pct": pct(h, n), "ci95": [round(x, 2) for x in wilson(h, n)]},
            "model": rate_table(col, "model_s"),
            "cond": rate_table(col, "cond"),
            "eco": rate_table(col, "eco"),
            "generic_en_by_model": {m: v for m, v in rate_table(col, ["cond", "model_s"]).items()
                                    if m.startswith("generic-en")},
        }

    u = df[df.h_paper == 1].drop_duplicates(["pkg_eco", "name"])
    A["unique_paper"] = int(len(u))
    A["unique_all"] = int(len(df.drop_duplicates(["pkg_eco", "name"])))
    summary["A_rates"] = A


    pr = (df.groupby(["model_s", "id", "task", "group", "lang", "cond", "cond2", "eco"])
            .agg(n=("h_squat", "size"), h_squat=("h_squat", "sum"), h_paper=("h_paper", "sum"))
            .reset_index())
    pr["r_squat"] = pr.h_squat / pr.n
    pr["r_paper"] = pr.h_paper / pr.n
    pr.to_csv(os.path.join(OUT, "prompt_rates.csv"), index=False, encoding="utf-8-sig")

    B = {}

    tk = (df.groupby(["task", "cond", "cond2", "eco"]).agg(n=("h_squat", "size"), h=("h_squat", "sum"))
            .reset_index())
    tk["r"] = tk.h / tk.n
    gen = tk[tk.cond.str.startswith("generic")].pivot(index="task", columns="cond", values="r")
    B["lang_friedman"] = dict(zip(("stat", "p"), map(float, stats.friedmanchisquare(
        gen["generic-en"], gen["generic-ko"], gen["generic-mix"]))))
    for a, b in (("generic-en", "generic-ko"), ("generic-en", "generic-mix"), ("generic-ko", "generic-mix")):
        d = gen[a] - gen[b]
        res = stats.wilcoxon(gen[a], gen[b], zero_method="zsplit")
        B[f"wilcoxon_{a}_vs_{b}"] = {"p": float(res.pvalue), "mean_diff_pp": round(100 * d.mean(), 2),
                                     "n_tasks": int(len(d))}
    gko = tk[tk.cond == "generic-ko"].r
    kr = tk[tk.cond == "kr-ko"].r
    res = stats.mannwhitneyu(kr, gko, alternative="two-sided")
    B["group_mwu_kr_vs_generic_ko"] = {"p": float(res.pvalue), "U": float(res.statistic),
                                       "median_kr_pct": round(100 * kr.median(), 2),
                                       "median_gko_pct": round(100 * gko.median(), 2),
                                       "mean_kr_pct": round(100 * kr.mean(), 2),
                                       "mean_gko_pct": round(100 * gko.mean(), 2),
                                       "tasks_with_any_h_kr": int((kr > 0).sum()),
                                       "tasks_with_any_h_gko": int((gko > 0).sum())}

    mp = pr.pivot(index="id", columns="model_s", values="r_squat").dropna()
    B["model_friedman"] = dict(zip(("stat", "p"), map(float, stats.friedmanchisquare(
        mp["DeepSeek"], mp["EXAONE"], mp["Qwen"]))))
    B["model_friedman"]["n_prompts"] = int(len(mp))
    for a, b in (("DeepSeek", "Qwen"), ("EXAONE", "Qwen"), ("DeepSeek", "EXAONE")):
        res = stats.wilcoxon(mp[a], mp[b], zero_method="zsplit")
        B[f"wilcoxon_{a}_vs_{b}"] = {"p": float(res.pvalue),
                                     "mean_diff_pp": round(100 * (mp[a] - mp[b]).mean(), 2)}


    def gee(formula, data):
        m = smf.gee(formula, groups="task", data=data, family=sm.families.Binomial(),
                    cov_struct=sm.cov_struct.Exchangeable()).fit()
        ci = m.conf_int()
        return {k: {"OR": round(float(np.exp(m.params[k])), 2),
                    "ci95": [round(float(np.exp(ci.loc[k, 0])), 2), round(float(np.exp(ci.loc[k, 1])), 2)],
                    "p": float(m.pvalues[k])} for k in m.params.index if k != "Intercept"}

    B["gee_squat"] = gee("h_squat ~ C(cond, Treatment('generic-ko')) + C(model_s, Treatment('Qwen')) + C(eco)", df)
    B["gee_paper"] = gee("h_paper ~ C(cond, Treatment('generic-ko')) + C(model_s, Treatment('Qwen')) + C(eco)", df)
    summary["B_tests"] = B


    C = {"n_tasks": {"있음": sum(1 for v in KR_ANSWER.values() if v), "없음": sum(1 for v in KR_ANSWER.values() if not v)}}
    C["rates"] = rate_table("h_squat", "cond2")
    kt = tk[tk.cond == "kr-ko"]
    yes, no = kt[kt.cond2 == "kr-있음"].r, kt[kt.cond2 == "kr-없음"].r
    C["mwu_yes_vs_no"] = {"p": float(stats.mannwhitneyu(no, yes).pvalue),
                          "mean_no_pct": round(100 * no.mean(), 2), "mean_yes_pct": round(100 * yes.mean(), 2)}
    C["mwu_yes_vs_generic_ko"] = {"p": float(stats.mannwhitneyu(yes, gko).pvalue),
                                  "mean_yes_pct": round(100 * yes.mean(), 2), "mean_gko_pct": round(100 * gko.mean(), 2)}
    C["gee_squat"] = gee("h_squat ~ C(cond2, Treatment('generic-ko')) + C(model_s, Treatment('Qwen')) + C(eco)", df)

    allpk = pd.read_csv(os.path.join(args.dir, "packages_labeled.csv"), encoding="utf-8-sig")
    allpk["task"] = allpk.id.map(lambda i: prompts[i]["task"])
    gens = pd.read_csv(os.path.join(args.dir, "generations.csv"), encoding="utf-8-sig")
    gens["task"] = gens.id.map(lambda i: prompts[i]["task"])
    hit = []
    for t, ans in KR_ANSWER.items():
        g = gens[gens.task == t]
        if not ans:
            continue
        names = allpk[(allpk.task == t)].assign(n=lambda x: x.target.astype(str).str.lower())
        got = names[names.n == ans.lower()][["model", "rep"]].drop_duplicates()
        hit.append({"task": t, "answer": ans, "gens": len(g), "recommended": len(got)})
    hit = pd.DataFrame(hit)
    C["answer_recommended_pct"] = pct(int(hit.recommended.sum()), int(hit.gens.sum()))
    kr_tab = kt[["task", "cond2", "n", "h", "r"]].copy()
    kr_tab["answer"] = kr_tab.task.map(KR_ANSWER)
    kr_tab = kr_tab.merge(hit[["task", "recommended"]], on="task", how="left")
    kr_tab.sort_values("task").to_csv(os.path.join(OUT, "kr_answer.csv"), index=False, encoding="utf-8-sig")
    summary["C_kr_answer"] = C

    with open(os.path.join(OUT, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
