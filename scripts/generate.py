#!/usr/bin/env python3
"""Arbitrary-count end-to-end prospect batch generation with resumable, bounded public API sourcing."""
import argparse,csv,concurrent.futures as cf,json,math,os,sqlite3,subprocess,sys,tempfile,time
from pathlib import Path
import engine as e
# Largest states first, useful for broad requests. All 50 + DC remain included.
DEFAULT_STATES=list(dict.fromkeys("CA TX FL NY PA IL OH GA NC NJ VA WA AZ MA TN IN MO MD WI CO MN SC AL LA KY OR OK CT UT IA NV AR MS KS NM NE ID WV HI NH ME RI MT DE SD ND AK VT WY DC".split()+e.STATES))
DEFAULT_SPEC=["aba","pt","speech","ot","home-health","behavioral-health","imaging","infusion"]
def scope(a,states,specs):
    return bool(set(states)&e.state_codes(a["states"]) and set(specs)&set(a["specialties"].split(";")))
def eligible(c,stage,states,specs):
    result=[]
    for a in c.execute("SELECT a.* FROM accounts a LEFT JOIN exports x ON a.id=x.account_id WHERE a.active=1 AND x.account_id IS NULL").fetchall():
        if not scope(a,states,specs) or not e.registry_eligible(c,a["id"]):continue
        if stage=="candidate":
            if c.execute("SELECT 1 FROM evidence WHERE account_id=? AND kind='discovery' LIMIT 1",(a["id"],)).fetchone():result.append(a)
            continue
        fit=any(e.fresh(r[0],90) for r in c.execute("SELECT checked FROM evidence WHERE account_id=? AND kind IN ('fit_reviewed','payer_network')",(a["id"],)))
        if not fit:continue
        if stage=="contact":
            contact=e.choose_contact(c.execute("SELECT * FROM contacts WHERE account_id=?",(a["id"],)).fetchall())
            if not contact or not contact.get("email") or contact.get("email_status") not in ("valid","provider_valid"):continue
        result.append(a)
    return result
def windows(states,specs):
    return list(dict.fromkeys((st,sp,desc) for sp in specs for _,desc in e.SPECIALTIES[sp] for st in states))
def collect_wave(c,states,specs,max_queries,workers,fetch=e.fetch_json):
    """Select distinct state/specialty windows per wave; write results serially in one SQLite transaction.
    Persist each successful cursor. Stop on an API error, preserving already completed work."""
    work=[];caps=[]
    for state,spec,desc in windows(states,specs):
        key=json.dumps((state,spec,desc))
        cur=c.execute("SELECT skip,done FROM source_cursors WHERE key=?",(key,)).fetchone()
        skip=cur["skip"] if cur else 0
        if cur and cur["done"]:continue
        if skip>1000:
            c.execute("INSERT OR REPLACE INTO source_cursors VALUES(?,?,?,?)",(key,skip,1,e.now()));caps.append(state+":"+desc);continue
        u=e.REGISTRY+"?"+e.up.urlencode(dict(version="2.1",enumeration_type="NPI-2",taxonomy_description=desc,state=state,limit=200,skip=skip))
        work.append((key,skip,state,spec,desc,u))
        if len(work)>=max_queries:break
    c.commit()
    if not work:return {"queries":0,"raw":0,"errors":[],"caps":caps}
    raw=0;errors=[]
    with cf.ThreadPoolExecutor(max_workers=min(workers,len(work))) as pool:
        # Fetch bounded page batch in parallel; database writes only on main thread.
        results=[pool.submit(fetch,w[5]) for w in work]
        for w,f in zip(work,results):
            key,skip,state,spec,desc,url=w
            try:
                d=f.result()
                if d.get("Errors") or not isinstance(d.get("results"),list):raise ValueError("CMS query rejected or changed schema")
                for r in d["results"]:
                    raw+=1
                    a=e.npi_row(r,spec)
                    if a:e.account(c,a)
                nxt=skip+len(d["results"]);done=int(len(d["results"])<200 or nxt>1000)
                if nxt>1000 and len(d["results"])==200:caps.append(state+":"+desc)
                c.execute("INSERT OR REPLACE INTO source_cursors VALUES(?,?,?,?)",(key,nxt,done,e.now()))
                c.commit()
            except Exception as exc:
                c.rollback();errors.append(f"{state}/{desc}: {str(exc)[:180]}")
    return {"queries":len(work),"raw":raw,"errors":errors,"caps":caps}
