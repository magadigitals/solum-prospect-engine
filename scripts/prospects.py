#!/usr/bin/env python3
"""Evidence-gated prospect discovery, buying-group selection, enrichment and export. No CRM or outreach management."""
import argparse, csv, datetime as dt, hashlib, json, os, re, sqlite3, sys, tempfile
from collections import defaultdict, Counter
from pathlib import Path
import engine as e

FIELDS={"provider_count","location_count","payer_mix","ehr","specialty","parent_domain","growth","insurance_hiring","business_phone","buyer_focus","incumbent","insurance_workflow"}
ROLES={
 "owner":r"\b(owner|founder|ceo|chief executive|managing partner|managing member|(?<!vice )(?<!vice-)president)\b",
 "finance":r"\b(cfo|chief financial|vp of finance|vp finance|vice president of finance|finance director|director of finance)\b",
 "ops":r"\b(coo|chief operat\w+ officer|chief administrative officer|(?:vp|vice president|director|head) (?:of )?(?:(?:clinical|regional|practice|center|central|administrative) )?operat\w+|regional director|area director)\b",
 "rcm":r"revenue cycle|\brcm\b|billing|insurance verification|insurance operations|benefits verification|prior authori[zs]ation|payer relations",
 "manager":r"practice manager|office manager|clinic director|executive director|administrator|clinical director",
 "intake":r"intake|patient access|admissions|referral management|patient onboarding",
}
PRIMARY={"owner","finance","ops","rcm","manager","intake"}
TITLE_HINTS={
    "owner":"Owner / CEO / Managing Partner",
    "finance":"CFO / VP Finance / Director of Finance",
    "ops":"COO / VP Operations / Director of Operations",
    "rcm":"VP Revenue Cycle / Director of RCM / Billing Director",
    "manager":"Practice Manager / Clinic Administrator",
    "intake":"VP Patient Access / Director of Intake / Admissions Director",
}
BLOCKED={"customer","open_opportunity","do_not_contact","active_campaign","paused"}
def today():return dt.datetime.now(dt.timezone.utc).date().isoformat()
def day(v):
    if not isinstance(v,str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}",v):raise ValueError("Use YYYY-MM-DD")
    return dt.date.fromisoformat(v)
def db(path):
    c=e.open_db(path)
    schema_version=c.execute("PRAGMA user_version").fetchone()[0]
    if schema_version>6:
        c.close();raise ValueError("Database schema newer than this release; upgrade the skill")
    c.executescript("""
    CREATE TABLE IF NOT EXISTS research(account_id INTEGER NOT NULL REFERENCES accounts(id),field TEXT NOT NULL,value TEXT NOT NULL,excerpt TEXT NOT NULL,url TEXT NOT NULL,checked TEXT NOT NULL,PRIMARY KEY(account_id,field));
    CREATE TABLE IF NOT EXISTS role_reviews(account_id INTEGER NOT NULL REFERENCES accounts(id),name_key TEXT NOT NULL,name TEXT NOT NULL,title TEXT NOT NULL,url TEXT NOT NULL,checked TEXT NOT NULL,PRIMARY KEY(account_id,name_key));
    CREATE TABLE IF NOT EXISTS suppressions(domain TEXT PRIMARY KEY,status TEXT NOT NULL,source TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS enrich_runs(run_id TEXT PRIMARY KEY,provider TEXT NOT NULL,authorized_credits INTEGER NOT NULL,state TEXT NOT NULL,details TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS rule_versions(id INTEGER PRIMARY KEY,config TEXT NOT NULL,reason TEXT NOT NULL,created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS prospect_exports(account_group TEXT PRIMARY KEY,account_id INTEGER NOT NULL REFERENCES accounts(id),exported_at TEXT NOT NULL,batch TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS prospect_export_account ON prospect_exports(account_id);
    """)
    if "event_date" not in {r["name"] for r in c.execute("PRAGMA table_info(research)")}:
        c.execute("ALTER TABLE research ADD COLUMN event_date TEXT NOT NULL DEFAULT ''")
    # Import only prior reservation identities. Do not read or modify old schedules, CRM events, or outcomes.
    # Old tables remain untouched for compatibility and to avoid destroying any user history.
    if schema_version<6 and c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='campaign_members'").fetchone():
        columns={r["name"] for r in c.execute("PRAGMA table_info(campaign_members)")}
        group_column="account_group" if "account_group" in columns else "group_key"
        c.execute(f"INSERT OR IGNORE INTO prospect_exports(account_group,account_id,exported_at,batch) SELECT {group_column},account_id,start,'legacy reservation' FROM campaign_members ORDER BY id")
    c.execute("PRAGMA user_version=6");c.commit()
    return c
