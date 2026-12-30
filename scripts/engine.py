#!/usr/bin/env python3
"""Solum prospecting engine, Python 3.9+, standard library only."""
import argparse, csv, datetime as dt, hashlib, io, json, os, re, sqlite3, subprocess, sys, tempfile, time, urllib.parse as up, urllib.request as ur, urllib.error as ue, urllib.robotparser as robots, zipfile
from html.parser import HTMLParser
from pathlib import Path

REGISTRY="https://npiregistry.cms.hhs.gov/api/"
NPD="https://directory.cms.gov/fhir/Organization"
SPECIALTIES={
 "aba": [("103K00000X","Behavior Analyst"),("106S00000X","Behavior Technician")],
 "pt": [("225100000X","Physical Therapist"),("261QP2000X","Physical Therapy")],
 "speech": [("235Z00000X","Speech-Language Pathologist")],
 "ot": [("225X00000X","Occupational Therapist"),("225XP0200X","Occupational Therapist")],
 "home-health": [("251E00000X","Home Health")],
 "behavioral-health": [("261QM0801X","Mental Health (Including Community Mental Health Center)"),("251S00000X","Community/Behavioral Health")],
 "imaging": [("261QR0200X","Radiology")],
 "infusion": [("261QI0500X","Infusion Therapy")],
}
STATES="AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split()
EMAIL=re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
ROLE=re.compile(r"revenue cycle|\brcm\b|insurance|authori[zs]ation|intake|patient access|admissions|patient onboarding|referral management|billing|operations|\bcoo\b|\bceo\b|chief operating|chief operations|chief executive|chief administrative|chief financial|\bcfo\b|finance|founder|owner|managing partner|managing member|regional director|area director|practice manager|executive director|clinic director|administrator",re.I)
PERSONAL={"gmail.com","yahoo.com","hotmail.com","outlook.com","aol.com","icloud.com","proton.me"}
GENERIC={"info","contact","hello","sales","office","admin","intake","support","billing","reception","careers","hr","team"}
PAYER=re.compile(r"\b(aetna|cigna|unitedhealthcare|united healthcare|anthem|blue cross|blue shield|bcbs|medicaid|medicare|tricare|humana|kaiser|molina|centene|carelon)\b",re.I)
INSURANCE=re.compile(r"\b(insurance|health plans?|in.network|accepted plans?|accept(?:s|ed)? insurance|insurance carriers)\b",re.I)
JOB=re.compile(r"insurance verification|benefit verification|prior authori[zs]ation|revenue cycle|patient intake|authorization specialist|eligibility specialist",re.I)
USER_AGENT="SolumProspectingResearch/0.1"
def now(): return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
def norm(s):
    s=re.sub(r"\b(limited liability company|professional corporation|llc|pllc|incorporated|inc|corp|corporation|ltd|llp|pc)\b","",str(s).lower())
    return re.sub(r"[^a-z0-9]","",s)
def domain(s):
    s=(s or "").strip()
    if not s:return ""
    if "://" not in s:s="https://"+s
    try: host=(up.urlsplit(s).hostname or "").lower().rstrip(".")
    except ValueError:return ""
    if host.startswith("www."):host=host[4:]
    return host if "." in host and host not in PERSONAL else ""
def url_ok(s): return isinstance(s,str) and up.urlsplit(s).scheme in ("https","http") and bool(up.urlsplit(s).hostname)
def matching_email(e,d):
    return bool(d and EMAIL.fullmatch(e or "") and e.split("@")[1].lower()==d and e.split("@")[0].lower() not in GENERIC)
def safe_cell(v):
    s=str(v or "")
    return "'"+s if s and s[:1] in "=+-@\t\r" else s
def fetch_json(url, timeout=25):
    for n in range(3):
        try:
            req=ur.Request(url,headers={"User-Agent":USER_AGENT,"Accept":"application/json"})
            with ur.urlopen(req,timeout=timeout) as r:return json.load(r)
        except ue.HTTPError as e:
            if e.code not in (429,500,502,503,504) or n==2:raise
            wait=e.headers.get("Retry-After","")
            if e.code==429: raise RuntimeError("Rate limited; retry after "+(wait or "provider reset"))
            time.sleep(2**n)
        except (TimeoutError,ue.URLError):
            if n==2:raise
            time.sleep(2**n)
def open_db(path):
    con=sqlite3.connect(path,timeout=30)
    con.row_factory=sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript("""
    CREATE TABLE IF NOT EXISTS accounts(id INTEGER PRIMARY KEY,name TEXT NOT NULL,domain TEXT DEFAULT '',website TEXT DEFAULT '',states TEXT DEFAULT '',specialties TEXT DEFAULT '',phone TEXT DEFAULT '',phone_source TEXT DEFAULT '',created TEXT NOT NULL,updated TEXT NOT NULL,active INTEGER DEFAULT 1);
    CREATE TABLE IF NOT EXISTS aliases(key TEXT PRIMARY KEY,account_id INTEGER NOT NULL REFERENCES accounts(id));
    CREATE TABLE IF NOT EXISTS evidence(id INTEGER PRIMARY KEY,account_id INTEGER NOT NULL REFERENCES accounts(id),kind TEXT NOT NULL,detail TEXT NOT NULL,url TEXT NOT NULL,checked TEXT NOT NULL,UNIQUE(account_id,kind,url,detail));
    CREATE TABLE IF NOT EXISTS contacts(id INTEGER PRIMARY KEY,account_id INTEGER NOT NULL REFERENCES accounts(id),name TEXT NOT NULL,title TEXT NOT NULL,email TEXT DEFAULT '',email_status TEXT DEFAULT '',phone TEXT DEFAULT '',phone_type TEXT DEFAULT '',source TEXT NOT NULL,checked TEXT NOT NULL,linkedin TEXT DEFAULT '',UNIQUE(account_id,name,email,source));
    CREATE TABLE IF NOT EXISTS exports(account_id INTEGER PRIMARY KEY REFERENCES accounts(id),batch TEXT NOT NULL,exported TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS issues(id INTEGER PRIMARY KEY,detail TEXT NOT NULL,created TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_aliases_account ON aliases(account_id,key);
    CREATE INDEX IF NOT EXISTS idx_evidence_filter ON evidence(account_id,kind,checked);
    CREATE INDEX IF NOT EXISTS idx_contacts_account_status ON contacts(account_id,email_status,checked);
    CREATE TABLE IF NOT EXISTS source_cursors(key TEXT PRIMARY KEY,skip INTEGER NOT NULL,done INTEGER NOT NULL,updated TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS registry_status(npi TEXT PRIMARY KEY,status TEXT NOT NULL,checked TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS checks(account_id INTEGER NOT NULL REFERENCES accounts(id),kind TEXT NOT NULL,checked TEXT NOT NULL,result TEXT NOT NULL,PRIMARY KEY(account_id,kind));
    """)
    return con