def candidate_ids(c,states,specs):
    return {a["id"] for a in eligible(c,"candidate",states,specs)}
def lookup_npi(c,aid):
    row=c.execute("SELECT substr(key,5) FROM aliases WHERE account_id=? AND key LIKE 'npi:%' ORDER BY key LIMIT 1",(aid,)).fetchone()
    return row[0] if row else ""
def pending(c,kind,states,specs,limit,only_fit=False,domain_required=False,domain_missing=False,exclude_fit=False):
    out=[]
    eligible_fit={a["id"] for a in eligible(c,"fit",states,specs)} if only_fit or exclude_fit else None
    ready={a["id"] for a in eligible(c,"contact",states,specs)} if only_fit else set()
    for a in eligible(c,"candidate",states,specs):
        if (only_fit and a["id"] not in eligible_fit) or (exclude_fit and a["id"] in eligible_fit) or a["id"] in ready:continue
        if domain_required and not a["domain"]:continue
        if domain_missing and a["domain"]:continue
        if c.execute("SELECT 1 FROM checks WHERE account_id=? AND kind=? AND checked>=?",(a["id"],kind,(e.dt.datetime.now(e.dt.timezone.utc)-e.dt.timedelta(days=30)).isoformat())).fetchone():continue
        out.append(a)
        if len(out)>=limit:break
    return out
def run_source(c,kind,states,specs,limit,base=None,payer=None):
    label="npd" if kind=="npd" else "payer:"+base
    checked=matched=0;errors=[];stop=""
    for a in pending(c,label,states,specs,limit,domain_missing=kind=="npd",exclude_fit=kind=="payer"):
        if kind=="npd" and a["domain"]:continue
        npi=lookup_npi(c,a["id"])
        if not npi:continue
        try:
            ok=e.get_npd(c,npi) if kind=="npd" else e.payer_check(c,npi,base,payer)["matched"]
            c.execute("INSERT OR REPLACE INTO checks VALUES(?,?,?,?)",(a["id"],label,e.now(),"matched" if ok else "no_match"));c.commit()
            checked+=1;matched+=int(ok)
        except Exception as exc:
            errors.append(str(exc)[:150])
            if "Rate limited" in str(exc) or len(errors)>=3:stop="source unavailable/rate-limited";break
    return {"checked":checked,"matched":matched,"errors":errors,"stopped":stop}