DEFAULT_RULES={"minimum_providers":5,"minimum_locations":2,"fit_size":35,"fit_payer":20,"multi_site":10,"ehr_known":5,"hiring_signal":20,"growth_signal":10,"buyer_known":10,"buyer_email":10}
def rules(c):
    r=c.execute("SELECT id,config FROM rule_versions ORDER BY id DESC LIMIT 1").fetchone()
    return (r["id"],json.loads(r["config"])) if r else (0,DEFAULT_RULES)
def configure_rules(c,path,reason):
    r=json.loads(Path(path).read_text());version,old=rules(c)
    if not isinstance(r,dict) or not set(r)<=set(DEFAULT_RULES) or not reason.strip():raise ValueError("Approved rule changes require valid keys and rationale")
    new=dict(old,**r)
    for k,v in new.items():
        if type(v)!=int or (k.startswith("minimum") and not 2<=v<=1000) or (not k.startswith("minimum") and not 0<=v<=100):raise ValueError("Rule outside permitted range")
    with c:vid=c.execute("INSERT INTO rule_versions(config,reason,created) VALUES(?,?,?)",(json.dumps(new,sort_keys=True),reason,e.now())).lastrowid
    return {"rule_version":vid,"previous":version,"config":new}
def persona(title):
    if re.search(r"former|ex[- ]|assistant to|intern|student|retired|recruit",title,re.I):return ""
    for role in ("rcm","intake","finance","ops","owner","manager"):
        pattern=ROLES[role]
        if re.search(pattern,title,re.I):return role
    return ""
def role_level(title,p):
    """Likely responsibility, not verified spending or signature authority."""
    if re.search(r"\b(specialist|coordinator|associate|assistant|analyst|representative|intern|technician|receptionist|clerk|trainee)\b",title,re.I):
        return 0
    if re.search(r"\b(chief|ceo|coo|cfo|owner|founder|managing partner|managing member)\b",title,re.I):
        return 4
    if re.search(r"\b(vp|vice[- ]president|president)\b",title,re.I):
        return 3
    if re.search(r"\b(director|head)\b",title,re.I):
        return 2
    if re.search(r"\b(manager|administrator|lead|supervisor)\b",title,re.I):
        return 1
    return 0

def entry_order(f):
    # These thresholds are routing heuristics, not evidence of actual purchasing authority.
    # A documented reporting/ownership structure can override them.
    pc=field(f,"provider_count",0);lc=field(f,"location_count",0)
    large=lc>=10 or pc>=50
    small=not large and lc<=1 and (not pc or pc<20) and bool(pc or lc)
    focus=field(f,"buyer_focus","")
    if focus:return [focus],large,True
    signal=field(f,"insurance_hiring","") or field(f,"insurance_workflow","")
    intake=bool(re.search(r"intake|patient access|admissions|patient onboarding|referral coordinat",signal,re.I))
    insurance=bool(re.search(r"insur|prior auth|benefit|eligib|denial|billing|revenue cycle|\brcm\b|verificat",signal,re.I))
    if small:return ["owner","ops","manager","rcm","finance","intake"],False,False
    if large:
        # Do not automatically fall back to CEO or local office manager in a large organization.
        if intake and not insurance:return ["intake","ops","rcm","finance"],True,False
        if insurance:return ["rcm","ops","finance","intake"],True,False
        if field(f,"growth",""):return ["ops","rcm","finance","intake"],True,False
        return ["rcm","ops","finance","intake"],True,False
    if intake and not insurance:return ["intake","ops","rcm","owner","finance","manager"],False,False
    if insurance:return ["rcm","ops","finance","owner","manager","intake"],False,False
    return ["ops","rcm","finance","owner","manager","intake"],False,False

