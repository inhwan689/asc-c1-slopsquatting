import argparse, json, os, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pandas as pd

from c1_core import exists, pypi_normalize

UA = {"User-Agent": "c1-slopsquat-research"}


def get_json(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=15) as r:
        return json.load(r)


def meta(eco, name):
    if eco == "pypi":
        d = get_json(f"https://pypi.org/pypi/{pypi_normalize(name)}/json")
        ups = sorted(f["upload_time"] for fs in d["releases"].values() for f in fs)
        i = d["info"]
        return {"created": ups[0][:10] if ups else "", "version": i["version"],
                "n_versions": len(d["releases"]), "owner": i.get("author") or i.get("maintainer") or "",
                "summary": (i.get("summary") or "").strip(), "repo": (i.get("project_urls") or {}).get("Source", "") or i.get("home_page") or "",
                "install_scripts": ""}
    d = get_json("https://registry.npmjs.org/" + urllib.parse.quote(name, safe="@").replace("/", "%2f"))
    latest = d.get("dist-tags", {}).get("latest", "")
    scripts = d.get("versions", {}).get(latest, {}).get("scripts", {})
    hooks = [k for k in ("preinstall", "install", "postinstall") if k in scripts]
    repo = d.get("repository") or {}
    return {"created": d.get("time", {}).get("created", "")[:10], "version": latest,
            "n_versions": len(d.get("versions", {})),
            "owner": ",".join(m.get("name", "") for m in d.get("maintainers", [])),
            "summary": (d.get("description") or "").strip(),
            "repo": repo.get("url", "") if isinstance(repo, dict) else str(repo),
            "install_scripts": ",".join(hooks)}


def targets(d):
    df = pd.read_csv(os.path.join(d, "packages_labeled.csv"), encoding="utf-8-sig")
    sq = df[(df.target_exists.astype(str) == "False") & (df.label != "stdlib")]
    g = sq.groupby(["pkg_eco", "target"]).agg(rows=("name", "size"), label=("label", "first")).reset_index()
    return g.rename(columns={"pkg_eco": "eco"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="results/03_extract")
    ap.add_argument("--out", default="results/05_watch")
    args = ap.parse_args()
    OUT = args.out
    os.makedirs(OUT, exist_ok=True)
    t = targets(args.dir)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    with ThreadPoolExecutor(16) as ex:
        t["exists"] = list(ex.map(lambda r: exists(r[0], r[1]), zip(t.eco, t.target)))
    t["checked_at"] = now
    snap = os.path.join(OUT, f"snapshot_{now[:10].replace('-', '')}.csv")
    t.to_csv(snap, index=False, encoding="utf-8-sig")

    reg_path = os.path.join(OUT, "registered.csv")
    old = pd.read_csv(reg_path, encoding="utf-8-sig") if os.path.exists(reg_path) else pd.DataFrame()
    seen = set(zip(old.eco, old.target)) if len(old) else set()
    unseen = pd.Series([(e, n) not in seen for e, n in zip(t.eco, t.target)], index=t.index)
    new = t[(t.exists == True) & unseen]
    rows = []
    for e, n, lab, cnt in zip(new.eco, new.target, new.label, new.rows):
        try:
            m = meta(e, n)
        except Exception as x:
            m = {"error": repr(x)}
        rows.append({"eco": e, "target": n, "label": lab, "rows": cnt, "first_seen": now, **m})
    if rows:
        pd.concat([old, pd.DataFrame(rows)]).to_csv(reg_path, index=False, encoding="utf-8-sig")

    print(json.dumps({"checked_at": now, "n_targets": len(t), "registered_now": int((t.exists == True).sum()),
                      "unregistered": int((t.exists == False).sum()), "failed": int(t.exists.isna().sum()),
                      "new_since_last": [f"{r['eco']}:{r['target']}" for r in rows], "snapshot": snap},
                     ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