def write_queue(c,rows,path):
    fields=["account_id","company","domain","website","states","specialties","npi","preferred_titles"]
    with open(path,"w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        for a in rows:
            w.writerow(dict(account_id=a["id"],company=a["name"],domain=a["domain"],website=a["website"],states=a["states"],specialties=a["specialties"],npi=lookup_npi(c,a["id"]),preferred_titles="Director of Revenue Cycle Management; VP Operations; Practice Manager; COO; Owner"))
def import_provider_batch(c,rows,plugin,root,allow_paid=False,credit_budget=0):
    """Trusted executable adapter supplied by operator. Contract: --queue path --output-dir path.
    Emits canonical accounts.csv/evidence.csv/contacts.csv and a JSON summary. No shell or credentials in args."""
    queue=root/"queue.csv";write_queue(c,rows,queue)
    env=dict(os.environ,SOLUM_MAX_CREDITS=str(credit_budget),SOLUM_ALLOW_PAID="1" if allow_paid else "0")
    proc=subprocess.run([str(plugin),"--queue",str(queue),"--output-dir",str(root)],capture_output=True,text=True,timeout=300,check=False,env=env)
    if proc.returncode:return {"error":"Configured provider returned nonzero exit; inspect adapter logs privately"}
    try:meta=json.loads(proc.stdout)
    except json.JSONDecodeError:return {"error":"Provider adapter must return a JSON summary"}
    if not isinstance(meta,dict):return {"error":"Provider adapter returned invalid summary"}
    cost=meta.get("credits_spent")
    if not isinstance(cost,int) or cost<0 or cost>credit_budget or (not allow_paid and cost!=0):return {"error":"External provider credit report exceeds approval or is missing; stop"}
    out={"provider_report":meta}
    for fn,handler in [("accounts.csv",e.import_accounts),("evidence.csv",e.import_evidence),("contacts.csv",e.import_contacts)]:
        p=root/fn
        if p.exists():out[fn]=handler(c,p)
    return out
def run_provider(c,provider,states,specs,count,max_calls,plugin=None,allow_paid=False,credit_budget=0):
    if max_calls<=0:return {"processed":0,"stopped":"provider account budget exhausted"}
    if allow_paid and provider in ("external","apollo","prospeo") and credit_budget<=0:return {"processed":0,"stopped":"provider credit budget exhausted"}
    label="provider:"+provider
    # Only verified-fit prospects for built-in provider; external connector can resolve missing domains and qualify.
    rows=pending(c,label,states,specs,min(count,max_calls),only_fit=provider in ("treg-free","apollo","prospeo"),domain_required=provider in ("treg-free","apollo","prospeo"))
    if not rows:return {"processed":0,"stopped":"no matching unattempted accounts"}
    with tempfile.TemporaryDirectory(prefix="solum-provider-") as tmp:
        root=Path(tmp)
        if provider=="treg-free":
            import treg_free as t
            queue=root/"queue.csv";out=root/"contacts.csv";write_queue(c,rows,queue)
            report=t.run(queue,out,min(max_calls,len(rows)))
            if out.exists():report["import"]=e.import_contacts(c,out)
            processed=min(report.get("calls",0),len(rows))
        elif provider in ("apollo","prospeo"):
            if not allow_paid or credit_budget<=0:return {"processed":0,"credit_used":0,"stopped":"Positive authorized provider credit budget required"}
            import api_enrichment as native
            report=native.native_enrich(c,provider,rows,credit_budget)
            ids=set(report.get("processed_ids",[]))
            for a in rows:
                if a["id"] in ids:c.execute("INSERT OR REPLACE INTO checks VALUES(?,?,?,?)",(a["id"],label,e.now(),"attempted"))
            c.commit()
            return {"processed":len(ids),"credit_used":report.get("credit_reserved_or_spent",0),"report":report,"stopped":report.get("stopped","")}
        elif provider=="external":
            if not plugin:return {"processed":0,"stopped":"missing approved external provider adapter"}
            report=import_provider_batch(c,rows,plugin,root,allow_paid,credit_budget)
            if report.get("error"):return {"processed":0,"stopped":report["error"]}
            processed=len(rows)
        else:return {"processed":0,"stopped":"unknown provider"}
        for a in rows[:processed]:
            c.execute("INSERT OR REPLACE INTO checks VALUES(?,?,?,?)",(a["id"],label,e.now(),"attempted"))
        c.commit()
        return {"processed":processed,"credit_used":report.get("provider_report",{}).get("credits_spent",0),"report":report,"stopped":report.get("stopped","")}
def output_clean(audit,output):
    """Contact-ready outbound CSV only; keep audit as a separate file."""
    with open(audit,encoding="utf-8-sig",newline="") as f:rows=list(csv.DictReader(f))
    fields=["Company","State(s)","Website","First name","Last name","Title","Work email","Office phone","Direct business phone","LinkedIn","Reason to approach"]
    any_direct=any(r.get("direct_business_phone","") not in ("","'") for r in rows)
    if not any_direct:fields.remove("Direct business phone")
    with open(output,"x",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        for r in rows:
            parts=r["contact_name"].split(" ",1);first=parts[0];last=parts[1] if len(parts)>1 else ""
            d={"Company":r["company"],"State(s)":r["states"],"Website":r["website"],"First name":first,"Last name":last,"Title":r["contact_title"],"Work email":r["work_email"],"Office phone":r["public_business_phone"],"LinkedIn":r["linkedin"],"Reason to approach":r["fit_evidence"]}
            if any_direct:d["Direct business phone"]=r["direct_business_phone"]
            w.writerow({k:"" if v=="'" else v for k,v in d.items()})
def generate(c,count,stage,states,specs,output,workers=4,max_queries=None,preview=False,provider="none",provider_limit=0,plugin=None,allow_paid=False,payer_base=None,payer_name=None,payer_limit=0,npd_limit=0,fetch=e.fetch_json,credit_budget=0):
    if count<1:raise ValueError("Count must be positive")
    if workers not in range(1,7):raise ValueError("Workers must be 1 to 6")
    if max_queries is None:max_queries=max(20,math.ceil(count/100)*4)
    if max_queries<0:raise ValueError("Query limit cannot be negative")
    out=Path(output)
    if out.exists():raise FileExistsError("Choose a new output filename")
    if provider=="external" and not plugin:raise ValueError("Specify trusted --provider-adapter")
    if provider=="external" and allow_paid and credit_budget<=0:raise ValueError("External paid adapter requires positive credit budget")
    if provider in ("apollo","prospeo") and (not allow_paid or credit_budget<=0):raise ValueError("Paid native providers need --allow-paid and --credit-budget")
    if payer_limit and not (payer_base and payer_name):raise ValueError("Specify payer FHIR base and name")
    start=time.monotonic();source=0;raw=0;caps=[];errors=[];provider_used=0;provider_credits=0;payer_used=0;npd_used=0;reports=[]
    while True:
        available=len(eligible(c,stage,states,specs))
        if available>=count:break
        # Process already sourced inventory before requesting more.
        progressed=False
        if stage!="candidate":
            if npd_used<npd_limit:
                r=run_source(c,"npd",states,specs,min(50,npd_limit-npd_used));npd_used+=r["checked"];reports.append({"npd":r});progressed|=r["checked"]>0
                if r["stopped"]:npd_used=npd_limit
            if payer_used<payer_limit:
                r=run_source(c,"payer",states,specs,min(50,payer_limit-payer_used),payer_base,payer_name);payer_used+=r["checked"];reports.append({"payer":r});progressed|=r["checked"]>0
                if r["stopped"]:payer_used=payer_limit
            if (stage=="contact" or (stage=="fit" and provider=="external")) and provider!="none" and provider_used<provider_limit:
                r=run_provider(c,provider,states,specs,min(100,count-available),provider_limit-provider_used,plugin,allow_paid,credit_budget-provider_credits);reports.append({"provider":r});provider_used+=r["processed"];provider_credits+=r.get("credit_used",0);progressed|=r["processed"]>0
                if r.get("stopped") and r.get("stopped")!="no matching unattempted accounts":provider_used=provider_limit
            available=len(eligible(c,stage,states,specs))
            if available>=count:break
        if source<max_queries:
            # Don't keep collecting raw accounts when no qualification/enrichment path is configured.
            if stage!="candidate" and (payer_used>=payer_limit and npd_used>=npd_limit and (provider_used>=provider_limit or provider=="none")):break
            if stage!="candidate" and payer_limit==0 and provider!="external" and not eligible(c,"fit",states,specs):break
            missing=count-available
            budget=min(max_queries-source,max(workers,min(24,math.ceil(missing/135))))
            wave=collect_wave(c,states,specs,budget,workers,fetch);source+=wave["queries"];raw+=wave["raw"];caps.extend(wave["caps"]);errors.extend(wave["errors"])
            if wave["errors"]:break
            if wave["queries"]:progressed=True
            # Cursor exhausted or no more source queries; existing pending contacts may still be processed.
        if not progressed:break
    available=len(eligible(c,stage,states,specs))
    # Only exports appropriate to the requested stage. Clean contact file and separate audit.
    audit=out.with_name(out.stem+"_audit.csv") if stage=="contact" else out
    if stage=="contact" and audit.exists():raise FileExistsError("Choose a new audit filename")
    result=e.export_rows(c,stage,count,audit,True if stage=="contact" else preview,specs,states)
    if stage=="contact" and result["exported"]:
        try:
            output_clean(audit,out)
            if not preview:
                with open(audit,encoding="utf-8-sig",newline="") as f:ids=[int(r["account_id"]) for r in csv.DictReader(f)]
                c.execute("BEGIN IMMEDIATE")
                # Atomic export history; concurrent reservations cause rollback, not duplicate delivery.
                c.executemany("INSERT INTO exports VALUES(?,?,?)",[(i,str(out),e.now()) for i in ids]);c.commit()
            result["audit"]=str(audit);result["output"]=str(out);result["preview"]=preview
        except BaseException:
            c.rollback()
            if out.exists():out.unlink()
            if audit.exists():audit.unlink()
            raise
    result.update({"requested_count":count,"available_before_export":available,"elapsed_seconds":round(time.monotonic()-start,2),"registry_queries":source,"raw_registry_records":raw,"provider_credit_reserved_or_spent":provider_credits,"source_errors":errors,"api_windows_capped":caps,"qualification_and_provider":reports})
    if result["shortfall"]:result["unfilled_reason"]="Insufficient stage-eligible records within configured source/qualification/enrichment limits. Increase appropriate budget or supply more verified source coverage; no fabricated contacts."
    return result
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db",required=True);p.add_argument("--count",required=True,type=int);p.add_argument("--stage",choices=["candidate","fit","contact"],default="contact");p.add_argument("--output",required=True);p.add_argument("--states",nargs="+",choices=e.STATES,default=DEFAULT_STATES);p.add_argument("--specialties",nargs="+",choices=e.SPECIALTIES,default=DEFAULT_SPEC)
    p.add_argument("--workers",type=int,default=4);p.add_argument("--max-registry-queries",type=int);p.add_argument("--preview",action="store_true")
    p.add_argument("--provider",choices=["none","treg-free","apollo","prospeo","external"],default="none");p.add_argument("--provider-limit",type=int,default=0);p.add_argument("--provider-adapter");p.add_argument("--allow-paid",action="store_true");p.add_argument("--credit-budget",type=int,default=0)
    p.add_argument("--payer-base");p.add_argument("--payer-name");p.add_argument("--payer-limit",type=int,default=0);p.add_argument("--npd-limit",type=int,default=0)
    p.add_argument("--bulk-zip",action="append",default=[]);p.add_argument("--reviewed-csv",action="append",default=[]);p.add_argument("--accounts-csv",action="append",default=[]);p.add_argument("--evidence-csv",action="append",default=[]);p.add_argument("--contacts-csv",action="append",default=[])
    args=p.parse_args();c=e.open_db(args.db)
    try:
        for path in args.bulk_zip:e.import_bulk(c,path,args.states,args.specialties)
        for path in args.reviewed_csv:e.import_reviewed(c,path)
        for path in args.accounts_csv:e.import_accounts(c,path)
        for path in args.evidence_csv:e.import_evidence(c,path)
        for path in args.contacts_csv:e.import_contacts(c,path)
        result=generate(c,args.count,args.stage,args.states,args.specialties,args.output,args.workers,args.max_registry_queries,args.preview,args.provider,args.provider_limit,args.provider_adapter,args.allow_paid,args.payer_base,args.payer_name,args.payer_limit,args.npd_limit,credit_budget=args.credit_budget)
        print(json.dumps(result,indent=2));return 0 if result["shortfall"]==0 else 2
    except Exception as exc:print(json.dumps({"error":str(exc)},indent=2),file=sys.stderr);return 1
    finally:c.close()
if __name__=="__main__":sys.exit(main())