def ordered_entries(candidates,f,ignore_focus=False):
    if ignore_focus:f={k:v for k,v in f.items() if k!="buyer_focus"}
    order,large,explicit=entry_order(f)
    qualified=[]
    for x in candidates:
        p=x["persona"];level=role_level(x["title"],p)
        if p not in order or not level:continue
        if large and level<2 and not explicit:continue
        if p in ("rcm","intake") and level<2 and not explicit and not (field(f,"location_count",0)<=1 and field(f,"provider_count",0)<20):continue
        qualified.append(x)
    qualified.sort(key=lambda x:(order.index(x["persona"]),-role_level(x["title"],x["persona"]),e.norm(x["name"])))
    return qualified

def select_entry(candidates,f):
    return next(iter(ordered_entries(candidates,f)),None)

def contact_limit(f):
    lc=field(f,"location_count",0);pc=field(f,"provider_count",0)
    if lc>=10 or pc>=50:return 5
    if lc<=1 and pc<20 and (pc or lc):return 2
    return 3

def buying_group(candidates,f):
    primary=select_entry(candidates,f)
    if not primary:return []
    ranked=[primary];used_roles={primary["persona"]};used_names={e.norm(primary["name"])}
    # Distinct functions first, not five people with the same job.
    for x in ordered_entries(candidates,f,ignore_focus=True):
        if x["persona"] in used_roles or e.norm(x["name"]) in used_names:continue
        ranked.append(x);used_roles.add(x["persona"]);used_names.add(e.norm(x["name"]))
        if len(ranked)>=contact_limit(f):break
    return ranked

def put_fact(c,aid,r):
    field=r["field"]; v=r["value"]; url=r["url"]; excerpt=r["excerpt"]; checked=r["checked"]
    if field not in FIELDS or not e.url_ok(url) or not isinstance(excerpt,str) or len(excerpt.strip())<6 or day(checked)>day(today()) or not e.fresh(checked,90):raise ValueError("Invalid/stale research evidence")
    if field in ("provider_count","location_count"):
        if isinstance(v,bool) or not isinstance(v,int) or not 1<=v<=100000:raise ValueError("Count must be a positive integer, not an NPI proxy")
    elif field=="parent_domain":
        if not e.domain(v):raise ValueError("Invalid parent domain")
        v=e.domain(v)
    elif not isinstance(v,str) or not v.strip() or len(v)>500:raise ValueError("Invalid evidence value")
    if field=="buyer_focus" and v not in PRIMARY:raise ValueError("Buyer focus must be a reviewed operational or budget-owning persona")
    if field=="business_phone" and not re.fullmatch(r"[+\d(). -]{7,25}",v):raise ValueError("Business office phone format")
    observed=""
    if field in ("growth","insurance_hiring"):
        observed=r.get("signal_date","")
        if not e.fresh(checked,30) or not observed or not e.fresh(observed,90) or day(observed)>day(checked):raise ValueError("Timing signal must have a recent dated event and review")
    c.execute("INSERT INTO research(account_id,field,value,excerpt,url,checked,event_date) VALUES(?,?,?,?,?,?,?) ON CONFLICT(account_id,field) DO UPDATE SET value=excluded.value,excerpt=excluded.excerpt,url=excluded.url,checked=excluded.checked,event_date=excluded.event_date WHERE excluded.checked>=research.checked",(aid,field,json.dumps(v),excerpt.strip()[:1200],url,checked,observed))
def import_research(c,path):
    n=0
    # Transaction: an invalid row never leaves half a review imported.
    with c:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if not line.strip():continue
            r=json.loads(line);aid=int(r["account_id"]);a=c.execute("SELECT * FROM accounts WHERE id=? AND active=1",(aid,)).fetchone()
            if not a or not a["domain"] or e.domain(r["domain"])!=a["domain"]:raise ValueError("Research account/domain mismatch")
            for f in r.get("facts",[]):put_fact(c,aid,f)
            for p in r.get("people",[]):
                name=p["name"].strip();title=p["title"].strip();checked=p["checked"]
                if len(name.split())<2 or not persona(title) or not e.url_ok(p["url"]) or day(checked)>day(today()) or not e.fresh(checked,30):raise ValueError("Invalid/stale current-role evidence")
                c.execute("INSERT INTO role_reviews VALUES(?,?,?,?,?,?) ON CONFLICT(account_id,name_key) DO UPDATE SET name=excluded.name,title=excluded.title,url=excluded.url,checked=excluded.checked WHERE excluded.checked>=role_reviews.checked",(aid,e.norm(name),name,title,p["url"],checked))
            n+=1
    return {"research_accounts_imported":n}
