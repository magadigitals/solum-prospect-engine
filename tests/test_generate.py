import csv,json,random,sqlite3,sys,tempfile,time,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import generate as g
import engine as e
import api_enrichment as api
class GenerateTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.db=e.open_db(self.root/"db.sqlite")
    def tearDown(self):self.db.close();self.tmp.cleanup()
    def fixture(self,url):
        q=e.up.parse_qs(e.up.urlsplit(url).query)
        state=q["state"][0];specialty=q["taxonomy_description"][0]
        base=e.STATES.index(state)*100000+({"Behavior Analyst":0,"Behavior Technician":2000,"Physical Therapist":4000,"Physical Therapy":6000,"Speech-Language Pathologist":8000}.get(specialty,10000))
        code={"Behavior Analyst":"103K00000X","Behavior Technician":"106S00000X","Physical Therapist":"225100000X","Physical Therapy":"261QP2000X","Speech-Language Pathologist":"235Z00000X"}.get(specialty,"103K00000X")
        skip=int(q["skip"][0]);lim=int(q["limit"][0]);rows=[]
        for i in range(skip,min(skip+lim,1200)):
            num=str(1000000000+base+i)
            rows.append({"number":num,"enumeration_type":"NPI-2","basic":{"organization_name":"Fixture Clinic "+num,"status":"A"},"addresses":[{"address_purpose":"LOCATION","country_code":"US","state":state}],"taxonomies":[{"code":code}]})
        return {"results":rows}
    def candidate(self,i,fit=False,contact=False):
        d=f"clinic{i}.example.org"
        aid=e.account(self.db,dict(name=f"Fixture Clinic {i}",npi=str(1000000000+i),npi_status="A",states="TX",specialties="aba",website="https://"+d,source="https://example.org/registry"))
        if fit:e.add_evidence(self.db,aid,"fit_reviewed","Fixture reviewed insurance network","https://example.org/payer")
        if contact:e.add_contact(self.db,aid,dict(name=f"Alex Example{i}",title="Director of Operations",email="alex@"+d,email_status="provider_valid",source="Fixture provider"))
        return aid
    def export(self,n,stage="candidate",name=None,**kwargs):
        self.db.commit()
        return g.generate(self.db,n,stage,e.STATES,["aba","pt","speech"],self.root/(name or f"{n}.csv"),fetch=self.fixture,**kwargs)
    def read(self,path):
        with open(self.root/path,encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))
    def test_arbitrary_nonstandard_count_and_resume(self):
        a=self.export(137);b=self.export(343)
        self.assertEqual(a["exported"],137);self.assertEqual(b["exported"],343)
        self.assertFalse({r["account_id"] for r in self.read("137.csv")}&{r["account_id"] for r in self.read("343.csv")})
    def test_parallel_collection_honors_bounded_queries(self):
        result=self.export(10001,max_queries=2)
        self.assertEqual(result["registry_queries"],2);self.assertEqual(result["shortfall"],9601)
    def test_recover_from_source_fault_without_duplicate_exports(self):
        called=0
        def flaky(url):
            nonlocal called
            called+=1
            if called==2:raise RuntimeError("429 fixture rate limit")
            return self.fixture(url)
        result=g.generate(self.db,1500,"candidate",["TX","FL"],["aba"],self.root/"partial.csv",workers=2,max_queries=4,fetch=flaky)
        self.assertTrue(result["source_errors"]);self.assertLess(result["exported"],1500)
        result2=g.generate(self.db,1000,"candidate",["TX","FL"],["aba"],self.root/"resume.csv",workers=2,max_queries=18,fetch=self.fixture)
        self.assertEqual(result2["exported"],1000)
        self.assertFalse({r["account_id"] for r in self.read("partial.csv")}&{r["account_id"] for r in self.read("resume.csv")})
    def test_contact_gate_no_fabrication(self):
        self.candidate(1,fit=True,contact=True);self.candidate(2,fit=True);self.candidate(3)
        r=self.export(7,stage="contact")
        self.assertEqual(r["exported"],1);self.assertEqual(r["shortfall"],6)
        x=self.read("7.csv");self.assertEqual(len(x),1);self.assertNotIn("Email status",x[0]);self.assertEqual(x[0]["Work email"],"alex@clinic1.example.org")
        self.assertTrue((self.root/"7_audit.csv").exists())
    def test_large_scale_contact_ready_1000_5000_10000_fixture(self):
        # Fully synthetic fixture: not business leads, not evidence of vendor coverage.
        for i in range(1,16001):self.candidate(i,True,True)
        self.db.commit();seen=set()
        for n in (1000,5000,10000):
            r=self.export(n,stage="contact",max_queries=0)
            self.assertEqual(r["exported"],n);rows=self.read(f"{n}.csv")
            names={row["Company"] for row in rows}
            self.assertEqual(len(names),n);self.assertFalse(names&seen);seen|=names
        self.assertEqual(len(seen),16000)
    def test_scope_filter_contacts_dont_leak_from_other_states(self):
        self.candidate(1,True,True)
        self.db.execute("UPDATE accounts SET states='FL'");self.db.commit()
        r=g.generate(self.db,1,"contact",["TX"],["aba"],self.root/"no.csv",max_queries=0,fetch=self.fixture)
        self.assertEqual(r["exported"],0)
    def test_multistate_reviewed_csv_filter(self):
        self.candidate(1,True,True)
        self.db.execute("UPDATE accounts SET states='TX, FL (multi-state)'");self.db.commit()
        r=g.generate(self.db,1,"contact",["TX"],["aba"],self.root/"multi.csv",max_queries=0,fetch=self.fixture)
        self.assertEqual(r["exported"],1)
    def test_external_provider_budget_guard(self):
        self.candidate(1,True)
        with self.assertRaises(ValueError):self.export(1,"contact",provider="external",plugin="/tmp/unused",allow_paid=True,provider_limit=1)
    def test_contact_preview_nonconsuming(self):
        self.candidate(1,True,True)
        r=self.export(1,"contact",name="preview.csv",preview=True,max_queries=0)
        self.assertEqual(r["exported"],1);self.assertEqual(e.stats(self.db)["exported"],0)
        self.assertEqual(self.export(1,"contact",name="final.csv",max_queries=0)["exported"],1)
    def test_failure_writing_clean_contact_rolls_back_export(self):
        self.candidate(1,True,True)
        old=g.output_clean
        try:
            def fail(*_):raise OSError("simulated disk full")
            g.output_clean=fail
            with self.assertRaises(OSError):self.export(1,stage="contact",max_queries=0)
            self.assertEqual(e.stats(self.db)["exported"],0)
            self.assertFalse((self.root/"1_audit.csv").exists())
        finally:g.output_clean=old
        self.assertEqual(self.export(1,stage="contact",max_queries=0)["exported"],1)
    def test_native_prospeo_synchronous_and_exact_match(self):
        self.candidate(1,True);a=self.db.execute("SELECT * FROM accounts").fetchone()
        requests=[]
        def mock(url,body,headers):
            requests.append((url,body))
            if url.endswith("search-person"):
                return {"error":False,"free":False,"results":[{"person":{"person_id":"p1","current_job_title":"Director of Operations"},"company":{"domain":"clinic1.example.org"}}],"pagination":{"total_page":1}}
            return {"error":False,"total_cost":1,"matched":[{"identifier":str(a["id"]),"person":{"full_name":"Alex Example","current_job_title":"Director of Operations","email":{"status":"VERIFIED","revealed":True,"email":"alex@clinic1.example.org"}},"company":{"domain":"clinic1.example.org"}}]}
        r=api.native_enrich(self.db,"prospeo",[a],3,mock,key="mock")
        self.assertEqual(r["contacts"],1);self.assertEqual(r["credit_reserved_or_spent"],2)
        self.assertFalse(requests[-1][1]["enrich_mobile"])
        self.assertEqual(self.export(1,stage="contact",max_queries=0)["exported"],1)
    def test_native_apollo_different_employer_not_exported(self):
        self.candidate(1,True);a=self.db.execute("SELECT * FROM accounts").fetchone()
        def mock(url,body,headers):
            if url.endswith("api_search"):return {"people":[{"id":"p1","title":"COO","organization":{"name":"Fixture Clinic 1"}}]}
            self.assertFalse(body["reveal_personal_emails"]);self.assertFalse(body["reveal_phone_number"])
            return {"matches":[{"id":"p1","name":"Alex Example","title":"COO","email":"alex@former.example.org","email_status":"verified","organization":{"primary_domain":"former.example.org"}}]}
        r=api.native_enrich(self.db,"apollo",[a],1,mock,key="mock")
        self.assertEqual(r["contacts"],0);self.assertEqual(r["credit_reserved_or_spent"],1)
    def test_native_apollo_positive(self):
        self.candidate(1,True);a=self.db.execute("SELECT * FROM accounts").fetchone()
        def mock(url,body,headers):
            if url.endswith("api_search"):return {"people":[{"id":"p1","title":"COO","organization":{"name":"Fixture Clinic 1"}}]}
            return {"matches":[{"id":"p1","name":"Alex Example","title":"COO","email":"alex@clinic1.example.org","email_status":"verified","organization":{"primary_domain":"clinic1.example.org"}}]}
        self.assertEqual(api.native_enrich(self.db,"apollo",[a],1,mock,key="mock")["contacts"],1)
    def test_apollo_request_encoding(self):
        url,body=api.request_parts("https://api.apollo.io/api/v1/mixed_people/api_search",{"person_titles":["COO","Director of Operations"],"q_organization_domains_list":["clinic.example.org"],"page":1})
        params=e.up.parse_qs(e.up.urlsplit(url).query)
        self.assertEqual(params["person_titles[]"],["COO","Director of Operations"])
        self.assertEqual(params["q_organization_domains_list[]"],["clinic.example.org"]);self.assertEqual(body,{})
        url,body=api.request_parts("https://api.apollo.io/api/v1/people/bulk_match",{"details":[{"id":"example"}],"reveal_phone_number":False})
        self.assertEqual(e.up.parse_qs(e.up.urlsplit(url).query)["reveal_phone_number"],["false"]);self.assertEqual(body,{"details":[{"id":"example"}]})
    def test_external_adapter_from_empty_database_end_to_end(self):
        # Exercise the actual subprocess, file contract and merge from source through contact export.
        plugin=self.root/"adapter.py"
        plugin.write_text("#!"+sys.executable+"\n"+"""import argparse,csv,os,json
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument("--queue");p.add_argument("--output-dir");a=p.parse_args()
assert os.environ["SOLUM_MAX_CREDITS"]=="0"
out=Path(a.output_dir)
with open(a.queue,newline="") as f:rows=list(csv.DictReader(f))
def emit(name,fields,data):
 with open(out/name,"w",newline="") as f:
  w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(data)
emit("accounts.csv",["account_id","name","website","source","states","specialties"],[dict(account_id=r["account_id"],name=r["company"],website="https://clinic"+r["account_id"]+".example.org",source="https://example.org/identity",states=r["states"],specialties=r["specialties"]) for r in rows])
emit("evidence.csv",["account_id","kind","detail","url"],[dict(account_id=r["account_id"],kind="fit_reviewed",detail="Fixture payer participation",url="https://example.org/payer") for r in rows])
emit("contacts.csv",["account_id","domain","name","title","email","email_status","source"],[dict(account_id=r["account_id"],domain="clinic"+r["account_id"]+".example.org",name="Alex Example",title="COO",email="alex@clinic"+r["account_id"]+".example.org",email_status="provider_valid",source="Fixture connector") for r in rows])
print(json.dumps({"credits_spent":0,"fixture":True}))
""")
        plugin.chmod(0o700)
        report=g.generate(self.db,17,"contact",["TX"],["aba"],self.root/"e2e.csv",max_queries=3,provider="external",provider_limit=17,plugin=plugin,fetch=self.fixture)
        self.assertEqual(report["exported"],17);self.assertFalse(report["source_errors"])
        self.assertEqual(len(self.read("e2e.csv")),17)
    def test_credit_ceiling_prevents_spend(self):
        self.candidate(1,True);a=self.db.execute("SELECT * FROM accounts").fetchone();calls=[]
        def mock(url,body,headers):
            calls.append(url)
            return {"error":False,"free":False,"results":[{"person":{"person_id":"p1","current_job_title":"COO"},"company":{"domain":"clinic1.example.org"}}],"pagination":{"total_page":1}}
        r=api.native_enrich(self.db,"prospeo",[a],1,mock,key="mock")
        self.assertEqual(len(calls),1);self.assertEqual(r["contacts"],0);self.assertEqual(r["credit_reserved_or_spent"],1)
    def test_no_paid_provider_without_explicit_budget(self):
        self.candidate(1,True)
        with self.assertRaises(ValueError):self.export(1,"contact",provider="apollo",provider_limit=1)
    def test_identity_property_on_randomized_duplicates(self):
        random.seed(11)
        for i in range(250):
            n=random.randrange(20);self.candidate(n+1,False,False)
        self.assertEqual(e.stats(self.db)["accounts"],20)
        self.assertEqual(self.export(20,max_queries=0)["exported"],20)
if __name__=="__main__":unittest.main(verbosity=2)
