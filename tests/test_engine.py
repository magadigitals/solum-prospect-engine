import csv, datetime as dt, io, json, os, sqlite3, sys, tempfile, unittest, zipfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import engine as e
import provider_bridge as pb
SOURCE="https://example.org/registry"
def sample(n,name=None,state="TX",code="103K00000X"):
    return {"number":str(1000000000+n),"enumeration_type":"NPI-2","basic":{"organization_name":name or "Clinic "+str(n),"status":"A"},"addresses":[{"address_purpose":"LOCATION","country_code":"US","state":state,"telephone_number":"555-0100"}],"taxonomies":[{"code":code}]}
class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.db=e.open_db(self.root/"test.sqlite")
    def tearDown(self):self.db.close();self.tmp.cleanup()
    def account(self,n=1,name=None,domain=None,**extras):
        return e.account(self.db,dict(name=name or "Clinic "+str(n),npi=str(1000000000+n),website=("https://"+domain) if domain else "",states="TX",specialties="aba",source=SOURCE,**extras))
    def qualified(self,n=1,domain="clinic.example.org"):
        a=self.account(n,domain=domain);e.add_evidence(self.db,a,"fit_reviewed","Confirmed insurance participation",SOURCE);self.db.commit();return a
    def export(self,name,stage="candidate",n=100,preview=False):
        self.db.commit();return e.export_rows(self.db,stage,n,self.root/name,preview)
    def contact(self,a,**kwargs):
        x=dict(name="Alex Example",title="Director of Operations",email="alex@clinic.example.org",email_status="provider_valid",source="Mock provider");x.update(kwargs)
        return e.add_contact(self.db,a,x)
    def test_npi_parser_rejects_type1_inactive_wrong_taxonomy_and_foreign(self):
        r=sample(1);self.assertEqual(e.npi_row(r,"aba")["specialties"],"aba")
        for key,value in [("enumeration_type","NPI-1"),("basic",{"organization_name":"Test","status":"D"}),("taxonomies",[{"code":"not-aba"}]),("addresses",[{"address_purpose":"LOCATION","country_code":"CA","state":"ON"}])]:
            bad=sample(1);bad[key]=value;self.assertIsNone(e.npi_row(bad,"aba"))
    def test_repeat_exports_100_each_no_overlap(self):
        for i in range(220):self.account(i)
        self.assertEqual(self.export("a.csv")["exported"],100);self.assertEqual(self.export("b.csv")["exported"],100)
        with open(self.root/"a.csv",encoding="utf-8-sig") as a,open(self.root/"b.csv",encoding="utf-8-sig") as b:
            self.assertFalse({r["account_id"] for r in csv.DictReader(a)}&{r["account_id"] for r in csv.DictReader(b)})
        self.assertEqual(self.export("c.csv")["shortfall"],80)
    def test_monthly_export_and_persistence(self):
        for i in range(2300):self.account(i)
        self.assertEqual(self.export("month.csv",n=2200)["exported"],2200)
        self.db.close();self.db=e.open_db(self.root/"test.sqlite")
        self.assertEqual(self.export("next.csv",n=2200)["exported"],100)
    def test_name_domain_and_npi_dedup(self):
        a=self.account(1,"Alpha LLC",domain="alpha.example.org")
        self.assertEqual(self.account(2,"Alpha Inc",domain="alpha.example.org"),a)
        self.assertEqual(self.account(3,"Alpha Downtown",domain="alpha.example.org"),a)
        self.assertEqual(e.stats(self.db)["accounts"],1)
    def test_reviewed_parent_alias(self):
        a=self.account(1,parent_id="ParentX");self.assertEqual(self.account(2,parent_id="ParentX"),a)
    def test_conflicting_identity_quarantined(self):
        self.account(1,"Alpha Inc",domain="alpha.example.org");self.account(2,"Beta Inc",domain="beta.example.org")
        self.assertIsNone(self.account(1,"Alpha Inc",domain="beta.example.org"))
        self.assertEqual(e.stats(self.db)["quarantined"],2)
    def test_fit_and_contact_export_are_strict(self):
        a=self.account(1,domain="clinic.example.org");self.contact(a)
        self.assertEqual(self.export("no.csv",stage="fit")["exported"],0)
        self.assertEqual(self.export("no2.csv",stage="contact")["exported"],0)
        e.add_evidence(self.db,a,"fit_reviewed","Confirmed payer participation",SOURCE)
        self.assertEqual(self.export("fit.csv",stage="contact")["exported"],1)
    def test_unknown_or_wrong_email_never_ready(self):
        a=self.qualified()
        for address,status in [("alex@wrong.example.org","valid"),("info@clinic.example.org","valid"),("alex@gmail.com","valid"),("alex@clinic.example.org","catch_all")]:
            self.contact(a,email=address,email_status=status)
        self.assertEqual(self.export("no.csv",stage="contact")["exported"],0)
    def test_unconfirmed_role_and_ambiguous_phone(self):
        a=self.qualified()
        self.assertFalse(self.contact(a,title="VP Operations (current role unconfirmed)"))
        self.contact(a,phone="555-0101",phone_type="mobile",phone_source=SOURCE)
        self.assertFalse(self.db.execute("SELECT phone FROM contacts").fetchone()[0])
    def test_stale_evidence_contact_excluded(self):
        a=self.account(1,domain="clinic.example.org");e.add_evidence(self.db,a,"fit_reviewed","old",SOURCE,"2020-01-01")
        self.contact(a);self.assertEqual(self.export("no.csv",stage="fit")["exported"],0)
        e.add_evidence(self.db,a,"fit_reviewed","new",SOURCE);self.db.execute("DELETE FROM contacts");self.contact(a,checked="2020-01-01")
        self.assertEqual(self.export("no2.csv",stage="contact")["exported"],0)
    def test_export_preview_does_not_consume_and_no_overwrite(self):
        self.account(1);self.assertEqual(self.export("preview.csv",preview=True)["exported"],1)
        self.assertEqual(e.stats(self.db)["exported"],0)
        with self.assertRaises(FileExistsError):self.export("preview.csv")
        self.assertEqual(self.export("final.csv")["exported"],1)
    def test_payer_mention_not_qualification(self):
        a=self.account(1,domain="clinic.example.org");e.add_evidence(self.db,a,"payer_web_candidate","Aetna mentioned",SOURCE)
        self.assertEqual(self.export("no.csv",stage="fit")["exported"],0)
        self.assertTrue(e.payer_text("We accept insurance including Aetna and Cigna."))
        self.assertFalse(e.payer_text("We do not accept insurance from Aetna."))
    def test_fhir_exact_identifier_required(self):
        a=self.account(1)
        mismatch={"resourceType":"Bundle","entry":[{"resource":{"resourceType":"Organization","active":True,"name":"Wrong","identifier":[{"system":"http://hl7.org/fhir/sid/us-npi","value":"9999999999"}]}}]}
        self.assertFalse(e.get_npd(self.db,"1000000001",lambda _:mismatch))
        match={"resourceType":"Bundle","entry":[{"resource":{"resourceType":"Organization","active":True,"name":"Correct","identifier":[{"system":"http://hl7.org/fhir/sid/us-npi","value":"1000000001"}],"telecom":[{"system":"url","value":"https://clinic.example.org"}]}}]}
        self.assertTrue(e.get_npd(self.db,"1000000001",lambda _:match));self.assertEqual(self.db.execute("SELECT domain FROM accounts").fetchone()[0],"clinic.example.org")
    def test_api_paging_dedupe_multi_state(self):
        calls=[]
        def fetch(u):
            q=e.up.parse_qs(e.up.urlsplit(u).query);calls.append(q)
            st=q["state"][0];return {"results":[sample(1 if st=="TX" else 2,state=st)]}
        report=e.discover(self.db,["TX","FL"],["aba"],100,fetch)
        self.assertEqual(e.stats(self.db)["accounts"],2);self.assertIn("FL:aba",report["coverage"]);self.assertTrue(calls)
    def test_job_board_public_only_and_signal(self):
        a=self.account(1)
        r=e.job_board(self.db,a,"greenhouse","clinic",lambda _ : {"jobs":[{"title":"Insurance Verification Specialist","content":"Role","absolute_url":"https://example.org/job"},{"title":"Receptionist","content":"No relevant terms","absolute_url":"https://example.org/other"}]})
        self.assertEqual(r["signal_matches"],1)
    def test_provider_neutral_mapping_and_domain_match(self):
        a=self.qualified()
        raw=self.root/"raw.csv";raw.write_text("Business,Given,Family,Role,Email,Status,Cell,Type\nclinic.example.org,Alex,Example,Director of Operations,alex@clinic.example.org,Verified,555-0100,mobile\n",encoding="utf-8")
        spec={"columns":{"domain":"Business","first_name":"Given","last_name":"Family","title":"Role","email":"Email","email_status":"Status","phone":"Cell","phone_type":"Type"},"defaults":{"source":"Mock new provider"},"status_map":{"verified":"provider_valid"}}
        normalized=self.root/"normalized.csv";self.assertEqual(pb.normalize(raw,spec,normalized),1)
        self.assertEqual(e.import_contacts(self.db,normalized)["accepted"],1)
        self.assertEqual(e.stats(self.db)["named_valid_work_email_accounts"],1)
        self.assertFalse(self.db.execute("SELECT phone FROM contacts").fetchone()[0])
    def test_payer_exact_active_affiliation(self):
        a=self.account(1)
        org={"resourceType":"Organization","id":"org1","active":True,"identifier":[{"system":"http://hl7.org/fhir/sid/us-npi","value":"1000000001"}]}
        valid={"resourceType":"OrganizationAffiliation","active":True,"participatingOrganization":{"reference":"Organization/org1"},"network":[{"reference":"Organization/network"}],"period":{"end":"9999-12-31"}}
        invalid=dict(valid,active=False)
        wrong=dict(valid,participatingOrganization={"reference":"Organization/other"})
        expired=dict(valid,period={"end":"2020-01-01"})
        def fixture(u):
            return {"resourceType":"Bundle","entry":[{"resource":r} for r in ([invalid,wrong,expired,valid] if "OrganizationAffiliation" in u else [org])]}
        result=e.payer_check(self.db,"1000000001","https://payer.example.org/fhir","Mock Payer",fixture)
        self.assertEqual(result["network_matches"],1);self.assertEqual(self.export("fit.csv",stage="fit")["exported"],1)
    def test_payer_listing_is_not_network_evidence(self):
        self.account(1)
        org={"resourceType":"Organization","id":"org1","active":True,"identifier":[{"system":"http://hl7.org/fhir/sid/us-npi","value":"1000000001"}]}
        def fixture(u):return {"resourceType":"Bundle","entry":[] if "OrganizationAffiliation" in u else [{"resource":org}]}
        self.assertFalse(e.payer_check(self.db,"1000000001","https://payer.example.org/fhir","Mock Payer",fixture)["matched"])
        self.assertEqual(self.export("no.csv",stage="fit")["exported"],0)
    def test_newer_negative_verification_overrides_old_provider_valid(self):
        a=self.qualified();self.contact(a,checked=e.now(),source="Provider")
        self.contact(a,checked=e.now(),source="Independent",email_status="catch_all")
        self.assertEqual(self.export("no.csv",stage="contact")["exported"],0)
        self.export("fit.csv",stage="fit")
        with open(self.root/"fit.csv",encoding="utf-8-sig") as f:self.assertNotIn(next(csv.DictReader(f))["email_status"],("valid","provider_valid"))
    def test_treg_adapter_contract_and_cost_stop(self):
        import treg_free as t
        a={"account_id":"1","domain":"clinic.example.org"}
        raw={"result":{"contacts":[{"full_name":"Alex Example","current_title":"COO","work_email":"alex@clinic.example.org","email_status":"VALID"},{"full_name":"Other Example","current_title":"CEO","work_email":"other@wrong.example.org","email_status":"VALID"}]},"_treg":{"charged_micro":0}}
        self.assertEqual(len(t.parse_response(raw,a)),1)
        raw["_treg"]["charged_micro"]=100
        with self.assertRaises(RuntimeError):t.parse_response(raw,a)
        with self.assertRaises(RuntimeError):t.parse_response({"status_code":429},a)
    def test_queue_nonconsuming(self):
        self.account(1,domain="clinic.example.org")
        self.account(2)
        self.db.commit()
        self.assertEqual(e.enrichment_queue(self.db,self.root/"contacts.csv",100,"contacts")["queued"],1)
        self.assertEqual(e.enrichment_queue(self.db,self.root/"websites.csv",100,"website")["queued"],1)
        self.assertEqual(e.stats(self.db)["exported"],0)
    def test_deactivation_excludes_known_organization_from_export(self):
        a=self.account(1)
        data=self.root/"deactivated.csv";data.write_text("NPI,NPI Deactivation Date\n1000000001,12/29/2026\n")
        self.assertEqual(e.apply_deactivations(self.db,data)["known_npis_marked_deactivated"],1)
        self.assertEqual(self.export("no.csv")["exported"],0)
        e.account(self.db,dict(name="Clinic 1",npi="1000000001",npi_status="A",source=SOURCE))
        self.assertEqual(self.export("reactivated.csv")["exported"],1)
    def test_cursor_advances_between_runs_and_refresh_is_idempotent(self):
        seen=[]
        def fixture(u):
            q=e.up.parse_qs(e.up.urlsplit(u).query);start=int(q["skip"][0]);limit=int(q["limit"][0]);seen.append(start)
            return {"results":[sample(i+1) for i in range(start,start+limit)]}
        e.discover(self.db,["TX"],["aba"],100,fixture)
        # Second run resumes after previous page, not from zero.
        e.discover(self.db,["TX"],["aba"],100,fixture)
        self.assertEqual(seen,[0,100]);self.assertEqual(e.stats(self.db)["accounts"],200)
        e.discover(self.db,["TX"],["aba"],100,fixture,refresh=True)
        self.assertEqual(seen[-1],0);self.assertEqual(e.stats(self.db)["accounts"],200)
    def test_nested_json_provider_response(self):
        a=self.qualified()
        raw=self.root/"response.json";raw.write_text(json.dumps({"data":{"people":[{"full_name":"Alex Example","job_title":"COO","company":{"domain":"clinic.example.org"},"work":{"email":"alex@clinic.example.org","status":"VERIFIED"}},{"full_name":"Other Example","job_title":"CEO","company":{"domain":"clinic.example.org"},"work":{"email":"private@gmail.com","status":"VERIFIED"}}]}}))
        mapping={"columns":{"name":"full_name","title":"job_title","domain":"company.domain","email":"work.email","email_status":"work.status"},"defaults":{"source":"Mock API"},"status_map":{"verified":"provider_valid"}}
        out=self.root/"normalized.csv";self.assertEqual(pb.normalize(raw,mapping,out,"json","data.people"),2)
        self.assertEqual(e.import_contacts(self.db,out)["accepted"],2);self.assertEqual(e.stats(self.db)["named_valid_work_email_accounts"],1)
        with open(out,encoding="utf-8-sig") as f:self.assertNotIn("private@gmail.com",f.read())
    def test_provider_mapping_schema_error_does_not_leave_output(self):
        raw=self.root/"bad.csv";raw.write_text("Company\nFoo\n")
        out=self.root/"out.csv"
        with self.assertRaises(ValueError):pb.normalize(raw,{"columns":{"email":"Missing Email"}},out)
        self.assertFalse(out.exists())
    def test_csv_formula_escape(self):self.assertEqual(e.safe_cell("=1+1"),"'=1+1")
    def test_bulk_zip_streaming(self):
        file=self.root/"test.zip";fields=["Entity Type Code","Provider Organization Name (Legal Business Name)","Provider Business Practice Location Address State Name","Healthcare Provider Taxonomy Code_1","NPI","NPI Deactivation Date","NPI Reactivation Date"]
        buffer=io.StringIO();w=csv.DictWriter(buffer,fieldnames=fields);w.writeheader();w.writerow(dict(zip(fields,["2","Bulk Clinic","FL","103K00000X","1234567890","",""])));w.writerow(dict(zip(fields,["2","Old Clinic","FL","103K00000X","1234567891","01/01/2020",""])))
        with zipfile.ZipFile(file,"w") as z:z.writestr("npidata_pfile_test.csv",buffer.getvalue())
        self.assertEqual(e.import_bulk(self.db,file,["FL"],["aba"])["matched_bulk_records"],1)
if __name__=="__main__":unittest.main(verbosity=2)