def facts(c,aid):
    return {r["field"]:dict(r,value=json.loads(r["value"])) for r in c.execute("SELECT * FROM research WHERE account_id=?",(aid,)) if e.fresh(r["checked"],30 if r["field"] in ("growth","insurance_hiring") else 90) and (r["field"] not in ("growth","insurance_hiring") or e.fresh(r["event_date"],90))}
def field(f,k,default=None):return f[k]["value"] if k in f else default
def group(a,f):return field(f,"parent_domain") or a["domain"] or "account:"+str(a["id"])
def suppressed(c,a,g):
    # Known case-study customer is a default excluded account; CRM import extends coverage.
    if g=="alwayskeepprogressing.com" or a["domain"]=="alwayskeepprogressing.com" or "alwayskeep progressing" in a["name"].lower() or e.norm(a["name"])=="alwayskeepprogressing":return "known_customer"
    for d in {g,a["domain"]}:
        x=c.execute("SELECT status FROM suppressions WHERE domain=?",(d,)).fetchone()
        if x:return x[0]
    if c.execute("SELECT 1 FROM prospect_exports WHERE account_group=? OR account_id=?",(g,a["id"])).fetchone():return "already_exported"
    return ""
def import_exclusions(c,path):
    n=0
    with c,open(path,encoding="utf-8-sig",newline="") as file:
        for r in csv.DictReader(file):
            d=e.domain(r["domain"]);status=r["status"].lower().strip()
            if not d or status not in BLOCKED:raise ValueError("CRM CSV requires domain/status (customer/open_opportunity/do_not_contact/active_campaign/paused)")
            old=c.execute("SELECT status FROM suppressions WHERE domain=?",(d,)).fetchone()
            if old and old[0]=="do_not_contact":continue
            c.execute("INSERT OR REPLACE INTO suppressions VALUES(?,?,?)",(d,status,r.get("source") or "operator CRM import"))
            n+=1
    return {"suppressed":n}
def contact_set(c,a,multi):
    all_rows=c.execute("SELECT * FROM contacts WHERE account_id=?",(a["id"],)).fetchall()
    reviewed={r["name_key"]:r for r in c.execute("SELECT * FROM role_reviews WHERE account_id=?",(a["id"],)) if e.fresh(r["checked"],30)}
    candidates=[]
    keys={e.norm(x["name"]) for x in all_rows}|set(reviewed)
    for key in keys:
        same=[x for x in all_rows if e.norm(x["name"])==key]
        contact=e.choose_contact(same) if same else {}
        review=reviewed.get(key)
        if review:
            if contact and persona(contact["title"])!=persona(review["title"]):contact={}
            name=review["name"];title=review["title"];role_source=review["url"]
        else:
            # Strict campaign stage requires independently reviewed current role, not old enrichment-only titles.
            continue
        p=persona(title)
        if not p:continue
        mail=contact.get("email","") if contact.get("email_status") in ("valid","provider_valid") and e.matching_email(contact.get("email",""),a["domain"]) else ""
        candidates.append(dict(name=name,title=title,persona=p,email=mail,phone=contact.get("phone",""),linkedin=contact.get("linkedin",""),role_source=role_source))
    order=["ops","finance","owner","rcm","manager","intake"] if multi else ["owner","ops","finance","rcm","manager","intake"]
    candidates.sort(key=lambda x:(order.index(x["persona"]),not bool(x["email"]),x["name"]))
    return candidates
def reason_to_approach(f,fit_evidence):
    # One strongest problem/timing fact plus insurance evidence or scale.
    parts=[]
    strongest=next((f[k] for k in ("insurance_hiring","growth","insurance_workflow") if k in f),None)
    if strongest:parts.append(strongest["excerpt"].strip().rstrip(".;"))
    if "payer_mix" in f:parts.append(f["payer_mix"]["excerpt"].strip().rstrip(".;"))
    elif not strongest or strongest["field"]!="insurance_workflow":
        if fit_evidence:
            network=next((v for v in fit_evidence if v["kind"]=="payer_network"),None)
            if network:parts.append(network["detail"].strip().rstrip(".;"))
            else:
                # Old combined excerpts can contain reported/expired hiring; don't repeat those claims.
                raw=fit_evidence[0]["detail"]
                payers=list(dict.fromkeys(m.group(0) for m in e.PAYER.finditer(raw)))
                parts.append("Published insurance participation"+(": "+", ".join(payers[:6]) if payers else ""))
    if len(parts)<2:
        scale=f.get("location_count") or f.get("provider_count")
        if scale:parts.append(scale["excerpt"].strip().rstrip(".;"))
    return "; ".join(dict.fromkeys(x for x in parts if x))+("." if parts else "")
