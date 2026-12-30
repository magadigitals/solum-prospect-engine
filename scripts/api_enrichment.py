#!/usr/bin/env python3
"""Optional provider-specific native email enrichment for verified company domains.
No calls unless an explicit credential and positive authorized credit budget are supplied.
Phone/mobile enrichment is not requested; generic/ambiguous numbers are never treated as direct business dials.
"""
import json,os,urllib.request as req,urllib.error as err,urllib.parse as up,re
import engine as e
TITLES=["revenue cycle","billing manager","operations director","director of operations","VP operations","chief operating officer","chief financial officer","finance director","practice manager","owner","chief executive officer","founder","clinic director","patient access","director of intake","admissions director","insurance verification","VP finance","billing director","managing partner","regional director","area director"]
class StopProvider(RuntimeError):pass
def request_parts(url,payload):
    if url.endswith("/mixed_people/api_search"):
        query=[]
        for k,v in payload.items():
            if isinstance(v,list):query.extend((k+"[]",item) for item in v)
            else:query.append((k,str(v)))
        return url+"?"+up.urlencode(query),{}
    if url.endswith("/people/bulk_match"):
        flags={k:str(v).lower() for k,v in payload.items() if k!="details"}
        return url+"?"+up.urlencode(flags),{"details":payload["details"]}
    return url,payload
def http_post(url,payload,headers):
    url,body=request_parts(url,payload)
    request=req.Request(url,data=json.dumps(body).encode(),headers={**headers,"Content-Type":"application/json","Accept":"application/json"},method="POST")
    try:
        with req.urlopen(request,timeout=30) as r:return json.load(r)
    except err.HTTPError as ex:
        if ex.code==400:
            try:
                d=json.loads(ex.read(20000))
                if d.get("error_code")=="NO_RESULTS":return {"error":False,"results":[],"pagination":{"total_page":0},"free":True}
            except Exception:pass
        raise StopProvider("Provider HTTP "+str(ex.code)+"; stopped without retry") from ex
    except Exception as ex:raise StopProvider("Provider request interrupted; inspect provider account before retrying") from ex
def chunks(rows,n):
    return [rows[i:i+n] for i in range(0,len(rows),n)]
def title_priority(title):
    t=title.lower()
    if "revenue cycle" in t or "rcm" in t:return 4
    if any(x in t for x in ("operations","operating","billing","practice manager")):return 3
    return 1
def as_record(person,company,account,provider):
    if provider=="prospeo":
        n=person.get("full_name") or ""
        title=person.get("current_job_title") or ""
        em=person.get("email") or {};mail=em.get("email") or "";status=em.get("status")
        if not em.get("revealed") or status!="VERIFIED":return None
        d=e.domain(company.get("domain") or company.get("website"))
    else:
        n=person.get("name") or " ".join([person.get("first_name") or "",person.get("last_name") or ""]).strip()
        title=person.get("title") or "";mail=person.get("email") or ""
        if person.get("email_status")!="verified":return None
        d=e.domain(company.get("primary_domain") or company.get("website_url"))
        if person.get("match_confidence") in ("low","none"):return None
    if d!=account["domain"] or not n or not e.ROLE.search(title) or not e.matching_email(mail,d):return None
    return dict(name=n,title=title,email=mail,email_status="provider_valid",source=provider+" API (provider-reported verified)",checked=e.now(),linkedin=person.get("linkedin_url") or "")