def state_codes(value):
    """Recognize US postal abbreviations from CSV lists, including comma-separated multi-state labels."""
    return set(re.findall(r"(?<![A-Za-z])([A-Z]{2})(?![A-Za-z])",str(value or ""))) & set(STATES)
def union_values(a,b):
    return ";".join(sorted(set(x.strip() for x in ((a or "")+";"+(b or "")).split(";") if x.strip())))
def add_evidence(c,aid,kind,detail,url,checked=None):
    if detail and url_ok(url):
        c.execute("INSERT OR IGNORE INTO evidence(account_id,kind,detail,url,checked) VALUES(?,?,?,?,?)",(aid,kind,detail[:1500],url,checked or now()))
def account(c,r):
    name=(r.get("name") or "").strip(); d=domain(r.get("website") or r.get("domain"))
    if not norm(name):return None
    # Conservative org-level grouping. Identical normalized names are suppressed even across states.
    keys=["name:"+norm(name)] + (["domain:"+d] if d else [])
    for k in ("npi","parent_id","fhir_tax"):
        if r.get(k):keys.append(k+":"+str(r[k]))
    ids={x[0] for key in keys for x in c.execute("SELECT account_id FROM aliases WHERE key=?",(key,))}
    if len(ids)>1:
        # Never silently merge records that disagree. Suppress conflicting accounts from export until reviewed.
        for i in ids:add_evidence(c,i,"identity_conflict","Conflicting identities; review before export",r.get("source",""))
        c.executemany("UPDATE accounts SET active=0 WHERE id=?",[(i,) for i in ids])
        c.execute("INSERT INTO issues(detail,created) VALUES(?,?)",("Conflicting identity keys for "+name,now()))
        return None
    if ids:
        aid=next(iter(ids)); old=c.execute("SELECT * FROM accounts WHERE id=?",(aid,)).fetchone()
        if d and old["domain"] and old["domain"]!=d:
            c.execute("INSERT INTO issues(detail,created) VALUES(?,?)",("Domain conflict for "+name,now()))
            c.execute("UPDATE accounts SET active=0 WHERE id=?",(aid,))
            return None
        c.execute("UPDATE accounts SET domain=?,website=?,states=?,specialties=?,phone=?,phone_source=?,updated=? WHERE id=?",
          (old["domain"] or d,old["website"] or r.get("website",""),union_values(old["states"],r.get("states","")),union_values(old["specialties"],r.get("specialties","")),old["phone"] or r.get("phone",""),old["phone_source"] or r.get("phone_source",""),now(),aid))
    else:
        aid=c.execute("INSERT INTO accounts(name,domain,website,states,specialties,phone,phone_source,created,updated) VALUES(?,?,?,?,?,?,?,?,?)",
            (name,d,r.get("website",""),r.get("states",""),r.get("specialties",""),r.get("phone",""),r.get("phone_source",""),now(),now())).lastrowid
    for key in keys:c.execute("INSERT OR IGNORE INTO aliases VALUES(?,?)",(key,aid))
    if r.get("npi") and r.get("npi_status") in ("A","D"):c.execute("INSERT OR REPLACE INTO registry_status VALUES(?,?,?)",(r["npi"],r["npi_status"],now()))
    add_evidence(c,aid,"discovery",r.get("discovery","Organization record"),r.get("source",""),r.get("checked"))
    return aid
def npi_row(r,specialty):
    basic=r.get("basic",{})
    if r.get("enumeration_type")!="NPI-2" or basic.get("status")!="A":return None
    codes={k for k,_ in SPECIALTIES[specialty]}
    if not codes.intersection(t.get("code") for t in r.get("taxonomies",[])):return None
    loc=next((a for a in r.get("addresses",[]) if a.get("address_purpose")=="LOCATION"),{})
    if loc.get("country_code")!="US" or loc.get("state") not in STATES:return None
    n=str(r.get("number",""))
    if not re.fullmatch(r"\d{10}",n):return None
    link=REGISTRY+"?"+up.urlencode({"version":"2.1","number":n})
    return dict(name=basic.get("organization_name",""),npi=n,npi_status="A",states=loc["state"],specialties=specialty,phone=loc.get("telephone_number",""),phone_source=link,source=link,discovery="Active Type 2 NPI; taxonomy: "+specialty)
