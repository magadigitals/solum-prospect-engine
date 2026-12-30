#!/usr/bin/env python3
"""One-time, offline workspace setup and collision-free prospecting batch paths."""
from __future__ import annotations
import argparse, datetime as dt, json, os, re, shutil, sqlite3, sys, tempfile, uuid
from pathlib import Path
VERSION="0.5.2"
PROVIDERS=("auto","apollo","prospeo","connected","treg","manual")

def default_workspace():
    return Path(os.environ.get("SOLUM_WORKSPACE") or Path.home()/".solum-prospect-engine").expanduser().resolve()

def detect():
    # Presence only. Never print credentials or contact a provider merely to test access.
    return {"apollo_env_configured":bool(os.environ.get("APOLLO_API_KEY")),
            "prospeo_env_configured":bool(os.environ.get("PROSPEO_API_KEY")),
            "treg_cli_detected":bool(shutil.which("treg")),
            "local_codex_detected":bool(shutil.which("codex")),
            "local_claude_detected":bool(shutil.which("claude"))}

def require_python():
    if sys.version_info<(3,9):raise RuntimeError("Python 3.9 or newer is required. Ask your coding assistant to locate an installed compatible Python.")
    return ".".join(map(str,sys.version_info[:3]))

def load(root):
    path=root/"settings.json"
    if not path.exists():return None
    data=json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data,dict) or data.get("schema")!=1 or data.get("provider") not in PROVIDERS or not isinstance(data.get("database"),str) or not data["database"]:
        raise ValueError("Invalid workspace settings; preserve them and review before changing.")
    if not isinstance(data.get("provider_name",""),str):raise ValueError("Invalid provider name")
    return data

def atomic_settings(path,data):
    fd,name=tempfile.mkstemp(prefix=".settings-",dir=path.parent)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as f:
            json.dump(data,f,indent=2);f.write("\n");f.flush()
        os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)

def setup(root=None, provider=None, provider_name=None, database=None):
    require_python();root=Path(root or default_workspace()).expanduser().resolve()
    skill=Path(__file__).resolve().parents[1]
    if root==skill or skill in root.parents:raise ValueError("Private prospecting workspace must be outside the skill folder")
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    old=load(root)
    if old and not Path(old["database"]).is_file():raise ValueError("Configured prospect database is missing; restore it or initialize a separate workspace to preserve deduplication history")
    data=old or {"schema":1,"provider":"auto","provider_name":"","database":str(root/"prospects.sqlite")}
    data=dict(data)
    if provider is not None:
        if provider not in PROVIDERS:raise ValueError("Unsupported provider preference")
        data["provider"]=provider
        if provider!="connected":data["provider_name"]=""
    if provider_name is not None:
        if data["provider"]!="connected" or not provider_name.strip() or len(provider_name)>80 or not re.fullmatch(r"[A-Za-z0-9_. +&()/:-]+",provider_name):raise ValueError("Use a short provider name for an existing connector, not a credential")
        data["provider_name"]=provider_name.strip()
    if database is not None:
        target=Path(database).expanduser().resolve()
        if old and str(target)!=old["database"] and Path(old["database"]).exists():raise ValueError("Existing workspace already has a database; choose a separate workspace instead of silently replacing it")
        data["database"]=str(target)
    dbpath=Path(data["database"]).expanduser().resolve()
    if dbpath==skill or skill in dbpath.parents:raise ValueError("Private database must be outside the skill folder")
    dbpath.parent.mkdir(parents=True,exist_ok=True)
    # Create/migrate only the prospect database through the same production entry point.
    import prospects
    db=prospects.db(dbpath);db.close()
    for folder in ("runs","backups"):(root/folder).mkdir(mode=0o700,exist_ok=True)
    if old!=data:atomic_settings(root/"settings.json",data)
    return status(root)

def status(root=None):
    require_python();root=Path(root or default_workspace()).expanduser().resolve()
    data=load(root)
    d=detect()
    return {"skill_version":VERSION,"python":require_python(),"sqlite":sqlite3.sqlite_version,
            "workspace":str(root),"configured":data is not None,"database_exists":Path(data["database"]).is_file() if data else False,
            "database":data["database"] if data else str(root/"prospects.sqlite"),
            "provider_preference":data["provider"] if data else "auto",
            "connected_provider_name":data.get("provider_name","") if data else "",
            "local_provider_detection":d,
            "note":"Presence is not authentication or credit authorization. Discover connected apps in the agent separately. No network calls or paid enrichment during setup."}

def batch(root=None,label="prospects"):
    root=Path(root or default_workspace()).expanduser().resolve();info=setup(root)
    label=re.sub(r"[^a-zA-Z0-9]+","-",label).strip("-").lower()[:45] or "prospects"
    stamp=dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
    run=root/"runs"/f"{stamp}-{label}-{uuid.uuid4().hex[:10]}"
    run.mkdir(mode=0o700)
    return dict(info,run_dir=str(run),research_queue=str(run/"research.csv"),research_jsonl=str(run/"reviewed-research.jsonl"),
                contacts_queue=str(run/"buying-group.csv"),contacts_csv=str(run/"contacts.csv"),output_csv=str(run/"prospects.csv"))

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--workspace",type=Path)
    s=p.add_subparsers(dest="command",required=True)
    a=s.add_parser("init");a.add_argument("--provider",choices=PROVIDERS);a.add_argument("--provider-name");a.add_argument("--database",type=Path)
    s.add_parser("status")
    a=s.add_parser("batch");a.add_argument("--label",default="prospects")
    args=p.parse_args(argv)
    try:
        if args.command=="init":r=setup(args.workspace,args.provider,args.provider_name,args.database)
        elif args.command=="batch":r=batch(args.workspace,args.label)
        else:r=status(args.workspace)
        print(json.dumps(r,indent=2));return 0
    except (ValueError,RuntimeError,OSError,sqlite3.Error,json.JSONDecodeError) as exc:
        print(json.dumps({"error":str(exc)}),file=sys.stderr);return 1
if __name__=="__main__":sys.exit(main())