def evaluate(c,a):
    f=facts(c,a["id"]);g=group(a,f);block=suppressed(c,a,g)
    if not a["active"] or not e.registry_eligible(c,a["id"]):block="inactive"
    fit_evidence=[dict(x) for x in c.execute("SELECT * FROM evidence WHERE account_id=? AND kind IN ('fit_reviewed','payer_network') ORDER BY id",(a["id"],)) if e.fresh(x["checked"],90)]
    version,w=rules(c)
    pc=field(f,"provider_count");lc=field(f,"location_count");multi=bool(lc and lc>=w["minimum_locations"])
    size_ok=bool((pc and pc>=w["minimum_providers"]) or multi)
    fit=bool(a["domain"] and size_ok and (fit_evidence or field(f,"payer_mix")) and not block)
    if pc is not None and pc<w["minimum_providers"] and not multi:reason="below preferred size"
    elif not size_ok:reason="verify provider/location count"
    elif not a["domain"]:reason="verify website and identity"
    elif not (fit_evidence or field(f,"payer_mix")):reason="verify insurance participation"
    else:reason="account fits"
    ct=contact_set(c,a,multi)
    buying_contacts=buying_group(ct,f)
    primary=next(iter(buying_contacts),None)
    natural_order=entry_order({k:v for k,v in f.items() if k!="buyer_focus"})[0]
    preferred_titles="; ".join(TITLE_HINTS[p] for p in dict.fromkeys(entry_order(f)[0]+natural_order))
    # Never replace the selected problem owner merely because another email is available.
    backup=buying_contacts[1] if len(buying_contacts)>1 else None
    signal="; ".join(k for k in ("insurance_hiring","growth") if k in f) or ("documented_insurance_workflow" if "insurance_workflow" in f else "insurance_fit")
    fit_score=w["fit_size"]*int(size_ok)+w["fit_payer"]*int(bool(fit_evidence or field(f,"payer_mix")))+w["multi_site"]*int(multi)+w["ehr_known"]*int(bool(field(f,"ehr")))
    timing=w["hiring_signal"]*int("insurance_hiring" in f)+w["growth_signal"]*int("growth" in f)
    access=w["buyer_known"]*int(bool(primary))+w["buyer_email"]*int(bool(primary and primary["email"]))
    fact=next((f[k] for k in ("insurance_hiring","growth","location_count","provider_count","payer_mix") if k in f),None)
    evidence_key=hashlib.sha256(json.dumps({"facts":f,"fit":fit_evidence,"buyer":primary},sort_keys=True).encode()).hexdigest()
    return dict(account_id=a["id"],company=a["name"],domain=a["domain"],website=a["website"],states=a["states"],specialties=a["specialties"],group=g,blocked=block,fit=fit,reason=reason,fit_score=fit_score,timing_score=timing,access_score=access,score=fit_score+timing+access,primary=primary,backup=backup,buying_contacts=buying_contacts,preferred_titles=preferred_titles,signal=signal,facts=f,fit_evidence=fit_evidence,fact=fact,evidence_key=evidence_key,approach_reason=reason_to_approach(f,fit_evidence))
def ranked(c,states=None,specialties=None):
    out=[]
    for a in c.execute("SELECT * FROM accounts WHERE active=1"):
        if states and not set(states)&e.state_codes(a["states"]):continue
        if specialties and not set(specialties)&set(a["specialties"].split(";")):continue
        out.append(evaluate(c,a))
    return sorted(out,key=lambda x:(x["blocked"]!="",not x["fit"],-x["score"],x["account_id"]))