def discover(c,states,specialties,max_records,fetch=fetch_json,refresh=False):
    processed=0;cap=[];queries=0;covered={}
    windows=list(dict.fromkeys((state,spec,desc) for spec in specialties for _,desc in SPECIALTIES[spec] for state in states))
    if refresh:
        c.executemany("DELETE FROM source_cursors WHERE key=?",[(json.dumps(w),) for w in windows]);c.commit()
    while processed<max_records:
        progressed=False
        for state,spec,desc in windows:
            key=json.dumps((state,spec,desc))
            cursor=c.execute("SELECT skip,done FROM source_cursors WHERE key=?",(key,)).fetchone()
            skip=cursor["skip"] if cursor else 0
            if cursor and cursor["done"]:continue
            if skip>1000:
                cap.append(state+":"+desc);c.execute("INSERT OR REPLACE INTO source_cursors VALUES(?,?,?,?)",(key,skip,1,now()));c.commit();continue
            lim=min(200,max_records-processed)
            if lim<=0:break
            u=REGISTRY+"?"+up.urlencode(dict(version="2.1",enumeration_type="NPI-2",taxonomy_description=desc,state=state,limit=lim,skip=skip))
            data=fetch(u);queries+=1;progressed=True
            if "Errors" in data:raise ValueError("CMS query error: "+str(data["Errors"]))
            rows=data.get("results")
            if not isinstance(rows,list):raise ValueError("Unexpected NPI response")
            covered[state+":"+spec]=covered.get(state+":"+spec,0)+len(rows)
            for r in rows:
                processed+=1;a=npi_row(r,spec)
                if a:account(c,a)
            next_skip=skip+len(rows)
            done=int(len(rows)<lim or next_skip>1000)
            if next_skip>1000 and len(rows)==lim:cap.append(state+":"+desc)
            c.execute("INSERT OR REPLACE INTO source_cursors VALUES(?,?,?,?)",(key,next_skip,done,now()));c.commit()
        if not progressed:break
    return {"records_processed":processed,"api_windows_capped":cap,"queries":queries,"coverage":covered,"stopped_at_budget":processed>=max_records,"note":"Capped or completed API windows require bulk file for exhaustive coverage; --refresh rechecks first pages."}
def import_bulk(c,path,states,specialties):
    cnt=0
    with zipfile.ZipFile(path) as z:
        candidates=[x for x in z.namelist() if re.search(r"(?:^|/)npidata_pfile_.*\.csv$",x,re.I) and "header" not in x.lower()]
        if len(candidates)!=1:raise ValueError("Expected one NPPES main CSV in ZIP")
        with z.open(candidates[0]) as f:
            r=csv.DictReader(io.TextIOWrapper(f,encoding="utf-8-sig",errors="replace",newline=""))
            for row in r:
                if row.get("Entity Type Code") not in ("2",""):continue
                deactivate=row.get("NPI Deactivation Date",""); reactivate=row.get("NPI Reactivation Date","")
                if deactivate:
                    try:
                        if not reactivate or dt.datetime.strptime(reactivate,"%m/%d/%Y")<=dt.datetime.strptime(deactivate,"%m/%d/%Y"):
                            npi=row.get("NPI","")
                            if re.fullmatch(r"\d{10}",npi) and c.execute("SELECT 1 FROM aliases WHERE key=?",("npi:"+npi,)).fetchone():c.execute("INSERT OR REPLACE INTO registry_status VALUES(?,?,?)",(npi,"D",now()))
                            continue
                    except ValueError:continue
                if row.get("Entity Type Code")!="2" or not row.get("Provider Organization Name (Legal Business Name)"):continue
                state=row.get("Provider Business Practice Location Address State Name","")
                if state not in states:continue
                codes={row.get("Healthcare Provider Taxonomy Code_"+str(i)) for i in range(1,16)}
                matched=[s for s in specialties if codes.intersection(k for k,_ in SPECIALTIES[s])]
                if not matched:continue
                n=row.get("NPI","")
                if not re.fullmatch(r"\d{10}",n):continue
                source=REGISTRY+"?"+up.urlencode({"version":"2.1","number":n})
                account(c,dict(name=row["Provider Organization Name (Legal Business Name)"],npi=n,npi_status="A",states=state,specialties=";".join(matched),phone=row.get("Provider Business Practice Location Address Telephone Number",""),phone_source=source,source=source,discovery="NPPES bulk organization taxonomy"))
                cnt+=1
                if cnt%1000==0:c.commit()
    c.commit();return {"matched_bulk_records":cnt}
def registry_eligible(c,aid):
    rows=c.execute("SELECT coalesce(r.status,'unknown') FROM aliases a LEFT JOIN registry_status r ON r.npi=substr(a.key,5) WHERE a.account_id=? AND a.key LIKE 'npi:%'",(aid,)).fetchall()
    return not rows or any(x[0]!="D" for x in rows)
def apply_deactivations(c,path):
    """Read CMS published deactivation file (CSV or ZIP). Re-ingest a newer registry snapshot for reactivation."""
    def consume(reader):
        count=0
        if "NPI" not in (reader.fieldnames or []):raise ValueError("Missing NPI field")
        for row in reader:
            npi=row.get("NPI","").strip()
            if re.fullmatch(r"\d{10}",npi) and c.execute("SELECT 1 FROM aliases WHERE key=?",("npi:"+npi,)).fetchone():
                c.execute("INSERT OR REPLACE INTO registry_status VALUES(?,?,?)",(npi,"D",now()));count+=1
        return count
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            names=[x for x in z.namelist() if x.lower().endswith(".csv") and "header" not in x.lower()]
            if len(names)!=1:raise ValueError("Expected a single deactivation data CSV")
            with z.open(names[0]) as stream:n=consume(csv.DictReader(io.TextIOWrapper(stream,encoding="utf-8-sig",newline="")))
    else:
        with open(path,encoding="utf-8-sig",newline="") as stream:n=consume(csv.DictReader(stream))
    c.commit();return {"known_npis_marked_deactivated":n}
