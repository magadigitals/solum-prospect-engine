import json,os,sqlite3,subprocess,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
class CrossAgentTests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.root=Path(self.t.name).resolve()
        self.codex=self.root/"codex";self.claude=self.root/"claude";self.work=self.root/"workspace"
    def tearDown(self):self.t.cleanup()
    def run_install(self,*args,env=None,success=True):
        p=subprocess.run([sys.executable,str(ROOT/"install.py"),"--workspace",str(self.work),*args],capture_output=True,text=True,env=env)
        if not success:self.assertNotEqual(p.returncode,0);return p
        self.assertEqual(p.returncode,0,p.stderr);return json.loads(p.stdout)
    def test_claude_personal_install(self):
        r=self.run_install("--agent","claude","--claude-home",str(self.claude))
        self.assertEqual(Path(r["installed_skill"]),self.claude/"skills/solum-prospect-engine")
        self.assertTrue((Path(r["installed_skill"])/"SKILL.md").is_file())
        self.assertTrue(Path(r["database"]).exists());self.assertFalse(self.codex.exists())
    def test_claude_config_dir_environment(self):
        r=self.run_install("--agent","claude",env=dict(os.environ,CLAUDE_CONFIG_DIR=str(self.claude)))
        self.assertEqual(Path(r["installed_skill"]),self.claude/"skills/solum-prospect-engine")
    def test_both_use_same_data_and_identical_engine(self):
        r=self.run_install("--agent","both","--codex-home",str(self.codex),"--claude-home",str(self.claude),"--provider","connected","--provider-name","Clay")
        c=Path(r["installed_skills"]["codex"]);a=Path(r["installed_skills"]["claude"])
        self.assertEqual((c/"SKILL.md").read_bytes(),(a/"SKILL.md").read_bytes())
        self.assertEqual((c/"scripts/prospects.py").read_bytes(),(a/"scripts/prospects.py").read_bytes())
        for path in (c,a):
            p=subprocess.run([sys.executable,str(path/"scripts/workspace.py"),"--workspace",str(self.work),"batch"],capture_output=True,text=True)
            self.assertEqual(p.returncode,0,p.stderr);state=json.loads(p.stdout)
            self.assertEqual(state["database"],r["database"]);self.assertEqual(state["provider_preference"],"connected")
        with sqlite3.connect(r["database"]) as db:self.assertEqual(db.execute("SELECT count(*) FROM enrich_runs").fetchone()[0],0)
    def test_claude_export_then_codex_excludes_same_account(self):
        r=self.run_install("--agent","both","--codex-home",str(self.codex),"--claude-home",str(self.claude))
        sys.path.insert(0,str(ROOT/"scripts"))
        import prospects as p,engine as e
        db=p.db(r["database"]);d=p.today()
        aid=e.account(db,dict(name="Fixture PT",website="https://fixture.test",states="AZ",specialties="pt",source="https://fixture.test"))
        e.add_evidence(db,aid,"fit_reviewed","Accepts Aetna and Cigna","https://fixture.test/insurance",d)
        p.put_fact(db,aid,dict(field="location_count",value=2,excerpt="Two clinics",url="https://fixture.test/locations",checked=d))
        db.execute("INSERT INTO role_reviews VALUES(?,?,?,?,?,?)",(aid,"samops","Sam Ops","COO","https://fixture.test/team",d))
        e.add_contact(db,aid,dict(name="Sam Ops",title="COO",email="sam@fixture.test",email_status="valid",source="synthetic",checked=d))
        db.commit();db.close()
        def run(agent):
            dest=Path(r["installed_skills"][agent])
            out=self.root/(agent+".csv")
            result=subprocess.run([sys.executable,str(dest/"scripts/prospects.py"),"--db",r["database"],"export","--count","1","--output",str(out)],capture_output=True,text=True)
            self.assertEqual(result.returncode,0 if agent=="claude" else 2,result.stderr)
            return json.loads(result.stdout)["exported_accounts"]
        self.assertEqual(run("claude"),1)
        self.assertEqual(run("codex"),0)
    def test_claude_upgrade_preserves_existing_data(self):
        args=("--agent","claude","--claude-home",str(self.claude))
        r=self.run_install(*args,"--provider","manual")
        with sqlite3.connect(r["database"]) as db:db.execute("INSERT INTO issues(detail,created) VALUES('fixture','now')")
        r2=self.run_install(*args)
        self.assertEqual(r2["provider_preference"],"manual");self.assertTrue(Path(r2["backup"]).is_dir())
        with sqlite3.connect(r2["database"]) as db:self.assertEqual(db.execute("SELECT detail FROM issues").fetchone()[0],"fixture")
    def test_both_preflight_rejects_unrelated_claude_skill(self):
        target=self.claude/"skills/solum-prospect-engine";target.mkdir(parents=True);(target/"SKILL.md").write_text("name: unrelated")
        self.run_install("--agent","both","--codex-home",str(self.codex),"--claude-home",str(self.claude),success=False)
        self.assertFalse(self.codex.exists());self.assertFalse(self.work.exists());self.assertEqual((target/"SKILL.md").read_text(),"name: unrelated")
    def test_both_rejects_ambiguous_destination(self):
        self.run_install("--agent","both","--destination",str(self.root/"skills"),success=False)
        self.assertFalse(self.work.exists())
if __name__=="__main__":unittest.main()
