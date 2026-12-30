#!/usr/bin/env python3
"""Normalize approved provider CSV or JSON responses to one contact contract.
This tool performs no network calls and doesn't retain the provider's raw records.
"""
import argparse,csv,json,sys,os,tempfile,re
from pathlib import Path
FIELDS=["account_id","domain","name","title","email","email_status","phone","phone_type","phone_source","source","checked","linkedin"]
def getpath(obj,path):
    cur=obj
    for part in path.split("."):
        if isinstance(cur,dict):cur=cur.get(part)
        elif isinstance(cur,list) and part.isdigit() and int(part)<len(cur):cur=cur[int(part)]
        else:return None
    return cur
def normalize(input_path,mapping,output,fmt="csv",rows_path=""):
    from engine import domain,matching_email
    columns=mapping.get("columns",{});defaults=mapping.get("defaults",{})
    states={str(k).lower():v for k,v in mapping.get("status_map",{}).items()}
    phones={str(k).lower():v for k,v in mapping.get("phone_type_map",{}).items()}
    dest=Path(output)
    if dest.exists():raise FileExistsError("Choose a new output filename")
    dest.parent.mkdir(parents=True,exist_ok=True)
    with open(input_path,newline="",encoding="utf-8-sig") as fi:
        if fmt=="csv":
            reader=csv.DictReader(fi);get=lambda row,key:row.get(key)
            missing=set(v for v in columns.values() if isinstance(v,str))-(set(reader.fieldnames or []))
            if missing:raise ValueError("Missing mapped headers: "+", ".join(sorted(missing)))
        else:
            raw=json.load(fi);reader=getpath(raw,rows_path) if rows_path else raw
            if not isinstance(reader,list):raise ValueError("JSON rows path must select an array")
            get=getpath
        fd,tmp=tempfile.mkstemp(prefix=".provider-",suffix=".csv",dir=str(dest.parent))
        try:
            with os.fdopen(fd,"w",newline="",encoding="utf-8-sig") as fo:
                writer=csv.DictWriter(fo,fieldnames=FIELDS);writer.writeheader();count=0
                for raw in reader:
                    if not isinstance(raw,dict):raise ValueError("Provider returned non-object row")
                    r={}
                    for k in FIELDS:
                        val=columns.get(k)
                        item=get(raw,val) if val else defaults.get(k,"")
                        r[k]=str(item or "").strip() if not isinstance(item,(dict,list)) else ""
                    if not r["name"] and columns.get("first_name"):
                        r["name"]=" ".join([str(get(raw,columns["first_name"]) or ""),str(get(raw,columns.get("last_name","")) or "")]).strip()
                    r["email_status"]=states.get(r["email_status"].lower(),"unverified")
                    # If a domain is known, never propagate an unrelated personal/generic email.
                    if r["email"] and r["domain"] and not matching_email(r["email"],domain(r["domain"])):
                        r["email"]="";r["email_status"]="unverified"
                    if r["email"].split("@")[-1].lower() in ("gmail.com","yahoo.com","hotmail.com","outlook.com","icloud.com","aol.com","proton.me"):
                        r["email"]="";r["email_status"]="unverified"
                    r["phone_type"]=phones.get(r["phone_type"].lower(),"")
                    if r["phone_type"]!="direct_business" or not r["phone_source"]:r["phone"]=r["phone_type"]=r["phone_source"]=""
                    writer.writerow(r);count+=1
            os.replace(tmp,dest);return count
        except BaseException:
            if os.path.exists(tmp):os.unlink(tmp)
            raise
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--input",required=True);p.add_argument("--mapping",required=True);p.add_argument("--output",required=True);p.add_argument("--format",choices=["csv","json"],default="csv");p.add_argument("--rows-path",default="");a=p.parse_args()
    try:
        print(json.dumps({"normalized":normalize(a.input,json.loads(Path(a.mapping).read_text()),a.output,a.format,a.rows_path)}));return 0
    except Exception as exc:print(json.dumps({"error":str(exc)}),file=sys.stderr);return 1
if __name__=="__main__":sys.exit(main())