def get_npd(c,npi,fetch=fetch_json):
    u=NPD+"?"+up.urlencode({"identifier":"http://hl7.org/fhir/sid/us-npi|"+npi,"_count":20})
    d=fetch(u)
    if d.get("resourceType")!="Bundle":raise ValueError("Unexpected FHIR response")
    matches=[]
    for e in d.get("entry",[]):
        r=e.get("resource",{}); identifiers=r.get("identifier",[])
        if r.get("resourceType")=="Organization" and r.get("active") is True and any(j.get("system")=="http://hl7.org/fhir/sid/us-npi" and j.get("value")==npi for j in identifiers):matches.append(r)
    if len(matches)!=1:return False
    r=matches[0]
    tax=next((j.get("value") for j in r.get("identifier",[]) if j.get("system")=="https://npd.cms.gov/fhir/sid/us-pseudo-ein"),None)
    a=c.execute("SELECT a.* FROM accounts a JOIN aliases k ON k.account_id=a.id WHERE k.key=?",("npi:"+npi,)).fetchone()
    if not a:return False
    site=next((j.get("value","") for j in r.get("telecom",[]) if j.get("system")=="url" and url_ok(j.get("value"))),"")
    result=account(c,dict(name=a["name"],npi=npi,website=site,fhir_tax=hashlib.sha256(tax.encode()).hexdigest() if tax else "",source=u,discovery="CMS NPD exact NPI affiliation match"))
    c.commit();return result is not None
def payer_check(c,npi,base,payer,fetch=fetch_json):
    """A listing alone is NOT a network match; require an active OrganizationAffiliation
    containing the exact organization and a named network reference."""
    if not base.startswith("https://") or not url_ok(base):raise ValueError("Provide an official public HTTPS FHIR base")
    a=c.execute("SELECT account_id FROM aliases WHERE key=?",("npi:"+npi,)).fetchone()
    if not a:return {"matched":False,"reason":"NPI not in account database"}
    u=base.rstrip("/")+"/Organization?"+up.urlencode({"identifier":"http://hl7.org/fhir/sid/us-npi|"+npi,"_count":50})
    d=fetch(u)
    if d.get("resourceType")!="Bundle":raise ValueError("Unexpected provider directory response")
    refs=[]
    for entry in d.get("entry",[]):
        org=entry.get("resource",{})
        if org.get("resourceType")!="Organization" or org.get("active") is not True:continue
        if not any(i.get("system")=="http://hl7.org/fhir/sid/us-npi" and i.get("value")==npi for i in org.get("identifier",[])):continue
        if org.get("id"):refs.append("Organization/"+org["id"])
    hits=[]
    today=dt.datetime.now(dt.timezone.utc).date().isoformat()
    for ref in set(refs):
        link=base.rstrip("/")+"/OrganizationAffiliation?"+up.urlencode({"participating-organization":ref,"_count":100})
        bundle=fetch(link)
        if bundle.get("resourceType")!="Bundle":continue
        for row in bundle.get("entry",[]):
            aff=row.get("resource",{});period=aff.get("period",{})
            participant=aff.get("participatingOrganization",{}).get("reference","")
            if aff.get("resourceType")!="OrganizationAffiliation" or aff.get("active") is not True or not (participant==ref or participant.endswith("/"+ref)):continue
            if period.get("end","9999-12-31")[:10]<today or period.get("start","0001-01-01")[:10]>today:continue
            networks=[x.get("display") or x.get("reference") for x in aff.get("network",[]) if x.get("reference")]
            if not networks:continue
            detail=payer+" public directory: exact organizational NPI; active network affiliation ("+", ".join(networks[:4])+")"
            add_evidence(c,a[0],"payer_network",detail,link);hits.append(detail)
    c.commit();return {"matched":bool(hits),"organization_matches":len(set(refs)),"network_matches":len(hits),"reason":"Active network evidence" if hits else "No active network affiliation verified"}
def source_batch(c,kind,limit,base=None,payer=None):
    if limit<=0 or limit>1000:raise ValueError("Batch limit must be 1..1000")
    if kind=="payer" and (not base or not payer):raise ValueError("Official payer base and payer name required")
    label="npd" if kind=="npd" else "payer:"+base
    rows=c.execute("SELECT a.id, min(substr(k.key,5)) AS npi FROM accounts a JOIN aliases k ON k.account_id=a.id AND k.key LIKE 'npi:%' LEFT JOIN checks z ON z.account_id=a.id AND z.kind=? LEFT JOIN exports ex ON ex.account_id=a.id WHERE a.active=1 AND ex.account_id IS NULL AND (z.checked IS NULL OR z.checked<datetime('now','-30 days')) GROUP BY a.id ORDER BY a.id LIMIT ?",(label,limit)).fetchall()
    done=0;matches=0;errors=[];stop=""
    for row in rows:
        try:
            result=get_npd(c,row["npi"]) if kind=="npd" else payer_check(c,row["npi"],base,payer)["matched"]
            c.execute("INSERT OR REPLACE INTO checks VALUES(?,?,?,?)",(row["id"],label,now(),"matched" if result else "no_match"))
            c.commit();done+=1;matches+=int(result)
        except Exception as exc:
            errors.append(str(exc)[:250])
            if "Rate limited" in str(exc) or (isinstance(exc,ue.HTTPError) and exc.code in (401,403,429)):stop="Provider access/rate limit; stopped";break
            if len(errors)>=3:stop="Three source errors; stopped";break
    return {"requested":limit,"checked":done,"matched":matches,"errors":errors,"stopped":stop}
