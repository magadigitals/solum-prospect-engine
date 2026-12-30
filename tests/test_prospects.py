import csv, datetime as dt, json, os, sqlite3, sys, tempfile, unittest
import unittest.mock
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import prospects as c, engine as e, api_enrichment as api

class ProspectTest(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.p=Path(self.t.name);self.db=c.db(self.p/"test.sqlite");self.day=c.today()
    def tearDown(self):self.db.close();self.t.cleanup()
    def account(self,name="Example Therapy",domain="example.test",size=8,loc=3,buyers=True,mail=True,parent=None):
        aid=e.account(self.db,dict(name=name,website="https://"+domain,states="TX",specialties="aba",source="https://"+domain+"/about"))
        e.add_evidence(self.db,aid,"fit_reviewed","Accepts multiple insurers","https://"+domain+"/insurance",self.day)
        if size:c.put_fact(self.db,aid,self.fact("provider_count",size,domain))
        if loc:c.put_fact(self.db,aid,self.fact("location_count",loc,domain))
        if parent:c.put_fact(self.db,aid,self.fact("parent_domain",parent,domain))
        if buyers:
            self.person(aid,"Nancy Owner","CEO",domain,mail)
            self.person(aid,"Sam Ops","COO",domain,mail)
            self.person(aid,"Pat Rcm","Director of Revenue Cycle Management",domain,True)
        self.db.commit();return aid
    def fact(self,k,v,d="example.test",**kw):
        return dict(field=k,value=v,excerpt="Source reports "+str(v),url="https://"+d+"/about",checked=self.day,**kw)
    def person(self,aid,name,title,domain,mail):
        self.db.execute("INSERT INTO role_reviews VALUES(?,?,?,?,?,?)",(aid,e.norm(name),name,title,"https://"+domain+"/team",self.day))
        e.add_contact(self.db,aid,dict(name=name,title=title,email=name.split()[0].lower()+"@"+domain if mail else "",email_status="valid" if mail else "unverified",source="test provider",checked=self.day,linkedin="https://linkedin.com/in/"+e.norm(name)))
    def evaluation(self,aid):return c.evaluate(self.db,self.db.execute("SELECT * FROM accounts WHERE id=?",(aid,)).fetchone())
    def export(self,n=1,preview=False):
        out=self.p/("list"+str(len(list(self.p.iterdir())))+".csv")
        return c.export(self.db,n,out,preview=preview),out
    def test_size_gate(self):
        a=self.account(size=None,loc=None);self.assertFalse(self.evaluation(a)["fit"]);self.assertEqual(self.evaluation(a)["reason"],"verify provider/location count")
    def test_solo_gate(self):
        a=self.account(size=1,loc=1);self.assertFalse(self.evaluation(a)["fit"])
    def test_owner_small(self):
        a=self.account(size=8,loc=1);self.assertEqual(self.evaluation(a)["primary"]["name"],"Nancy Owner")
    def test_ops_multi(self):
        a=self.account();self.assertEqual(self.evaluation(a)["primary"]["name"],"Sam Ops")
    def test_buyer_email_not_selector(self):
        a=self.account(mail=False);x=self.evaluation(a);self.assertEqual(x["primary"]["name"],"Sam Ops");self.assertFalse(x["primary"]["email"]);self.assertEqual(self.export()[0]["exported_accounts"],0)
    def test_focus_finance(self):
        a=self.account();self.person(a,"Cat Finance","Vice President of Finance","example.test",True);c.put_fact(self.db,a,self.fact("buyer_focus","finance"));self.assertEqual(self.evaluation(a)["primary"]["name"],"Cat Finance")
    def test_large_group_prioritizes_rcm_over_ceo(self):
        a=self.account(loc=130)
        self.assertEqual(self.evaluation(a)["primary"]["name"],"Pat Rcm")
    def test_large_group_not_ceo_fallback(self):
        a=self.account(loc=130,buyers=False)
        self.person(a,"Nancy Owner","CEO","example.test",True)
        self.person(a,"Junior Verifier","Insurance Verification Specialist","example.test",True)
        self.db.commit()
        self.assertIsNone(self.evaluation(a)["primary"])
        self.assertEqual(self.export()[0]["exported_accounts"],0)
    def test_large_growth_routes_operations(self):
        a=self.account(loc=20)
        c.put_fact(self.db,a,self.fact("growth","Opened a new clinic",signal_date=self.day))
        self.assertEqual(self.evaluation(a)["primary"]["persona"],"ops")
    def test_mid_insurance_hiring_routes_rcm(self):
        a=self.account()
        c.put_fact(self.db,a,self.fact("insurance_hiring","Prior authorization specialist",signal_date=self.day))
        self.assertEqual(self.evaluation(a)["primary"]["name"],"Pat Rcm")
    def test_intake_only_routes_patient_access(self):
        a=self.account(loc=25)
        self.person(a,"Pat Access","Director of Patient Access","example.test",True)
        c.put_fact(self.db,a,self.fact("insurance_workflow","Patient intake and referral coordination"))
        self.assertEqual(self.evaluation(a)["primary"]["name"],"Pat Access")
    def test_small_owner_with_insurance_signal(self):
        a=self.account(loc=1)
        c.put_fact(self.db,a,self.fact("insurance_hiring","Prior authorization specialist",signal_date=self.day))
        self.assertEqual(self.evaluation(a)["primary"]["name"],"Nancy Owner")
    def test_large_missing_email_does_not_demote_rcm(self):
        a=self.account(loc=100)
        self.person(a,"Vic Rcm","VP of Revenue Cycle Management","example.test",False)
        self.db.commit()
        x=self.evaluation(a)
        self.assertEqual(x["primary"]["name"],"Vic Rcm")
        self.assertFalse(x["primary"]["email"])
        self.assertEqual(self.export()[0]["exported_accounts"],0)
    def test_large_documented_focus_manager_but_not_specialist(self):
        a=self.account(loc=20,buyers=False)
        self.person(a,"Senior Lead","Revenue Cycle Manager","example.test",True)
        self.person(a,"Jr Person","Revenue Cycle Specialist","example.test",True)
        self.assertIsNone(self.evaluation(a)["primary"])
        c.put_fact(self.db,a,self.fact("buyer_focus","rcm"))
        self.assertEqual(self.evaluation(a)["primary"]["name"],"Senior Lead")
    def test_large_explicit_owner_remit(self):
        a=self.account(loc=20)
        c.put_fact(self.db,a,self.fact("buyer_focus","owner"))
        self.assertEqual(self.evaluation(a)["primary"]["name"],"Nancy Owner")
    def test_research_queue_preferred_titles_follow_signal(self):
        self.account(loc=25,buyers=False)
        path=self.p/"q.csv"
        c.queue(self.db,path,1)
        with path.open(encoding="utf-8-sig") as f:r=next(csv.DictReader(f))
        self.assertTrue(r["preferred_titles"].startswith("VP Revenue Cycle"))
        self.assertEqual(r["stage"],"buyer research")
    def test_organizational_role_recognition(self):
        self.assertEqual(c.persona("Director of Insurance Verification"),"rcm")
        self.assertEqual(c.persona("VP Revenue Cycle Operations"),"rcm")
        self.assertEqual(c.role_level("Assistant Director of Billing","rcm"),0)
        self.assertEqual(c.role_level("Prior Authorization Specialist","rcm"),0)
    def test_large_by_provider_count_even_single_site(self):
        a=self.account(loc=1,size=100)
        self.assertEqual(self.evaluation(a)["primary"]["name"],"Pat Rcm")
    def test_buying_group_small_mid_large(self):
        for loc,expected in ((1,2),(3,3),(130,4)):
            domain="p"+str(loc)+".test"
            a=self.account(loc=loc,domain=domain,name="Practice "+str(loc))
            self.person(a,"Casey Finance","CFO",domain,True)
            self.person(a,"Alex Intake","Director of Intake",domain,True)
            self.person(a,"Extra Ops","Director of Operations",domain,True)
            self.person(a,"Junior Bill","Billing Specialist",domain,True)
            x=self.evaluation(a)
            self.assertEqual(len(x["buying_contacts"]),expected)
            self.assertEqual(len({p["persona"] for p in x["buying_contacts"]}),expected)
            self.assertNotIn("Junior Bill",[p["name"] for p in x["buying_contacts"]])
            if loc==130:self.assertNotIn("owner",[p["persona"] for p in x["buying_contacts"]])
    def test_multi_contact_sheet_and_count(self):
        self.account()
        r,path=self.export()
        self.assertEqual(r["exported_accounts"],1);self.assertEqual(r["contacts"],3)
        with path.open(encoding="utf-8-sig") as f:rows=list(csv.DictReader(f))
        self.assertEqual([r["Contact priority"] for r in rows],["1","2","3"])
        self.assertEqual(rows[0]["First name"],"Sam")
        self.assertEqual(len({r["Company"] for r in rows}),1)
        self.assertEqual(self.export()[0]["exported_accounts"],0)
    def test_exact_people_count(self):
        self.account()
        out=self.p/"contacts.csv"
        r=c.export(self.db,2,out,preview=True,count_unit="contacts")
        self.assertEqual((r["exported_accounts"],r["contacts"],r["shortfall"]),(1,2,0))
    def test_secondary_missing_mail_not_exported(self):
        a=self.account(mail=True)
        self.db.execute("DELETE FROM contacts WHERE name='Pat Rcm'");self.db.commit()
        r,path=self.export()
        self.assertEqual(r["contacts"],2)
        self.assertEqual(r["named_secondary_contacts_missing_email"],1)
    def test_private_contacts_queue_for_enrichment(self):
        a=self.account(mail=False)
        path=self.p/"private.csv";r=c.contacts_queue(self.db,path,1)
        self.assertEqual(r["accounts"],1);self.assertEqual(r["contacts"],3)
        self.assertEqual(r["needs_enrichment"],2)
        with path.open(encoding="utf-8-sig") as f:rows=list(csv.DictReader(f))
        self.assertEqual(rows[0]["name"],"Sam Ops")
    def test_native_enrich_named_waves_and_shared_budget(self):
        a=self.account(mail=False);calls=[]
        def mock(db,provider,accounts,budget,targets=None):
            calls.append((budget,dict(targets)))
            return dict(processed_ids=[a],contacts=1,calls=1,credit_reserved_or_spent=1,stopped="")
        with unittest.mock.patch.dict(os.environ,{"APOLLO_API_KEY":"fixture"}),unittest.mock.patch.object(api,"native_enrich",side_effect=mock):
            r=c.enrich(self.db,"apollo",2,2,"fixture",True)
        self.assertEqual(calls,[(2,{a:"Sam Ops"}),(1,{a:"Nancy Owner"})])
        self.assertEqual(r["credit_reserved_or_spent"],2)
        self.assertEqual(r["processed_contacts"],2)
        self.assertEqual(self.db.execute("SELECT count(*) FROM checks WHERE kind LIKE 'prospects:apollo:%'").fetchone()[0],2)
    def test_schema_v4_reserved_contact_migration(self):
        path=self.p/"legacy.sqlite";legacy=e.open_db(path)
        a=e.account(legacy,dict(name="Legacy",website="https://legacy.test",states="TX",specialties="aba",source="https://legacy.test"))
        legacy.execute("CREATE TABLE campaign_members(id INTEGER PRIMARY KEY,account_id INTEGER NOT NULL REFERENCES accounts(id),group_key TEXT NOT NULL UNIQUE,campaign TEXT NOT NULL,name TEXT NOT NULL,title TEXT NOT NULL,persona TEXT NOT NULL,email TEXT NOT NULL,phone TEXT NOT NULL,linkedin TEXT NOT NULL,reason TEXT NOT NULL,segment TEXT NOT NULL,signal TEXT NOT NULL,angle TEXT NOT NULL,start TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'planned')")
        legacy.execute("INSERT INTO campaign_members VALUES(7,?,'parent.test','old','Old Buyer','CEO','owner','old@legacy.test','','','test','aba','insurance_fit','insurance_fit',?,'planned')",(a,self.day))
        legacy.execute("PRAGMA user_version=4");legacy.commit();legacy.close()
        migrated=c.db(path)
        r=migrated.execute("SELECT account_group,account_id,batch FROM prospect_exports").fetchone()
        self.assertEqual(tuple(r),("parent.test",a,"legacy reservation"));self.assertEqual(migrated.execute("PRAGMA user_version").fetchone()[0],6)
        self.assertEqual(migrated.execute("SELECT id,state FROM campaign_members").fetchone()[0],7)
        self.assertEqual(migrated.execute("SELECT count(*) FROM campaign_members").fetchone()[0],1)
        self.assertFalse(migrated.execute("PRAGMA foreign_key_check").fetchall());migrated.close()
    def test_vice_president_routes(self):
        self.assertEqual(c.persona("Vice President of Central Operations"),"ops");self.assertEqual(c.persona("Vice President of Finance"),"finance");self.assertNotEqual(c.persona("Vice President of HR"),"owner")
    def test_missing_current_role(self):
        a=self.account();self.db.execute("DELETE FROM role_reviews");self.assertIsNone(self.evaluation(a)["primary"])
    def test_stale_roles(self):
        a=self.account();self.db.execute("UPDATE role_reviews SET checked='2020-01-01'");self.assertIsNone(self.evaluation(a)["primary"])
    def test_latest_negative(self):
        a=self.account();e.add_contact(self.db,a,dict(name="Sam Ops",title="COO",email="sam@example.test",email_status="catch_all",source="negative",checked=self.day));self.assertFalse(self.evaluation(a)["primary"]["email"])
    def test_bad_research_rollback(self):
        a=self.account();p=self.p/"bad.jsonl";p.write_text(json.dumps(dict(account_id=a,domain="example.test",facts=[self.fact("ehr","CentralReach"),self.fact("provider_count",-1)])))
        with self.assertRaises(ValueError):c.import_research(self.db,p)
        self.assertNotIn("ehr",c.facts(self.db,a))
    def test_signal_must_be_dated(self):
        a=self.account()
        with self.assertRaises(ValueError):c.put_fact(self.db,a,self.fact("insurance_hiring","Hiring for prior auth"))
        c.put_fact(self.db,a,self.fact("insurance_hiring","Prior authorization opening",signal_date=self.day));self.assertGreater(self.evaluation(a)["timing_score"],0)
    def test_parent_dedupe(self):
        self.account("Alpha","alpha.test",parent="parent.test");self.account("Beta","beta.test",parent="parent.test")
        self.assertEqual(self.export(2)[0]["exported_accounts"],1)
    def test_known_customer(self):
        a=self.account("Always Keep Progressing","alwayskeepprogressing.com");self.assertFalse(self.evaluation(a)["fit"])
    def test_crm_exclude(self):
        a=self.account();p=self.p/"crm.csv";p.write_text("domain,status,source\nexample.test,customer,CRM\n");c.import_exclusions(self.db,p);self.assertEqual(self.evaluation(a)["blocked"],"customer")
    def test_expired_signal_not_used(self):
        a=self.account();c.put_fact(self.db,a,self.fact("insurance_hiring","Prior authorization opening",signal_date=self.day))
        self.db.execute("UPDATE research SET event_date='2020-01-01' WHERE field='insurance_hiring'")
        x=self.evaluation(a);self.assertEqual(x["timing_score"],0);self.assertNotIn("opening",x["approach_reason"])
    def test_ready_without_copy_stage(self):
        self.account();r,o=self.export();self.assertEqual(r["exported_accounts"],1);self.assertFalse(o.with_suffix(".outreach.csv").exists())
        self.assertFalse(self.db.execute("SELECT 1 FROM sqlite_master WHERE name='drafts'").fetchone())
    def test_preview_has_no_reservation(self):
        self.account();r,x=self.export(preview=True);self.assertEqual(r["exported_accounts"],1);self.assertEqual(self.db.execute("SELECT count(*) FROM prospect_exports").fetchone()[0],0)
    def test_outputs_and_new_batches(self):
        self.account();r,o=self.export();self.assertFalse(o.with_suffix(".outreach.csv").exists());headers=next(csv.reader(open(o,encoding="utf-8-sig")));self.assertIn("Business phone",headers);self.assertNotIn("Email status",headers);self.assertNotIn("Cold email",headers);self.assertEqual(self.export()[0]["exported_accounts"],0)
    def test_native_named_guard(self):
        aid=self.account(mail=False);a=self.db.execute("SELECT * FROM accounts WHERE id=?",(aid,)).fetchone();calls=[]
        def post(url,payload,headers):
            calls.append(url);return {"people":[{"id":"wrong","name":"Pat Rcm","title":"Director of Revenue Cycle","organization":{"primary_domain":"example.test"}}]}
        r=api.native_enrich(self.db,"apollo",[a],2,post=post,key="fake",targets={aid:"Sam Ops"})
        self.assertEqual(len(calls),1);self.assertEqual(r["contacts"],0);self.assertEqual(r["credit_reserved_or_spent"],0)
    def test_no_paid_without_approval(self):
        with self.assertRaises(ValueError):c.enrich(self.db,"apollo",1,10,"run",False)
    def test_no_credentials(self):
        with unittest.mock.patch.dict(os.environ,{},clear=True):
            with self.assertRaises(ValueError):c.enrich(self.db,"apollo",1,2,"run",True)
    def test_config_version(self):
        a=self.account(size=5,loc=1);self.assertTrue(self.evaluation(a)["fit"]);path=self.p/"config.json";path.write_text('{"minimum_providers":8}')
        r=c.configure_rules(self.db,path,"Approved targeting experiment");self.assertEqual(r["rule_version"],1);self.assertFalse(self.evaluation(a)["fit"])
    def test_prepare_existing_inventory_no_fetch(self):
        self.account();r=c.prepare(self.db,self.p/"research.csv",1,["TX"],["aba"],1,1,fetch=lambda _:self.fail("Unnecessary source API call"));self.assertEqual(r["registry_queries"],0);self.assertEqual(r["queued"],1)
    def test_provider_interrupted_ledger(self):
        self.db.execute("INSERT INTO enrich_runs VALUES('old','apollo',5,'running','{}')");self.db.commit()
        with self.assertRaises(ValueError):c.enrich(self.db,"apollo",1,5,"new",True)
    def test_forged_research_domain(self):
        a=self.account();path=self.p/"research.jsonl";path.write_text(json.dumps(dict(account_id=a,domain="wrong.test",facts=[self.fact("ehr","EHR")])))
        with self.assertRaises(ValueError):c.import_research(self.db,path)
    def test_signal_reason_hiring_and_payers(self):
        a=self.account();c.put_fact(self.db,a,self.fact("insurance_hiring","Hiring a verification specialist",signal_date=self.day));c.put_fact(self.db,a,self.fact("payer_mix","Aetna and Cigna"));x=self.evaluation(a)
        self.assertIn("verification specialist",x["approach_reason"]);self.assertIn("Aetna and Cigna",x["approach_reason"]);self.assertEqual(x["signal"],"insurance_hiring")
    def test_insurance_fit_is_not_urgency(self):
        a=self.account();x=self.evaluation(a);self.assertEqual(x["timing_score"],0);self.assertEqual(x["signal"],"insurance_fit")
    def test_old_combined_hiring_not_repeated(self):
        a=self.account();self.db.execute("UPDATE evidence SET detail='Old hiring report; accepts Aetna and Cigna' WHERE kind='fit_reviewed'")
        x=self.evaluation(a);self.assertNotIn("hiring",x["approach_reason"]);self.assertIn("Aetna",x["approach_reason"])
    def test_fresh_db_creates_no_crm_tables(self):
        self.account();self.export()
        tables={r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue("prospect_exports" in tables)
        self.assertFalse(tables&{"campaign_members","tasks","events","event_channels","qualifications","drafts"})
    def test_clean_export_has_only_outbound_fields(self):
        self.account();r,path=self.export()
        with path.open(encoding="utf-8-sig") as f:headers=next(csv.reader(f))
        self.assertEqual(headers,["Company","State(s)","Website","Contact priority","First name","Last name","Title","Work email","Business phone","LinkedIn","Reason to approach"])
    def test_export_existing_path_does_not_reserve(self):
        self.account();out=self.p/"exists.csv";out.write_text("unchanged")
        with self.assertRaises(FileExistsError):c.export(self.db,1,out)
        self.assertEqual(out.read_text(),"unchanged")
        self.assertEqual(self.db.execute("SELECT count(*) FROM prospect_exports").fetchone()[0],0)
    def test_atomic_export_failure(self):
        self.account();out=self.p/"failed.csv"
        with unittest.mock.patch.object(c.os,"link",side_effect=OSError("disk failure")):
            with self.assertRaises(OSError):c.export(self.db,1,out)
        self.assertFalse(out.exists())
        self.assertEqual(self.db.execute("SELECT count(*) FROM prospect_exports").fetchone()[0],0)
        self.assertEqual(c.export(self.db,1,out)["exported_accounts"],1)
    def test_exclusions_sticky_without_crm(self):
        a=self.account();p=self.p/"exclusions.csv"
        p.write_text("domain,status,source\nexample.test,do_not_contact,CRM export\n")
        c.import_exclusions(self.db,p)
        p.write_text("domain,status,source\nexample.test,customer,CRM export\n")
        c.import_exclusions(self.db,p)
        self.assertEqual(self.evaluation(a)["blocked"],"do_not_contact")
        self.assertEqual(self.export()[0]["exported_accounts"],0)
    def test_v5_multi_contact_history_migrates_once(self):
        path=self.p/"old.sqlite";old=e.open_db(path)
        aid=e.account(old,dict(name="Legacy",website="https://legacy.test",states="TX",specialties="aba",source="https://legacy.test"))
        old.execute("CREATE TABLE campaign_members(id INTEGER PRIMARY KEY,account_id INTEGER,group_key TEXT,account_group TEXT,contact_rank INTEGER,start TEXT,state TEXT)")
        for i,state in ((1,"reply"),(2,"account_paused")):
            old.execute("INSERT INTO campaign_members VALUES(?,?,?,?,?,?,?)",(i,aid,"parent.test#"+str(i),"parent.test",i,self.day,state))
        old.execute("CREATE TABLE tasks(id INTEGER PRIMARY KEY,state TEXT)")
        old.execute("INSERT INTO tasks VALUES(1,'cancelled')")
        old.execute("PRAGMA user_version=5");old.commit();old.close()
        for _ in range(2):
            migrated=c.db(path)
            self.assertEqual(migrated.execute("SELECT count(*) FROM prospect_exports").fetchone()[0],1)
            self.assertEqual(migrated.execute("SELECT account_group FROM prospect_exports").fetchone()[0],"parent.test")
            self.assertEqual(migrated.execute("SELECT state FROM tasks").fetchone()[0],"cancelled")
            self.assertEqual(migrated.execute("SELECT state FROM campaign_members WHERE id=1").fetchone()[0],"reply")
            migrated.close()
    def test_cli_export_complete_groups_and_history(self):
        import subprocess
        self.account()
        command=[sys.executable,str(Path(c.__file__)),"--db",str(self.p/"test.sqlite"),"export","--count","1","--output"]
        out=self.p/"cli.csv"
        r=subprocess.run(command+[str(out)],capture_output=True,text=True)
        self.assertEqual(r.returncode,0,r.stderr)
        result=json.loads(r.stdout)
        self.assertEqual((result["exported_accounts"],result["contacts"]),(1,3))
        with out.open(encoding="utf-8-sig") as f:self.assertEqual(len(list(csv.DictReader(f))),3)
        r2=subprocess.run(command+[str(self.p/"next.csv")],capture_output=True,text=True)
        self.assertEqual(r2.returncode,2,r2.stderr)
        self.assertEqual(json.loads(r2.stdout)["exported_accounts"],0)
    def test_no_crm_commands(self):
        import subprocess
        help=subprocess.check_output([sys.executable,str(Path(c.__file__)),"--help"],text=True)
        for command in ("import-events","import-qualification","handoff","due,","roster","report,","--campaign"):
            self.assertNotIn(command,help)
        self.assertIn("export",help)
if __name__=="__main__":unittest.main()