def write_csv(path,rows,fields):
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
    with p.open("x",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        w.writerows({k:e.safe_cell(r.get(k,"")) for k in fields} for r in rows)
def prepare(c,output,count,states=None,specialties=None,max_queries=12,workers=4,fetch=e.fetch_json):
    import generate as g
    states=states or g.DEFAULT_STATES;specialties=specialties or g.DEFAULT_SPEC
    queries=0;raw=0;errors=[]
    while queries<max_queries:
        usable={x["group"] for x in ranked(c,states,specialties) if not x["blocked"]}
        if len(usable)>=count:break
        r=g.collect_wave(c,states,specialties,min(max_queries-queries,workers),workers,fetch)
        queries+=r["queries"];raw+=r["raw"];errors+=r["errors"]
        if not r["queries"] or errors:break
    r=queue(c,output,count,states,specialties);r.update(registry_queries=queries,raw_records=raw,source_errors=errors)
    return r
def queue(c,output,count,states=None,specialties=None):
    rows=[];seen=set();groups=ranked(c,states,specialties)
    for x in groups:
        if x["blocked"] or x["group"] in seen:continue
        if len(rows)>=count:break
        seen.add(x["group"])
        p=x["primary"] or {}
        rows.append(dict(account_id=x["account_id"],company=x["company"],domain=x["domain"],website=x["website"],states=x["states"],specialties=x["specialties"],stage="research" if not x["fit"] else "buyer research" if not p else "enrich buyer" if not p.get("email") else "ready",reason=x["reason"],buyer=p.get("name",""),title=p.get("title",""),preferred_titles=x["preferred_titles"],contact_target=contact_limit(x["facts"]),named_contacts=len(x["buying_contacts"]),ready_contacts=sum(bool(b["email"]) for b in x["buying_contacts"]),fit_score=x["fit_score"],timing_score=x["timing_score"],access_score=x["access_score"]))
    write_csv(output,rows,["account_id","company","domain","website","states","specialties","stage","reason","buyer","title","preferred_titles","contact_target","named_contacts","ready_contacts","fit_score","timing_score","access_score"])
    return {"queued":len(rows),"requested":count,"by_stage":dict(Counter(r["stage"] for r in rows)),"excluded":dict(Counter(x["blocked"] for x in groups if x["blocked"]))}
def contacts_queue(c,output,count,states=None,specialties=None):
    rows=[];seen=set()
    for x in ranked(c,states,specialties):
        if len(seen)>=count:break
        if not x["fit"] or not x["buying_contacts"] or x["group"] in seen:continue
        seen.add(x["group"])
        for i,p in enumerate(x["buying_contacts"],1):
            rows.append(dict(account_id=x["account_id"],company=x["company"],domain=x["domain"],contact_rank=i,name=p["name"],title=p["title"],work_email=p["email"],stage="ready" if p["email"] else "enrich"))
    write_csv(output,rows,["account_id","company","domain","contact_rank","name","title","work_email","stage"])
    return {"accounts":len(seen),"contacts":len(rows),"needs_enrichment":sum(r["stage"]=="enrich" for r in rows)}

def enrich(c,provider,count,budget,run_id,allow_paid,states=None,specialties=None):
    if provider not in ("apollo","prospeo"):raise ValueError("Unsupported native adapter; use the reviewed queue with another authorized provider and import canonical contacts")
    if not allow_paid or budget<1:raise ValueError("Explicit paid-credit approval and positive credit budget required")
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}",run_id):raise ValueError("Use a unique safe run ID")
    existing=c.execute("SELECT * FROM enrich_runs WHERE run_id=?",(run_id,)).fetchone()
    if existing:raise ValueError("Run ID already used; reconcile provider credits before a new run")
    if c.execute("SELECT 1 FROM enrich_runs WHERE state IN ('running','review')").fetchone():raise ValueError("Interrupted enrichment run needs reconciliation; do not retry blindly")
    if not __import__("os").getenv("APOLLO_API_KEY" if provider=="apollo" else "PROSPEO_API_KEY"):raise ValueError("Missing provider credential; zero calls")
    waves=defaultdict(list);seen=set();selected=0
    cutoff=(dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=30)).isoformat()
    for x in ranked(c,states,specialties):
        if not x["fit"] or not x["buying_contacts"] or x["group"] in seen:continue
        seen.add(x["group"])
        a=c.execute("SELECT * FROM accounts WHERE id=?",(x["account_id"],)).fetchone()
        for rank,p in enumerate(x["buying_contacts"],1):
            if p["email"]:continue
            kind="prospects:"+provider+":"+e.norm(p["name"])
            # Older receipts were account-only; retain their anti-retry protection for rank 1.
            keys=(kind,"campaign:"+provider+":"+e.norm(p["name"]),"campaign:"+provider if rank==1 else kind)
            if c.execute("SELECT 1 FROM checks WHERE account_id=? AND kind IN (?,?,?) AND checked>=?",(a["id"],*keys,cutoff)).fetchone():continue
            waves[rank].append((a,p["name"],kind))
    selected_rows=[r for rank in sorted(waves) for r in waves[rank]][:count]
    if not selected_rows:return {"processed":0,"credit_reserved_or_spent":0,"stopped":"No eligible named contacts needing enrichment"}
    # Split by rank; each wave is at most one name per account for native batch adapters.
    count_remaining=count;planned=[]
    for rank in sorted(waves):
        batch=waves[rank][:count_remaining]
        if batch:planned.append(batch);count_remaining-=len(batch)
        if count_remaining<=0:break
    c.execute("INSERT INTO enrich_runs VALUES(?,?,?,?,?)",(run_id,provider,budget,"running",json.dumps({"targets":[[a["id"],name] for a,name,_ in selected_rows]})));c.commit()
    import api_enrichment as api
    result={"processed_ids":[],"processed_contacts":0,"contacts":0,"calls":0,"credit_reserved_or_spent":0,"stopped":"","provider":provider}
    for batch in planned:
        remaining=budget-result["credit_reserved_or_spent"]
        if remaining<=0:result["stopped"]="credit budget reached";break
        targets={a["id"]:name for a,name,_ in batch}
        r=api.native_enrich(c,provider,[a for a,_,_ in batch],remaining,targets=targets)
        spent=r.get("credit_reserved_or_spent",0)
        if type(spent)!=int or not 0<=spent<=remaining:
            result["stopped"]="Unexpected provider credit report; stopped";result["credit_reserved_or_spent"]=budget;break
        result["credit_reserved_or_spent"]+=spent
        for key in ("contacts","calls"):result[key]+=r.get(key,0)
        ids=set(r.get("processed_ids",[]))
        result["processed_ids"].extend(sorted(ids));result["processed_contacts"]+=len(ids)
        for a,name,kind in batch:
            if a["id"] in ids:c.execute("INSERT OR REPLACE INTO checks VALUES(?,?,?,?)",(a["id"],kind,e.now(),"attempted"))
        result["stopped"]=r.get("stopped","")
        c.execute("UPDATE enrich_runs SET details=? WHERE run_id=?",(json.dumps(result),run_id));c.commit()
        if result["stopped"]:break
    state="review" if result.get("stopped") and any(t in result["stopped"].lower() for t in ("interrupt","schema","validation","unexpected","http","error")) else "complete"
    c.execute("UPDATE enrich_runs SET state=?,details=? WHERE run_id=?",(state,json.dumps(result),run_id));c.commit()
    return result