def import_reviewed(c,path,specialty="aba"):
    n=0
    with open(path,encoding="utf-8-sig",newline="") as f:
        for r in csv.DictReader(f):
            name=r.get("Provider") or r.get("name","");site=r.get("Website") or r.get("website","")
            src=r.get("Discovery source") or r.get("source","")
            if not name or not domain(site) or not url_ok(src):continue
            m=re.search(r"(?:number=)(\d{10})",src)
            aid=account(c,dict(name=name,website=site,states=r.get("State(s)",r.get("states","")),specialties=r.get("specialties",specialty),source=src,npi=m.group(1) if m else "",parent_id=r.get("parent_id",""),phone=r.get("Public business telephone",r.get("phone","")),phone_source=r.get("Phone source",r.get("phone_source","")),discovery="Reviewed source record",checked=r.get("Checked date")))
            if not aid:continue
            detail=r.get("Signal evidence",r.get("fit_evidence",""));ev=r.get("Signal source",r.get("fit_source",""))
            add_evidence(c,aid,"fit_reviewed",detail,ev,r.get("Checked date"))
            # Previously reviewed signal is not an assertion of present vacancy.
            if "hiring" in r.get("Signal","").lower():add_evidence(c,aid,"hiring_reported",detail,ev,r.get("Checked date"))
            an=r.get("Primary contact","");title=r.get("Primary title","");e=r.get("Primary work email","");es=r.get("Email status","")
            if an and title:
                status={"treg independently verified valid":"valid","treg getleads valid":"provider_valid","treg provider reports valid; independent treg check pending":"provider_valid","treg provider reports valid; independent check pending":"provider_valid"}.get(es.strip().lower(),"unverified")
                if "catch_all" in es.lower() or "catchall" in es.lower():status="catch_all"
                if "current role unconfirmed" in es.lower() or re.search(r"unconfirmed|needs confirmation|former|NPI authorized official",title,re.I):status="unverified"
                add_contact(c,aid,dict(name=an,title=title,email=e,email_status=status,source=r.get("Email source","") or r.get("Role source / LinkedIn",""),linkedin=r.get("LinkedIn",""),checked=r.get("Checked date") or now()))
            if r.get("Alternate contact"):
                add_contact(c,aid,dict(name=r.get("Alternate contact"),title=r.get("Alternate title",""),email=r.get("Alternate work email (Treg VALID)",""),email_status="provider_valid",source="Prior Treg provider report",linkedin=r.get("Alternate LinkedIn",""),checked=r.get("Checked date") or now()))
            n+=1
    c.commit();return {"imported_reviewed_rows":n}
def add_contact(c,aid,r):
    a=c.execute("SELECT domain FROM accounts WHERE id=?",(aid,)).fetchone()
    if not a:return False
    name=(r.get("name") or "").strip();title=(r.get("title") or "").strip()
    if not name or not ROLE.search(title) or re.search(r"former|needs confirmation|current role unconfirmed",title,re.I):return False
    e=(r.get("email") or "").strip().lower()
    st=r.get("email_status","unverified")
    if not matching_email(e,a[0]):e="";st="unverified"
    if st not in ("valid","provider_valid","unverified","catch_all","invalid"):st="unverified"
    if not e:st="unverified"
    if not r.get("source"):return False
    phone=r.get("phone","") if r.get("phone_type")=="direct_business" and r.get("phone_source") else ""
    source=str(r["source"])+(" | phone: "+str(r["phone_source"]) if phone else "")
    c.execute("INSERT INTO contacts(account_id,name,title,email,email_status,phone,phone_type,source,checked,linkedin) VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(account_id,name,email,source) DO UPDATE SET email_status=excluded.email_status,checked=excluded.checked,title=excluded.title,phone=excluded.phone,phone_type=excluded.phone_type,linkedin=excluded.linkedin",(aid,name,title,e,st,phone,"direct_business" if phone else "",source,r.get("checked") or now(),r.get("linkedin","")))
    return True
def import_accounts(c,path):
    accepted=0;rejected=0
    with open(path,encoding="utf-8-sig",newline="") as f:
        for r in csv.DictReader(f):
            src=r.get("source","");name=r.get("name","");site=r.get("website","")
            if not name or not url_ok(src) or (site and not domain(site)):rejected+=1;continue
            if r.get("account_id"):
                a=c.execute("SELECT * FROM accounts WHERE id=? AND active=1",(r["account_id"],)).fetchone()
                if not a or norm(a["name"])!=norm(name):rejected+=1;continue
                name=a["name"]
            aid=account(c,dict(name=name,website=site,source=src,states=r.get("states",""),specialties=r.get("specialties",""),npi=r.get("npi",""),parent_id=r.get("parent_id",""),discovery=r.get("detail","Reviewed organization source"),checked=r.get("checked") or now()))
            if aid:accepted+=1
            else:rejected+=1
    c.commit();return {"accepted":accepted,"rejected":rejected}
def enrichment_queue(c,output,limit,missing="contacts"):
    if limit<=0:raise ValueError("Positive limit required")
    q="SELECT a.* FROM accounts a LEFT JOIN exports e ON e.account_id=a.id WHERE a.active=1 AND e.account_id IS NULL"
    if missing=="website":q+=" AND a.domain=''"
    else:q+=" AND a.domain<>'' AND NOT EXISTS(SELECT 1 FROM contacts x WHERE x.account_id=a.id AND x.email<>'' AND x.email_status IN ('valid','provider_valid'))"
    q+=" ORDER BY a.id LIMIT ?"
    rows=c.execute(q,(limit,)).fetchall()
    path=Path(output)
    if path.exists():raise FileExistsError("Choose a new output file")
    path.parent.mkdir(parents=True,exist_ok=True)
    fields=["account_id","company","domain","website","states","specialties","preferred_titles"]
    with open(path,"x",newline="",encoding="utf-8-sig") as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        for a in rows:w.writerow(dict(account_id=a["id"],company=safe_cell(a["name"]),domain=a["domain"],website=a["website"],states=a["states"],specialties=a["specialties"],preferred_titles="Director of Revenue Cycle Management; VP Operations; Practice Manager; COO; Owner"))
    return {"queued":len(rows),"output":str(path),"missing":missing}