def native_enrich(c,provider,accounts,credit_budget,post=http_post,key=None,targets=None):
    if provider not in ("apollo","prospeo"):raise ValueError("Unsupported native provider")
    if not isinstance(credit_budget,int) or credit_budget<1:raise ValueError("Positive approved credit budget required")
    key=key or os.getenv("APOLLO_API_KEY" if provider=="apollo" else "PROSPEO_API_KEY")
    if not key:return {"processed_ids":[],"contacts":0,"credit_reserved_or_spent":0,"stopped":"Missing provider API credential; no calls made"}
    headers={"X-KEY" if provider=="prospeo" else "x-api-key":key}
    charged=0;calls=0;accepted=0;processed=[];stop=""
    def exact(a,p,provider):
        if targets is None:return True
        name=p.get("full_name") if provider=="prospeo" else p.get("name") or " ".join([p.get("first_name") or "",p.get("last_name") or ""])
        return bool(name and e.norm(name)==e.norm(targets.get(a["id"],"")))
    for group in chunks([a for a in accounts if a["domain"]],8 if provider=="prospeo" else 10):
        if charged>=credit_budget:stop="credit budget reached";break
        try:
            by_domain={a["domain"]:a for a in group};by_name={e.norm(a["name"]):a for a in group}
            selected={}
            # Search is free on Apollo and up to one credit per page on Prospeo.
            for page in range(1,4):
                if provider=="prospeo":
                    if charged+1>credit_budget:stop="credit budget reached";break
                    # Reserve worst case before calling; transport failure can still incur a charge.
                    charged+=1;calls+=1
                    d=post("https://api.prospeo.io/search-person",{"page":page,"filters":{"company":{"websites":{"include":list(by_domain)}},"person_job_title":{"include":TITLES,"match_mode":"CONTAINS"}}},headers)
                    if d.get("error"):raise StopProvider("Prospeo search error")
                    rs=d.get("results")
                    if d.get("free") is True or rs==[]:charged-=1
                    if not isinstance(rs,list):raise StopProvider("Unexpected Prospeo search schema")
                    for item in rs:
                        p=item.get("person") or {};company=item.get("company") or {};domain=e.domain(company.get("domain") or company.get("website"));a=by_domain.get(domain)
                        title=p.get("current_job_title") or "";pid=p.get("person_id")
                        if a is None or not pid or not e.ROLE.search(title) or not exact(a,p,provider):continue
                        prev=selected.get(a["id"])
                        if not prev or title_priority(title)>prev[1]:selected[a["id"]]=(pid,title_priority(title),a)
                    pages=(d.get("pagination") or {}).get("total_page",1)
                    if page>=pages or not rs or len(selected)==len(group):break
                else:
                    calls+=1
                    d=post("https://api.apollo.io/api/v1/mixed_people/api_search",{"q_organization_domains_list":list(by_domain),"person_titles":TITLES,"page":page,"per_page":100},headers)
                    rs=d.get("people")
                    if not isinstance(rs,list):raise StopProvider("Unexpected Apollo search schema")
                    for p in rs:
                        company=p.get("organization") or {};domain=e.domain(company.get("primary_domain") or company.get("website_url"));a=by_domain.get(domain) if domain else by_name.get(e.norm(company.get("name") or ""))
                        title=p.get("title") or "";pid=p.get("id")
                        if a is None or not pid or not e.ROLE.search(title) or not exact(a,p,provider):continue
                        prev=selected.get(a["id"])
                        if not prev or title_priority(title)>prev[1]:selected[a["id"]]=(pid,title_priority(title),a)
                    if len(selected)==len(group) or len(rs)<100:break
            # Reserve a maximum of one credit for each email-only request; no waterfall or phone reveal.
            offers=list(selected.values())[:max(0,credit_budget-charged)]
            reserved=len(offers)
            if offers:
                calls+=1;charged+=reserved
                if provider=="prospeo":
                    d=post("https://api.prospeo.io/bulk-enrich-person",{"only_verified_email":True,"enrich_mobile":False,"data":[{"identifier":str(a["id"]),"person_id":pid} for pid,_,a in offers]},headers)
                    if d.get("error"):raise StopProvider("Prospeo enrichment error")
                    actual=d.get("total_cost")
                    if not isinstance(actual,int) or actual<0 or actual>reserved:raise StopProvider("Unexpected provider credit report; stopped")
                    charged-=reserved-actual
                    matched=d.get("matched")
                    if not isinstance(matched,list):raise StopProvider("Unexpected Prospeo enrichment schema")
                    lookup={str(a["id"]):a for _,_,a in offers}
                    for item in matched:
                        a=lookup.get(str(item.get("identifier")))
                        if a is None:continue
                        cobj=item.get("company") or {};person=item.get("person") or {}
                        rec=as_record(person,cobj,a,provider)
                        if rec and exact(a,person,provider) and e.add_contact(c,a["id"],rec):accepted+=1
                else:
                    d=post("https://api.apollo.io/api/v1/people/bulk_match",{"details":[{"id":pid,"domain":a["domain"]} for pid,_,a in offers],"reveal_personal_emails":False,"reveal_phone_number":False,"run_waterfall_email":False,"run_waterfall_phone":False},headers)
                    matched=d.get("matches")
                    if not isinstance(matched,list):raise StopProvider("Unexpected Apollo enrichment schema")
                    lookup={pid:a for pid,_,a in offers}
                    for person in matched:
                        if not isinstance(person,dict):continue
                        a=lookup.get(person.get("id"))
                        if a is None:continue
                        rec=as_record(person,person.get("organization") or {},a,provider)
                        if rec and exact(a,person,provider) and e.add_contact(c,a["id"],rec):accepted+=1
            c.commit()
            # A searched no-result domain is complete; budget-truncated offers remain eligible for a later run.
            offered={a["id"] for _,_,a in offers}
            processed.extend(a["id"] for a in group if (not stop and a["id"] not in selected) or a["id"] in offered)
            if len(offers)<len(selected):stop="credit budget reached";break
        except StopProvider as ex:
            c.commit();stop=str(ex);break
        except Exception as ex:
            c.rollback();stop="Provider response validation failed: "+type(ex).__name__;break
    return {"processed_ids":processed,"contacts":accepted,"calls":calls,"credit_reserved_or_spent":charged,"stopped":stop,"provider":provider}