def export(c,count,output,states=None,specialties=None,preview=False,count_unit="accounts"):
    if count<1 or count_unit not in ("accounts","contacts"):raise ValueError("Choose a positive count and accounts or contacts")
    path=Path(output);path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists():raise FileExistsError("Choose an unused output path")
    rows=[];seen=set();account_count=0;missing_secondary=0;temp=None;published=False
    c.execute("BEGIN IMMEDIATE")
    try:
        for x in ranked(c,states,specialties):
            if (account_count if count_unit=="accounts" else len(rows))>=count:break
            primary=x["primary"]
            if not x["fit"] or not primary or not primary["email"] or x["group"] in seen:continue
            reason=x["approach_reason"]
            if not reason:continue
            seen.add(x["group"]);account_count+=1
            office=field(x["facts"],"business_phone","")
            ready=[p for p in x["buying_contacts"] if p["email"]]
            missing_secondary+=len(x["buying_contacts"])-len(ready)
            used_mail=set();rank=0
            for p in ready:
                if count_unit=="contacts" and len(rows)>=count:break
                if p["email"].lower() in used_mail:continue
                used_mail.add(p["email"].lower());rank+=1
                first,*last=p["name"].split()
                rows.append({"Company":x["company"],"State(s)":x["states"],"Website":x["website"],"Contact priority":rank,"First name":first,"Last name":" ".join(last),"Title":p["title"],"Work email":p["email"],"Business phone":office,"Direct work phone":p["phone"],"LinkedIn":p["linkedin"],"Reason to approach":reason})
            if not preview:
                c.execute("INSERT INTO prospect_exports VALUES(?,?,?,?)",(x["group"],x["account_id"],e.now(),path.name))
        base=["Company","State(s)","Website","Contact priority","First name","Last name","Title","Work email","Business phone","Direct work phone","LinkedIn","Reason to approach"]
        fields=[f for f in base if f!="Direct work phone" or any(r["Direct work phone"] for r in rows)]
        # Stage beside the destination; link atomically without overwriting an existing file.
        with tempfile.TemporaryDirectory(prefix=".solum-export-",dir=path.parent) as d:
            temp=Path(d)/"prospects.csv"
            write_csv(temp,rows,fields)
            os.link(temp,path);published=True
        c.rollback() if preview else c.commit()
    except BaseException:
        c.rollback()
        if published:path.unlink(missing_ok=True)
        raise
    return {"exported_accounts":account_count,"requested":count,"count_unit":count_unit,"shortfall":count-(account_count if count_unit=="accounts" else len(rows)),"contacts":len(rows),"named_secondary_contacts_missing_email":missing_secondary,"preview":preview}

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--db",required=True);s=p.add_subparsers(dest="command",required=True)
    for name in ("import-research","import-exclusions"):
        a=s.add_parser(name);a.add_argument("--file",required=True)
    for name in ("queue","contacts-queue","export","prepare"):
        a=s.add_parser(name);a.add_argument("--count",type=int,required=True);a.add_argument("--output",required=True)
        a.add_argument("--states",nargs="+",choices=e.STATES);a.add_argument("--specialties",nargs="+",choices=e.SPECIALTIES)
        if name=="export":a.add_argument("--preview",action="store_true");a.add_argument("--count-unit",choices=["accounts","contacts"],default="accounts")
        if name=="prepare":a.add_argument("--max-queries",type=int,default=12);a.add_argument("--workers",type=int,default=4,choices=range(1,7))
    a=s.add_parser("configure-rules");a.add_argument("--file",required=True);a.add_argument("--reason",required=True)
    a=s.add_parser("reconcile-enrichment");a.add_argument("--run-id",required=True);a.add_argument("--provider-receipt",required=True)
    a=s.add_parser("enrich");a.add_argument("--provider",choices=["apollo","prospeo"],required=True);a.add_argument("--count",required=True,type=int);a.add_argument("--run-id",required=True);a.add_argument("--credit-budget",required=True,type=int);a.add_argument("--allow-paid",action="store_true");a.add_argument("--states",nargs="+",choices=e.STATES);a.add_argument("--specialties",nargs="+",choices=e.SPECIALTIES)
    args=p.parse_args(argv);c=db(args.db)
    try:
        if getattr(args,"count",1)<1:raise ValueError("Count must be positive")
        cmd=args.command
        if cmd=="import-research":r=import_research(c,args.file)
        elif cmd=="import-exclusions":r=import_exclusions(c,args.file)
        elif cmd=="reconcile-enrichment":
            cur=c.execute("SELECT state FROM enrich_runs WHERE run_id=?",(args.run_id,)).fetchone()
            if not cur or cur["state"] not in ("running","review") or not args.provider_receipt.strip():raise ValueError("Only an interrupted run with reconciled provider receipt can be released")
            c.execute("UPDATE enrich_runs SET state='reconciled',details=details||? WHERE run_id=?",("\nReconciliation: "+args.provider_receipt,args.run_id));c.commit();r={"reconciled":args.run_id}
        elif cmd=="queue":r=queue(c,args.output,args.count,args.states,args.specialties)
        elif cmd=="contacts-queue":r=contacts_queue(c,args.output,args.count,args.states,args.specialties)
        elif cmd=="prepare":r=prepare(c,args.output,args.count,args.states,args.specialties,args.max_queries,args.workers)
        elif cmd=="configure-rules":r=configure_rules(c,args.file,args.reason)
        elif cmd=="export":r=export(c,args.count,args.output,args.states,args.specialties,args.preview,args.count_unit)
        else:r=enrich(c,args.provider,args.count,args.credit_budget,args.run_id,args.allow_paid,args.states,args.specialties)
        print(json.dumps(r,indent=2));return 2 if r.get("shortfall",0)>0 else 0
    except (ValueError,KeyError,OSError,sqlite3.Error) as exc:
        print(json.dumps({"error":str(exc)}),file=sys.stderr);return 1
    finally:c.close()
if __name__=="__main__":sys.exit(main())