def import_contacts(c,path):
    n=0;reject=0
    with open(path,encoding="utf-8-sig",newline="") as f:
        for r in csv.DictReader(f):
            aid=r.get("account_id","");d=domain(r.get("domain",""))
            a=c.execute("SELECT id,domain FROM accounts WHERE id=? AND active=1",(aid,)).fetchone() if aid else None
            if not a and not aid and d:a=c.execute("SELECT id,domain FROM accounts WHERE domain=? AND active=1",(d,)).fetchone()
            if not a or (d and a["domain"]!=d) or not add_contact(c,a["id"],r):reject+=1;continue
            n+=1
    c.commit();return {"accepted":n,"rejected":reject}
class TextPage(HTMLParser):
    def __init__(self):super().__init__();self.text=[];self.links=[];self.skip=0
    def handle_starttag(self,t,a):
        if t in ("script","style","noscript"):self.skip+=1
        if t=="a":self.links += [v for k,v in a if k=="href" and v]
    def handle_endtag(self,t):
        if t in ("script","style","noscript") and self.skip:self.skip-=1
    def handle_data(self,d):
        if not self.skip:self.text.append(d)
def html_page(url,host):
    if domain(url)!=host:return None
    # Do not crawl sites with unknown or prohibitive robots policy; no login or bypass.
    p=up.urlsplit(url);ru=p.scheme+"://"+p.netloc+"/robots.txt"
    rp=robots.RobotFileParser(ru)
    try:
        with ur.urlopen(ur.Request(ru,headers={"User-Agent":USER_AGENT}),timeout=10) as response:rp.parse(response.read(200000).decode("utf-8","replace").splitlines())
    except ue.HTTPError as e:
        if e.code==404:rp.parse([])
        else:return None
    except Exception:return None
    if not rp.can_fetch(USER_AGENT,url):return None
    try:
        with ur.urlopen(ur.Request(url,headers={"User-Agent":USER_AGENT}),timeout=15) as response:
            if domain(response.geturl())!=host or "html" not in response.headers.get("Content-Type","").lower():return None
            parser=TextPage();parser.feed(response.read(500000).decode("utf-8","replace"));return parser,response.geturl()
    except Exception:return None
def payer_text(text):
    # Evidence of insurance participation, not pain or buying intent. Require positive wording near payer.
    snippets=[]
    text=" ".join(text.split())
    for m in PAYER.finditer(text):
        frag=text[max(0,m.start()-110):m.end()+110]
        if INSURANCE.search(frag) and not re.search(r"not accept|do not participate|no longer accept|not in.network|out.of.network only",frag,re.I):snippets.append((m.group(),frag))
    return snippets
def qualify_web(c,limit):
    scanned=0; matches=0
    rows=c.execute("SELECT a.* FROM accounts a LEFT JOIN checks k ON k.account_id=a.id AND k.kind='website' WHERE a.active=1 AND a.website<>'' AND (k.checked IS NULL OR k.checked<datetime('now','-30 days')) ORDER BY a.id LIMIT ?",(limit,)).fetchall()
    for a in rows:
        host=a["domain"]; site=a["website"]
        got=html_page(site,host)
        c.execute("INSERT OR REPLACE INTO checks VALUES(?,?,?,?)",(a["id"],"website",now(),"scanned" if got else "unavailable_or_not_permitted"))
        if not got:c.commit();continue
        scanned+=1;p,u=got;links=[u]
        for raw in p.links:
            nxt=up.urljoin(u,raw)
            if domain(nxt)==host and re.search(r"insurance|payment|benefits|careers|jobs",up.urlsplit(nxt).path,re.I) and nxt not in links:links.append(nxt)
            if len(links)>=6:break
        for link in links:
            result=got if link==u else html_page(link,host)
            if not result:continue
            page,actual=result;text=" ".join(page.text)
            for payer,frag in payer_text(text)[:5]:
                add_evidence(c,a["id"],"payer_web_candidate",payer+": "+frag,actual);matches+=1
            # Website careers keyword alone is a watch signal, not proof position open.
            if "career" in actual.lower() or "job" in actual.lower():
                m=JOB.search(text)
                if m:add_evidence(c,a["id"],"hiring_watch","Career page mentions "+m.group()+"; verify active vacancy",actual)
        c.commit()
    return {"sites_scanned":scanned,"payer_mentions":matches}
def import_evidence(c,path):
    n=0;reject=0
    accepted={"fit_reviewed","payer_network","hiring_verified","expansion_verified","website_verified"}
    with open(path,encoding="utf-8-sig",newline="") as f:
        for r in csv.DictReader(f):
            a=c.execute("SELECT id FROM accounts WHERE id=? AND active=1",(r.get("account_id",""),)).fetchone()
            if not a or r.get("kind") not in accepted or not r.get("detail") or not url_ok(r.get("url","")):reject+=1;continue
            add_evidence(c,a[0],r["kind"],r["detail"],r["url"],r.get("checked") or now());n+=1
    c.commit();return {"accepted":n,"rejected":reject}
