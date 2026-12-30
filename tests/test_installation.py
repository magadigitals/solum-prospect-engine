import csv,json,os,sqlite3,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
import workspace as ws

class InstallationTests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory()
        self.root=Path(self.t.name);self.home=self.root/"custom-codex";self.work=self.root/"private workspace"
    def tearDown(self):self.t.cleanup()
    def run_install(self,*extra,env=None):
        proc=subprocess.run([sys.executable,str(ROOT/"install.py"),"--codex-home",str(self.home),"--workspace",str(self.work),*extra],capture_output=True,text=True,env=env)
        self.assertEqual(proc.returncode,0,proc.stderr)
        return json.loads(proc.stdout)
    def test_fresh_install_and_setup(self):
        r=self.run_install()
        dest=self.home/"skills"/"solum-prospect-engine"
        self.assertEqual(Path(r["installed_skill"]),dest.resolve())
        self.assertTrue((dest/"SKILL.md").is_file())
        self.assertTrue((dest/"scripts/workspace.py").is_file())
        self.assertFalse((dest/"prospects.sqlite").exists())
        self.assertTrue(Path(r["database"]).is_file())
        self.assertTrue((self.work/"settings.json").exists())
        self.assertEqual(r["provider_preference"],"auto")
        with sqlite3.connect(r["database"]) as db:
            tables={t[0] for t in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn("prospect_exports",tables)
        self.assertFalse(tables&{"tasks","events","campaign_members"})
    def test_installed_workspace_batches_share_database_no_overwrite(self):
        r=self.run_install()
        exe=Path(r["installed_skill"])/"scripts/workspace.py"
        def batch():
            p=subprocess.run([sys.executable,str(exe),"--workspace",str(self.work),"batch","--label","AZ PT"],capture_output=True,text=True)
            self.assertEqual(p.returncode,0,p.stderr);return json.loads(p.stdout)
        a=batch();b=batch()
        self.assertNotEqual(a["run_dir"],b["run_dir"])
        self.assertEqual(a["database"],b["database"])
        self.assertTrue(Path(a["run_dir"]).is_dir());self.assertFalse(Path(a["output_csv"]).exists())
    def test_upgrade_pre_workspace_release(self):
        target=self.home/"skills"/"solum-prospect-engine";(target/"scripts").mkdir(parents=True)
        (target/"SKILL.md").write_text("---\nname: solum-prospect-engine\n---\n")
        (target/"scripts/prospects.py").write_text("# legacy prospects")
        (target/"scripts/engine.py").write_text("# legacy engine")
        r=self.run_install()
        self.assertTrue((target/"scripts/workspace.py").is_file())
        self.assertEqual((Path(r["backup"])/"scripts/prospects.py").read_text(),"# legacy prospects")
    def test_upgrade_preserves_database_and_provider_preference(self):
        r=self.run_install("--provider","connected","--provider-name","Clay")
        with sqlite3.connect(r["database"]) as db:db.execute("INSERT INTO issues(detail,created) VALUES('fixture','now')")
        r2=self.run_install()
        self.assertEqual(r2["provider_preference"],"connected");self.assertEqual(r2["connected_provider_name"],"Clay")
        self.assertEqual(r2["database"],r["database"]);self.assertTrue(Path(r2["backup"]).is_dir())
        with sqlite3.connect(r2["database"]) as db:self.assertEqual(db.execute("SELECT detail FROM issues").fetchone()[0],"fixture")
    def test_api_keys_detected_but_not_stored_or_printed(self):
        secret="fixture-secret-only-not-real"
        env=dict(os.environ,APOLLO_API_KEY=secret,PROSPEO_API_KEY=secret)
        r=self.run_install(env=env)
        self.assertTrue(r["local_provider_detection"]["apollo_env_configured"])
        self.assertTrue(r["local_provider_detection"]["prospeo_env_configured"])
        self.assertNotIn(secret,json.dumps(r));self.assertNotIn(secret,(self.work/"settings.json").read_text())
        self.assertEqual(r["provider_preference"],"auto")
    def test_missing_existing_database_not_silently_recreated(self):
        r=self.run_install();Path(r["database"]).unlink()
        with self.assertRaisesRegex(ValueError,"database is missing"):ws.batch(self.work,"do not recreate")
        self.assertFalse(Path(r["database"]).exists())
    def test_status_does_not_create_workspace(self):
        r=ws.status(self.work)
        self.assertFalse(r["configured"]);self.assertFalse(self.work.exists())
    def test_custom_existing_database_retained(self):
        old=self.root/"existing.sqlite"
        sqlite3.connect(old).close()
        r=self.run_install("--database",str(old))
        self.assertEqual(r["database"],str(old.resolve()))
        r2=self.run_install();self.assertEqual(r2["database"],str(old.resolve()))
    def test_no_replace_unrelated_skill(self):
        target=self.home/"skills"/"solum-prospect-engine";target.mkdir(parents=True)
        (target/"SKILL.md").write_text("name: unrelated")
        r=subprocess.run([sys.executable,str(ROOT/"install.py"),"--codex-home",str(self.home),"--workspace",str(self.work)],capture_output=True,text=True)
        self.assertNotEqual(r.returncode,0)
        self.assertEqual((target/"SKILL.md").read_text(),"name: unrelated")
    def test_no_workspace_inside_installed_skill(self):
        target=self.home/"skills"/"solum-prospect-engine"
        r=subprocess.run([sys.executable,str(ROOT/"install.py"),"--codex-home",str(self.home),"--workspace",str(target/"data")],capture_output=True,text=True)
        self.assertNotEqual(r.returncode,0);self.assertFalse((target/"data").exists())
    def test_same_installed_folder_reinstall_no_copy(self):
        r=self.run_install();dest=Path(r["installed_skill"])
        p=subprocess.run([sys.executable,str(dest/"install.py"),"--codex-home",str(self.home),"--workspace",str(self.work)],capture_output=True,text=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertEqual(json.loads(p.stdout)["installation"],"already installed")
    def test_explicit_provider_choice_without_paid_call(self):
        r=self.run_install("--provider","apollo")
        self.assertEqual(r["provider_preference"],"apollo")
        with sqlite3.connect(r["database"]) as db:self.assertEqual(db.execute("SELECT count(*) FROM enrich_runs").fetchone()[0],0)
    def test_installed_entry_point_ready_for_export(self):
        r=self.run_install();dest=Path(r["installed_skill"]);db=r["database"]
        # Prepare a real production-schema fixture without a live search or provider call.
        sys.path.insert(0,str(dest/"scripts"))
        import prospects as p,engine as e
        c=p.db(db);d=p.today();aid=e.account(c,dict(name="Fixture PT",website="https://fixture.test",states="AZ",specialties="pt",source="https://fixture.test"))
        e.add_evidence(c,aid,"fit_reviewed","Accepts Aetna and Cigna","https://fixture.test/insurance",d)
        p.put_fact(c,aid,dict(field="location_count",value=2,excerpt="Two clinics",url="https://fixture.test/locations",checked=d))
        c.execute("INSERT INTO role_reviews VALUES(?,?,?,?,?,?)",(aid,"samops","Sam Ops","COO","https://fixture.test/team",d))
        e.add_contact(c,aid,dict(name="Sam Ops",title="COO",email="sam@fixture.test",email_status="valid",source="synthetic",checked=d))
        c.commit();c.close()
        b=ws.batch(self.work,"first request")
        cmd=[sys.executable,str(dest/"scripts/prospects.py"),"--db",b["database"],"export","--count","1","--output",b["output_csv"]]
        result=subprocess.run(cmd,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout)["exported_accounts"],1)
        with open(b["output_csv"],encoding="utf-8-sig") as f:self.assertEqual(next(csv.DictReader(f))["Work email"],"sam@fixture.test")
if __name__=="__main__":unittest.main()
