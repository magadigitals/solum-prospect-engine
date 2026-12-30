#!/usr/bin/env python3
"""Optional Treg free-only contact adapter; no credentials stored, no paid route fallback."""
import argparse,csv,json,subprocess,sys
from pathlib import Path
from engine import domain,matching_email,ROLE,now
from provider_bridge import FIELDS
TOOL="getleadsio.people.colleagues:free"
TITLES=["Director of Revenue Cycle Management","Revenue Cycle Manager","VP Operations","Director of Operations","Chief Operating Officer","Owner","Practice Manager","CEO"]
def parse_response(response,account):
    result=response.get("result",response)
    if not isinstance(result,dict):raise ValueError("Unexpected Treg response")
    meta=response.get("_treg",{}) or {};inner=result.get("_treg",{}) or {}
    charge=meta.get("charged_micro",inner.get("charged_micro",response.get("charged_micro")))
    if charge not in (None,0,"0"):raise RuntimeError("Unexpected nonzero Treg charge; stopped")
    status=response.get("status_code",response.get("http_status",result.get("status_code",0)))
    if str(status)=="429" or "free calls for this hour" in str(response).lower() or "no free" in str(response).lower():raise RuntimeError("Treg free allowance unavailable; stopped")
    raw=result.get("output",result)
    if not isinstance(raw,dict):return []
    contacts=raw.get("contacts",result.get("contacts",[]))
    if not isinstance(contacts,list):return []
    out=[]
    for item in contacts:
        email=str(item.get("work_email") or "").lower().strip()
        title=str(item.get("current_title") or "").strip()
        name=str(item.get("full_name") or "").strip()
        if not name or not ROLE.search(title) or not matching_email(email,account["domain"]):continue
        status="provider_valid" if str(item.get("email_status","")).upper()=="VALID" else "unverified"
        out.append(dict(account_id=account["account_id"],domain=account["domain"],name=name,title=title,email=email,email_status=status,source="Treg / GetLeads free colleagues provider",checked=now(),linkedin=item.get("linkedin_url") or ""))
    return out
def run(queue,output,max_calls,runner=subprocess.run):
    count=0;calls=0;stop=""
    with open(queue,newline="",encoding="utf-8-sig") as f,open(output,"x",newline="",encoding="utf-8-sig") as o:
        w=csv.DictWriter(o,fieldnames=FIELDS);w.writeheader()
        for a in csv.DictReader(f):
            if calls>=max_calls:break
            if not domain(a.get("domain")):continue
            data={"email_domain":a["domain"],"job_titles":TITLES[:6],"limit_per_item":5,"offset":0}
            try:
                calls+=1
                proc=runner(["treg","--json","call",TOOL,"--method","POST","--data",json.dumps(data)],capture_output=True,text=True,timeout=45)
                if proc.returncode:raise RuntimeError("Treg free route unsuccessful; stopped (inspect status manually)")
                records=parse_response(json.loads(proc.stdout),a)
                w.writerows(records);count+=len(records);o.flush()
            except (RuntimeError,ValueError,subprocess.TimeoutExpired,FileNotFoundError) as exc:stop=str(exc);break
    return {"calls":calls,"contacts":count,"stopped":stop,"provider":TOOL}
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--queue",required=True);p.add_argument("--output",required=True);p.add_argument("--max-calls",type=int,required=True);a=p.parse_args()
    if not 1<=a.max_calls<=100:p.error("Use a bounded call count between 1 and 100")
    print(json.dumps(run(a.queue,a.output,a.max_calls),indent=2))
if __name__=="__main__":main()