def job_board(c,aid,platform,slug,fetch=fetch_json):
    if not re.fullmatch(r"[a-zA-Z0-9._-]+",slug):raise ValueError("Invalid public board slug")
    if not c.execute("SELECT 1 FROM accounts WHERE id=? AND active=1",(aid,)).fetchone():raise ValueError("Unknown account")
    if platform=="greenhouse":
        endpoint="https://boards-api.greenhouse.io/v1/boards/"+slug+"/jobs?content=true"
        rows=fetch(endpoint).get("jobs",[])
        data=[(r.get("title",""),r.get("content",""),r.get("absolute_url","")) for r in rows]
    elif platform=="lever":
        endpoint="https://api.lever.co/v0/postings/"+slug+"?mode=json"
        data=[(r.get("text",""),r.get("descriptionPlain",""),r.get("hostedUrl","")) for r in fetch(endpoint)]
    else:raise ValueError("Unsupported board")
    hits=0
    for title,desc,url in data:
        if JOB.search(title+" "+desc) and url_ok(url):add_evidence(c,aid,"hiring_verified","Published board role: "+title,url);hits+=1
    c.commit();return {"published_roles":len(data),"signal_matches":hits}
def fresh(value,days):
    try:
        date=dt.date.fromisoformat(str(value)[:10])
        return -1 <= (dt.datetime.now(dt.timezone.utc).date()-date).days <= days
    except (ValueError,TypeError):return False
def choose_contact(contacts):
    def clean(row):
        x=dict(row)
        if x["email_status"] in ("valid","provider_valid"):
            if not fresh(x["checked"],30):x["email_status"]="stale"
            negatives=[y for y in contacts if y["email"]==x["email"] and y["email_status"] in ("invalid","catch_all") and y["checked"]>=x["checked"]]
            if negatives:x["email_status"]=max(negatives,key=lambda y:y["checked"])["email_status"]
        return x
    cleaned=[clean(x) for x in contacts]
    def priority(x):
        return (int(bool(x["email"] and x["email_status"] in ("valid","provider_valid"))), int(bool(x["email"] and x["email_status"] not in ("invalid","catch_all","stale"))), x["checked"])
    return max(cleaned,key=priority) if cleaned else {}
def export_rows(c,stage,limit,output,preview=False,specialties=None,states=None):
    if limit<=0:raise ValueError("Positive limit required")
    c.execute("BEGIN IMMEDIATE")
    try:
        rows=[]
        for a in c.execute("SELECT a.* FROM accounts a LEFT JOIN exports e ON e.account_id=a.id WHERE a.active=1 AND e.account_id IS NULL ORDER BY a.id").fetchall():
            if not registry_eligible(c,a["id"]):continue
            if specialties and not set(specialties)&set(a["specialties"].split(";")):continue
            if states and not set(states)&state_codes(a["states"]):continue
            ev=c.execute("SELECT * FROM evidence WHERE account_id=? ORDER BY id",(a["id"],)).fetchall()
            kinds={e["kind"] for e in ev}
            fit=any(e["kind"] in ("fit_reviewed","payer_network") and fresh(e["checked"],90) for e in ev)
            signals=[e for e in ev if e["kind"] in ("hiring_verified","expansion_verified","hiring_reported","hiring_watch") and fresh(e["checked"],30)]
            contacts=c.execute("SELECT * FROM contacts WHERE account_id=? ORDER BY CASE email_status WHEN 'valid' THEN 0 WHEN 'provider_valid' THEN 1 ELSE 2 END,id",(a["id"],)).fetchall()
            ct=choose_contact(contacts)
            ready=bool(fit and ct.get("email") and ct.get("email_status") in ("valid","provider_valid"))
            if stage=="fit" and not fit or stage=="contact" and not ready:continue
            if stage=="candidate" and "discovery" not in kinds:continue
            qual="contact_ready" if ready else "fit_reviewed" if fit else "candidate_only"
            score=10*int(fit)+5*int("hiring_verified" in kinds)+4*int("expansion_verified" in kinds)+2*int("hiring_reported" in kinds)+3*int(ready)
            if not ev:continue
            rows.append((score,dict(account_id=a["id"],company=a["name"],states=a["states"],specialties=a["specialties"],website=a["website"],qualification=qual,fit_evidence=" | ".join(e["detail"] for e in ev if e["kind"] in ("fit_reviewed","payer_network"))[:2000],fit_sources=" | ".join(dict.fromkeys(e["url"] for e in ev if e["kind"] in ("fit_reviewed","payer_network"))),signal=" | ".join(e["kind"]+": "+e["detail"] for e in signals)[:1500],signal_sources=" | ".join(dict.fromkeys(e["url"] for e in signals)),discovery_sources=" | ".join(dict.fromkeys(e["url"] for e in ev if e["kind"]=="discovery")),contact_name=ct.get("name",""),contact_title=ct.get("title",""),work_email=ct.get("email",""),email_status=ct.get("email_status",""),contact_source=ct.get("source",""),linkedin=ct.get("linkedin",""),direct_business_phone=ct.get("phone",""),public_business_phone=a["phone"],public_phone_type="General / not confirmed direct" if a["phone"] else "",public_phone_source=a["phone_source"],contact_checked=ct.get("checked",""),evidence_checked=max(e["checked"] for e in ev))))
        rows=[r for _,r in sorted(rows,key=lambda item:(-item[0],item[1]["account_id"]))[:limit]]
        path=Path(output);path.parent.mkdir(parents=True,exist_ok=True)
        if path.exists():raise FileExistsError("Output already exists; choose a new filename")
        if not rows:c.rollback();return {"exported":0,"requested":limit,"shortfall":limit,"stage":stage,"preview":preview}
        fd,temp=tempfile.mkstemp(dir=str(path.parent),prefix=".solum-",suffix=".csv")
        try:
            with os.fdopen(fd,"w",newline="",encoding="utf-8-sig") as f:
                w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows({k:safe_cell(v) for k,v in r.items()} for r in rows)
            os.replace(temp,path)
            if not preview:
                c.executemany("INSERT INTO exports VALUES(?,?,?)",[(r["account_id"],str(path),now()) for r in rows])
            c.commit()
        except BaseException:
            if os.path.exists(temp):os.unlink(temp)
            if path.exists():path.unlink()
            raise
        return {"exported":len(rows),"requested":limit,"shortfall":limit-len(rows),"stage":stage,"preview":preview,"output":str(path),"contact_ready":sum(r["qualification"]=="contact_ready" for r in rows),"fit_reviewed":sum(r["qualification"]!="candidate_only" for r in rows)}
    except BaseException:c.rollback();raise
