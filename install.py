#!/usr/bin/env python3
"""Offline installer for Solum Prospect Engine. Run once from the extracted skill folder."""
from __future__ import annotations
import argparse, json, os, re, shutil, sys, tempfile, uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/"scripts"))
import workspace as ws
SKILL="solum-prospect-engine"
VERSION=ws.VERSION
INCLUDED=("SKILL.md","README.md","VALIDATION.md","install.py","agents","references","scripts","tests","benchmarks")
def skill_parent(codex_home=None,destination=None,agent="codex",claude_home=None):
    if destination:return Path(destination).expanduser().resolve()
    if agent=="claude":return (Path(claude_home or os.environ.get("CLAUDE_CONFIG_DIR") or Path.home()/".claude").expanduser()/"skills").resolve()
    return (Path(codex_home or os.environ.get("CODEX_HOME") or Path.home()/".codex").expanduser()/"skills").resolve()

def verify_skill(path,require_workspace=True):
    text=(path/"SKILL.md").read_text(encoding="utf-8")
    if not re.search(r"(?m)^name:\s*solum-prospect-engine\s*$",text):raise ValueError("Folder is not the Solum prospecting skill")
    required=["scripts/prospects.py","scripts/engine.py"]
    if require_workspace:required.append("scripts/workspace.py")
    for f in required:
        if not (path/f).is_file():raise ValueError("Incomplete skill package: "+f)

def copy_package(source,stage):
    def ignored(directory,names):
        return [n for n in names if n.startswith(".") or n=="__pycache__" or n.endswith((".pyc",".sqlite",".sqlite3",".db",".csv",".xlsx",".zip",".pem",".key")) or (Path(directory)/n).is_symlink()]
    for name in INCLUDED:
        path=source/name
        if path.is_symlink():raise ValueError("Unexpected symbolic link in package")
        if path.is_dir():shutil.copytree(path,stage/name,ignore=ignored)
        elif path.is_file():shutil.copy2(path,stage/name)
        else:raise ValueError("Missing package file: "+name)

def install(codex_home=None,destination=None,workspace=None,provider=None,provider_name=None,database=None,agent="codex",claude_home=None):
    ws.require_python();verify_skill(ROOT)
    parent=skill_parent(codex_home,destination,agent,claude_home);target=parent/SKILL
    parent.mkdir(parents=True,exist_ok=True)
    work=Path(workspace or ws.default_workspace()).expanduser().resolve()
    if work==target or target in work.parents:raise ValueError("Private data workspace must be outside the skill installation")
    if target.is_symlink():raise ValueError("Refuse to replace a symbolic-link skill folder")
    if database is not None:
        db=Path(database).expanduser().resolve()
        if db==target or target in db.parents:raise ValueError("Database must be outside the skill installation")
    if target.exists():verify_skill(target,require_workspace=False)
    existing=ws.load(work)
    if existing:
        old_db=Path(existing["database"]).expanduser().resolve()
        if old_db==target or target in old_db.parents:raise ValueError("Configured database must be outside the skill installation")
    # Initialize stable private data directory; future installs reuse it. No network or paid calls.
    info=ws.setup(work,provider,provider_name,database)
    existing_db=Path(info["database"]).resolve()
    if existing_db==target or target in existing_db.parents:raise ValueError("Configured database must be outside the skill installation")
    if ROOT==target.resolve():return dict(info,installed_skill=str(target),installation="already installed",backup=None)
    # Copy and verify the staged package before moving anything.
    backup=None
    with tempfile.TemporaryDirectory(prefix=".solum-install-",dir=parent) as temp:
        stage=Path(temp)/SKILL;stage.mkdir()
        copy_package(ROOT,stage);verify_skill(stage)
        if target.exists():
            # Only replace our own verified skill; never delete the prior version or its data.
            backup=work/"backups"/("skill-"+uuid.uuid4().hex[:12])
            shutil.copytree(target,backup,symlinks=True)
            previous=Path(temp)/"previous"
            os.replace(target,previous)
            try:os.replace(stage,target)
            except BaseException:
                os.replace(previous,target);raise
        else:os.replace(stage,target)
    return dict(info,installed_skill=str(target),installation="installed",backup=str(backup) if backup else None)

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--agent",choices=("codex","claude","both"),default="codex",help="Target assistant (default: codex)")
    p.add_argument("--claude-home",type=Path,help="Custom Claude Code configuration directory")
    p.add_argument("--codex-home",type=Path);p.add_argument("--destination",type=Path,help="Skill parent folder, optional")
    p.add_argument("--workspace",type=Path);p.add_argument("--provider",choices=ws.PROVIDERS);p.add_argument("--provider-name");p.add_argument("--database",type=Path)
    a=p.parse_args(argv)
    try:
        agents=("codex","claude") if a.agent=="both" else (a.agent,)
        if a.agent=="both" and a.destination:raise ValueError("--destination is only supported for a single assistant")
        targets=[skill_parent(a.codex_home,a.destination,x,a.claude_home)/SKILL for x in agents]
        work=Path(a.workspace or ws.default_workspace()).expanduser().resolve()
        if len(set(targets))!=len(targets):raise ValueError("Assistant installation paths must be distinct")
        for target in targets:
            if work==target or target in work.parents:raise ValueError("Private data workspace must be outside all skill installations")
            if target.is_symlink():raise ValueError("Refuse to replace a symbolic-link skill folder")
            if target.exists():verify_skill(target,require_workspace=False)
            for db in (a.database, (ws.load(work) or {}).get("database")):
                if db:
                    dbpath=Path(db).expanduser().resolve()
                    if dbpath==target or target in dbpath.parents:raise ValueError("Database must be outside all skill installations")
        results={x:install(a.codex_home,a.destination,a.workspace,a.provider,a.provider_name,a.database,x,a.claude_home) for x in agents}
        r=results[agents[0]] if len(agents)==1 else dict(results[agents[0]],installed_skills={x:results[x]["installed_skill"] for x in agents},installations=results)
        print(json.dumps(r,indent=2))
        if "codex" in agents:print("Codex: restart if needed, then ask: Use solum-prospect-engine to find 10 ABA practices in Arizona.",file=sys.stderr)
        if "claude" in agents:print("Claude Code: restart if needed, then type: /solum-prospect-engine Find 10 ABA practices in Arizona.",file=sys.stderr)
        return 0
    except (ValueError,RuntimeError,OSError,ws.sqlite3.Error) as e:
        print(json.dumps({"error":str(e)}),file=sys.stderr);return 1
if __name__=="__main__":sys.exit(main())
