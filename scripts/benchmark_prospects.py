#!/usr/bin/env python3
"""Repeatable offline prospect-export load test, synthetic data only and no API calls."""
import argparse,csv,json,time,tempfile
from pathlib import Path
import prospects as c
import engine as e
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--counts",type=int,nargs="+",default=[1000,5000,10000]);p.add_argument("--output",required=True);a=p.parse_args()
    if any(n<1 for n in a.counts):p.error("Positive counts only")
    with tempfile.TemporaryDirectory(prefix="solum-prospect-scale-") as tmp:
        root=Path(tmp);db=c.db(root/"test.sqlite");d=c.today();start=time.monotonic()
        for i in range(sum(a.counts)):
            dom=f"practice{i}.test";aid=e.account(db,dict(name=f"Test Practice {i}",website="https://"+dom,states="TX",specialties="aba",source="https://"+dom))
            e.add_evidence(db,aid,"fit_reviewed","Synthetic insurance participation","https://"+dom+"/insurance",d)
            c.put_fact(db,aid,dict(field="location_count",value=3,excerpt="Synthetic three locations",url="https://"+dom+"/about",checked=d))
            for j,title in enumerate(("COO","Director of Revenue Cycle","CFO")):
                name=f"Test Buyer{i}role{j}";db.execute("INSERT INTO role_reviews VALUES(?,?,?,?,?,?)",(aid,e.norm(name),name,title,"https://"+dom+"/team",d))
                e.add_contact(db,aid,dict(name=name,title=title,email=f"buyer{i}role{j}@{dom}",email_status="valid",source="synthetic",checked=d))
        db.commit();results={"synthetic_only":True,"fixture_accounts":sum(a.counts),"fixture_seconds":round(time.monotonic()-start,3),"batches":[]}
        seen=set()
        for i,n in enumerate(a.counts):
            st=time.monotonic();out=root/f"batch{i}.csv"
            r=c.export(db,n,out);assert r["exported_accounts"]==n and r["contacts"]==3*n
            with out.open(encoding="utf-8-sig") as f:rows=list(csv.DictReader(f))
            names={r["Company"] for r in rows};assert len({r["Work email"] for r in rows})==3*n
            assert len(names)==n and not seen&names;seen|=names
            results["batches"].append({"requested":n,"exported_accounts":r["exported_accounts"],"contacts":r["contacts"],"export_seconds":round(time.monotonic()-st,3),"overlap":0})
        results["unique_planned"]=len(seen);results["unique_contacts"]=3*len(seen)
        Path(a.output).write_text(json.dumps(results,indent=2)+"\n");print(json.dumps(results,indent=2))
if __name__=="__main__":main()