def stats(c):
    return {"accounts":c.execute("SELECT count(*) FROM accounts WHERE active=1").fetchone()[0],"quarantined":c.execute("SELECT count(*) FROM accounts WHERE active=0").fetchone()[0],"exported":c.execute("SELECT count(*) FROM exports").fetchone()[0],"named_valid_work_email_accounts":c.execute("SELECT count(DISTINCT account_id) FROM contacts WHERE email<>'' AND email_status IN ('valid','provider_valid')").fetchone()[0],"verified_fit_accounts":c.execute("SELECT count(DISTINCT account_id) FROM evidence WHERE kind IN ('fit_reviewed','payer_network')").fetchone()[0],"issues":c.execute("SELECT count(*) FROM issues").fetchone()[0]}
def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--db",default="solum.sqlite");sub=p.add_subparsers(dest="cmd",required=True)
    s=sub.add_parser("discover");s.add_argument("--states",nargs="+",choices=STATES,required=True);s.add_argument("--specialties",nargs="+",choices=SPECIALTIES,required=True);s.add_argument("--max-records",type=int,default=500);s.add_argument("--refresh",action="store_true")
    s=sub.add_parser("apply-deactivations");s.add_argument("path")
    s=sub.add_parser("import-bulk");s.add_argument("path");s.add_argument("--states",nargs="+",choices=STATES,default=STATES);s.add_argument("--specialties",nargs="+",choices=SPECIALTIES,default=list(SPECIALTIES))
    s=sub.add_parser("import-reviewed");s.add_argument("path");s.add_argument("--specialty",choices=SPECIALTIES,default="aba")
    s=sub.add_parser("import-accounts");s.add_argument("path")
    s=sub.add_parser("import-contacts");s.add_argument("path")
    s=sub.add_parser("queue");s.add_argument("--output",required=True);s.add_argument("--limit",type=int,default=100);s.add_argument("--missing",choices=["contacts","website"],default="contacts")
    s=sub.add_parser("import-evidence");s.add_argument("path")
    s=sub.add_parser("npd-match");s.add_argument("npi",nargs="+")
    s=sub.add_parser("payer-check");s.add_argument("npi");s.add_argument("--base",required=True);s.add_argument("--payer",required=True)
    s=sub.add_parser("source-batch");s.add_argument("kind",choices=["npd","payer"]);s.add_argument("--limit",type=int,default=25);s.add_argument("--base");s.add_argument("--payer")
    s=sub.add_parser("qualify-web");s.add_argument("--limit",type=int,default=25)
    s=sub.add_parser("job-board");s.add_argument("account_id",type=int);s.add_argument("platform",choices=["greenhouse","lever"]);s.add_argument("slug")
    s=sub.add_parser("export");s.add_argument("--stage",choices=["candidate","fit","contact"],default="fit");s.add_argument("--limit",type=int,default=100);s.add_argument("--output",required=True);s.add_argument("--preview",action="store_true");s.add_argument("--states",nargs="+",choices=STATES);s.add_argument("--specialties",nargs="+",choices=SPECIALTIES)
    sub.add_parser("stats")
    a=p.parse_args(argv);c=open_db(a.db)
    try:
        if a.cmd=="discover":
            if a.max_records<=0:raise ValueError("Use a positive bounded --max-records")
            result=discover(c,a.states,a.specialties,a.max_records,refresh=a.refresh)
        elif a.cmd=="import-bulk":result=import_bulk(c,a.path,a.states,a.specialties)
        elif a.cmd=="apply-deactivations":result=apply_deactivations(c,a.path)
        elif a.cmd=="import-reviewed":result=import_reviewed(c,a.path,a.specialty)
        elif a.cmd=="import-accounts":result=import_accounts(c,a.path)
        elif a.cmd=="queue":result=enrichment_queue(c,a.output,a.limit,a.missing)
        elif a.cmd=="import-contacts":result=import_contacts(c,a.path)
        elif a.cmd=="import-evidence":result=import_evidence(c,a.path)
        elif a.cmd=="npd-match":result={"matched":sum(get_npd(c,n) for n in a.npi),"requested":len(a.npi)}
        elif a.cmd=="payer-check":result=payer_check(c,a.npi,a.base,a.payer)
        elif a.cmd=="source-batch":result=source_batch(c,a.kind,a.limit,a.base,a.payer)
        elif a.cmd=="qualify-web":result=qualify_web(c,a.limit)
        elif a.cmd=="job-board":result=job_board(c,a.account_id,a.platform,a.slug)
        elif a.cmd=="export":result=export_rows(c,a.stage,a.limit,a.output,a.preview,a.specialties,a.states)
        else:result=stats(c)
        print(json.dumps(result,indent=2));return 0
    except Exception as e:
        c.rollback();print(json.dumps({"error":str(e)},indent=2),file=sys.stderr);return 1
    finally:c.close()
if __name__=="__main__":sys.exit(main())
