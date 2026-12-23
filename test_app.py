"""End-to-end verification tests for Smart Assignment Submission System."""

import base64
import os
import unittest

from app import app
from seed import _draw_synthetic_handwriting_page, seed_database


class SmartAssignmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        seed_database(force=True)

    @classmethod
    def tearDownClass(cls):
        # Leave database in clean demo state after tests
        seed_database(force=True)

    def test_01_public_web_mobile_and_pwa_routes(self):
        client = app.test_client()
        for path in ("/", "/mobile", "/student/login", "/student/register", "/faculty/login", "/manifest.webmanifest", "/sw.js"):
            res = client.get(path)
            self.assertEqual(res.status_code, 200, f"Route {path} returned {res.status_code}")

    def test_02_targeted_branch_section_visibility_and_isolation(self):
        # II MCA - Section A sees DevOps - Unit 1
        c_mca_a = app.test_client()
        r = c_mca_a.post("/api/student/login", json={"identifier": "24MCA001", "password": "student123"})
        self.assertEqual(r.status_code, 200)
        res_a = c_mca_a.get("/api/student/assignments").get_json()
        titles_a = [a["title"] for a in res_a["assignments"]]
        self.assertIn("DevOps – Unit 1", titles_a)

        devops_id = next(a["id"] for a in res_a["assignments"] if a["title"] == "DevOps – Unit 1")

        # II MCA - Section B must NOT see DevOps - Unit 1
        c_mca_b = app.test_client()
        c_mca_b.post("/api/student/login", json={"identifier": "24MCA101", "password": "student123"})
        res_b = c_mca_b.get("/api/student/assignments").get_json()
        self.assertEqual(res_b["assignments"], [])
        # Cross-section question download blocked with 403
        q_res_b = c_mca_b.get(f"/api/assignments/{devops_id}/question")
        self.assertEqual(q_res_b.status_code, 403)

        # II BCA - Section A sees Python Basics, NOT DevOps - Unit 1
        c_bca_a = app.test_client()
        c_bca_a.post("/api/student/login", json={"identifier": "24BCA001", "password": "student123"})
        res_bca = c_bca_a.get("/api/student/assignments").get_json()
        titles_bca = [a["title"] for a in res_bca["assignments"]]
        self.assertIn("Python Basics – Assignment 1", titles_bca)
        self.assertNotIn("DevOps – Unit 1", titles_bca)

    def test_03_deadline_enforcement_blocks_late_submission(self):
        client = app.test_client()
        client.post("/api/student/login", json={"identifier": "24MCA001", "password": "student123"})
        assignments = client.get("/api/student/assignments").get_json()["assignments"]
        closed_a = next(a for a in assignments if a["is_past_deadline"])

        img_b64 = base64.b64encode(_draw_synthetic_handwriting_page("slanted_compact", 555)).decode()
        res = client.post(
            f"/api/student/assignments/{closed_a['id']}/submit",
            json={"base64_pages": [f"data:image/jpeg;base64,{img_b64}"], "enhance_scan": True},
        )
        self.assertEqual(res.status_code, 403)
        self.assertIn("deadline", res.get_json()["error"].lower())

    def test_04_scan_to_pdf_submission_and_ai_handwriting_similarity(self):
        # 24MCA001 submits 2 scanned pages in 'slanted_compact' style (same style as 24MCA003, different seed/words)
        stu_client = app.test_client()
        stu_client.post("/api/student/login", json={"identifier": "24MCA001", "password": "student123"})
        assignments = stu_client.get("/api/student/assignments").get_json()["assignments"]
        devops_a = next(a for a in assignments if a["title"] == "DevOps – Unit 1")

        page1 = base64.b64encode(_draw_synthetic_handwriting_page("slanted_compact", 701)).decode()
        page2 = base64.b64encode(_draw_synthetic_handwriting_page("slanted_compact", 702)).decode()
        sub_res = stu_client.post(
            f"/api/student/assignments/{devops_a['id']}/submit",
            json={
                "base64_pages": [f"data:image/jpeg;base64,{page1}", f"data:image/jpeg;base64,{page2}"],
                "enhance_scan": True,
            },
        )
        self.assertEqual(sub_res.status_code, 201, sub_res.get_data(as_text=True))
        sub_json = sub_res.get_json()
        self.assertEqual(sub_json["page_count"], 2)

        # Faculty runs AI Handwriting Similarity
        fac_client = app.test_client()
        fac_login = fac_client.post("/api/faculty/login", json={"identifier": "FAC001", "password": "faculty123"})
        self.assertEqual(fac_login.status_code, 200)

        ai_res = fac_client.post(f"/api/faculty/assignments/{devops_a['id']}/analyze-handwriting", json={"threshold": 75})
        self.assertEqual(ai_res.status_code, 200, ai_res.get_data(as_text=True))
        ai_data = ai_res.get_json()
        self.assertEqual(ai_data["pairs_analyzed"], 3)

        details = fac_client.get(f"/api/faculty/assignments/{devops_a['id']}/details").get_json()
        reports = details["similarity_reports"]
        self.assertEqual(len(reports), 3)

        # Find pair 24MCA001 vs 24MCA003 (same handwriting style) and 24MCA001 vs 24MCA002 (different style)
        pair_same = next(r for r in reports if {r["roll_a"], r["roll_b"]} == {"24MCA001", "24MCA003"})
        pair_diff = next(r for r in reports if {r["roll_a"], r["roll_b"]} == {"24MCA001", "24MCA002"})
        print(f"Similarity same-style (24MCA001 vs 24MCA003): {pair_same['similarity_score']}%")
        print(f"Similarity diff-style (24MCA001 vs 24MCA002): {pair_diff['similarity_score']}%")
        self.assertGreater(pair_same["similarity_score"], pair_diff["similarity_score"])
        self.assertGreaterEqual(pair_same["similarity_score"], 75.0)
        self.assertEqual(pair_same["is_flagged"], 1)

        # Evaluate submission
        eval_res = fac_client.post(
            f"/api/faculty/submissions/{sub_json['submission_id']}/evaluate",
            json={"marks": 18, "remarks": "Good diagram and clear explanation"},
        )
        self.assertEqual(eval_res.status_code, 200)

        # Mark similarity report reviewed
        rev_res = fac_client.post(
            f"/api/faculty/similarity/{pair_same['id']}/review",
            json={"reviewed": True, "review_note": "Verified with student in class."},
        )
        self.assertEqual(rev_res.status_code, 200)

    def test_05_excel_and_pdf_reports(self):
        import io
        import openpyxl
        import pymupdf

        fac_client = app.test_client()
        self.assertEqual(
            fac_client.post("/api/faculty/login", json={"identifier": "FAC001", "password": "faculty123"}).status_code,
            200,
        )
        dash = fac_client.get("/api/faculty/dashboard").get_json()
        assign_id = dash["assignments"][0]["id"]

        # 1. Overview Excel
        ov_xlsx = fac_client.get("/api/faculty/reports/overview?format=excel")
        self.assertEqual(ov_xlsx.status_code, 200)
        wb = openpyxl.load_workbook(io.BytesIO(ov_xlsx.data))
        self.assertIn("Assignments Summary", wb.sheetnames)
        self.assertIn("Registered Students", wb.sheetnames)

        # 2. Overview PDF
        ov_pdf = fac_client.get("/api/faculty/reports/overview?format=pdf")
        self.assertEqual(ov_pdf.status_code, 200)
        with pymupdf.open(stream=ov_pdf.data, filetype="pdf") as doc:
            self.assertGreaterEqual(doc.page_count, 1)

        # 3. Per-Assignment Excel
        a_xlsx = fac_client.get(f"/api/faculty/assignments/{assign_id}/report?format=excel")
        self.assertEqual(a_xlsx.status_code, 200)
        wb2 = openpyxl.load_workbook(io.BytesIO(a_xlsx.data))
        self.assertIn("Submissions & Marks", wb2.sheetnames)
        self.assertIn("AI Handwriting Similarity", wb2.sheetnames)

        # 4. Per-Assignment PDF (full & similarity scope)
        a_pdf = fac_client.get(f"/api/faculty/assignments/{assign_id}/report?format=pdf")
        self.assertEqual(a_pdf.status_code, 200)
        with pymupdf.open(stream=a_pdf.data, filetype="pdf") as doc:
            self.assertGreaterEqual(doc.page_count, 1)

        sim_pdf = fac_client.get(f"/api/faculty/assignments/{assign_id}/report?format=pdf&scope=similarity")
        self.assertEqual(sim_pdf.status_code, 200)
        with pymupdf.open(stream=sim_pdf.data, filetype="pdf") as doc:
            self.assertGreaterEqual(doc.page_count, 1)

    def test_06_duplicate_document_rejected_and_reupload(self):
        import io

        # Register a second student (24MCA004) in II MCA - Section A
        stu2 = app.test_client()
        reg_res = stu2.post(
            "/api/student/register",
            json={
                "name": "Kiran Rao",
                "roll_number": "24MCA004",
                "email": "kiran@vemu.edu",
                "password": "student123",
                "department": "Computer Applications(BCA)(MCA)",
                "branch": "MCA",
                "academic_year": "II MCA",
                "section": "A",
            },
        )
        self.assertEqual(reg_res.status_code, 201)

        # Find DevOps - Unit 1 (already has submissions from 24MCA002, 24MCA003, and 24MCA001 from test_04)
        assignments = stu2.get("/api/student/assignments").get_json()["assignments"]
        devops_a = next(a for a in assignments if a["title"] == "DevOps – Unit 1")

        # 1. 24MCA004 attempts to upload the SAME scanned page that 24MCA001 submitted in test_04 (seed 701)
        dup_img_b64 = base64.b64encode(_draw_synthetic_handwriting_page("slanted_compact", 701)).decode()
        dup_res = stu2.post(
            f"/api/student/assignments/{devops_a['id']}/submit",
            json={"base64_pages": [f"data:image/jpeg;base64,{dup_img_b64}"], "enhance_scan": False},
        )
        self.assertEqual(dup_res.status_code, 409)
        dup_json = dup_res.get_json()
        self.assertTrue(dup_json.get("duplicate_detected"))
        self.assertTrue(dup_json.get("reupload_required"))

        # 2. 24MCA004 attempts to upload 24MCA002's submitted PDF directly as a .pdf file
        stu_a = app.test_client()
        stu_a.post("/api/student/login", json={"identifier": "24MCA002", "password": "student123"})
        a_list = stu_a.get("/api/student/assignments").get_json()["assignments"]
        sub_id_2 = next(a["submission_id"] for a in a_list if a["id"] == devops_a["id"])
        pdf_bytes = stu_a.get(f"/api/submissions/{sub_id_2}/pdf").data

        dup_pdf_res = stu2.post(
            f"/api/student/assignments/{devops_a['id']}/submit",
            data={"pdf_file": (io.BytesIO(pdf_bytes), "copied.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(dup_pdf_res.status_code, 409)
        self.assertTrue(dup_pdf_res.get_json().get("duplicate_detected"))

        # 3. 24MCA004 re-uploads their own original document (seed 888) -> ACCEPTED
        orig_img_b64 = base64.b64encode(_draw_synthetic_handwriting_page("upright_bold", 888)).decode()
        ok_res = stu2.post(
            f"/api/student/assignments/{devops_a['id']}/submit",
            json={"base64_pages": [f"data:image/jpeg;base64,{orig_img_b64}"], "enhance_scan": True},
        )
        self.assertEqual(ok_res.status_code, 201, ok_res.get_data(as_text=True))

        # 4. Student can re-upload their own un-evaluated submission (replace=True) before deadline
        new_orig_b64 = base64.b64encode(_draw_synthetic_handwriting_page("upright_bold", 889)).decode()
        rep_res = stu2.post(
            f"/api/student/assignments/{devops_a['id']}/submit",
            json={"base64_pages": [f"data:image/jpeg;base64,{new_orig_b64}"], "enhance_scan": True, "replace": True},
        )
        self.assertEqual(rep_res.status_code, 201, rep_res.get_data(as_text=True))

    def test_07_faculty_login_assignment_isolation(self):
        # Register second faculty FAC0025
        fac2 = app.test_client()
        reg_f2 = fac2.post(
            "/api/faculty/register",
            json={
                "name": "Prof. Anitha",
                "faculty_code": "FAC0025",
                "email": "anitha@vemu.edu",
                "password": "faculty123",
                "department": "Computer Applications(BCA)(MCA)",
                "designation": "Assistant Professor",
            },
        )
        self.assertEqual(reg_f2.status_code, 201)

        # FAC0025 has 0 assignments initially (must NOT see FAC001's seeded assignments)
        dash2 = fac2.get("/api/faculty/dashboard").get_json()
        self.assertEqual(dash2["assignments"], [])
        self.assertEqual(dash2["summary"]["assignments_posted"], 0)

        # FAC001 has their 3 seeded assignments
        fac1 = app.test_client()
        fac1.post("/api/faculty/login", json={"identifier": "FAC001", "password": "faculty123"})
        dash1 = fac1.get("/api/faculty/dashboard").get_json()
        self.assertEqual(len(dash1["assignments"]), 3)
        fac1_assign_id = dash1["assignments"][0]["id"]

        # FAC0025 cannot view/delete/analyze FAC001's assignment
        self.assertEqual(fac2.get(f"/api/faculty/assignments/{fac1_assign_id}/details").status_code, 404)
        self.assertEqual(fac2.delete(f"/api/faculty/assignments/{fac1_assign_id}").status_code, 404)

        # FAC0025 posts a new assignment for II MCA - Section B
        create_res = fac2.post(
            "/api/faculty/assignments",
            json={
                "title": "DBMS Normalization",
                "subject_name": "Database Systems",
                "description": "Solve 3NF and BCNF problems.",
                "department": "Computer Applications(BCA)(MCA)",
                "branch": "MCA",
                "academic_year": "II MCA",
                "section": "B",
                "deadline": "2027-01-15T17:00",
                "max_marks": 20,
            },
        )
        self.assertEqual(create_res.status_code, 201)

        # FAC0025 sees ONLY DBMS Normalization; FAC001 still sees ONLY their 3 assignments
        dash2_after = fac2.get("/api/faculty/dashboard").get_json()
        self.assertEqual([a["title"] for a in dash2_after["assignments"]], ["DBMS Normalization"])
        dash1_after = fac1.get("/api/faculty/dashboard").get_json()
        self.assertNotIn("DBMS Normalization", [a["title"] for a in dash1_after["assignments"]])

        # Student 24MCA101 (II MCA - Sec B) sees DBMS Normalization; 24MCA001 (II MCA - Sec A) does NOT
        stu_b = app.test_client()
        stu_b.post("/api/student/login", json={"identifier": "24MCA101", "password": "student123"})
        titles_b = [a["title"] for a in stu_b.get("/api/student/assignments").get_json()["assignments"]]
        self.assertEqual(titles_b, ["DBMS Normalization"])

        stu_a = app.test_client()
        stu_a.post("/api/student/login", json={"identifier": "24MCA001", "password": "student123"})
        titles_a = [a["title"] for a in stu_a.get("/api/student/assignments").get_json()["assignments"]]
        self.assertNotIn("DBMS Normalization", titles_a)

    def test_08_multi_section_assignment_distribution(self):
        fac1 = app.test_client()
        fac1.post("/api/faculty/login", json={"identifier": "FAC001", "password": "faculty123"})

        res = fac1.post(
            "/api/faculty/assignments",
            json={
                "title": "Software Engineering – Multi-Section",
                "subject_name": "Software Engineering",
                "description": "Assigned to both Section A and Section B of II MCA.",
                "department": "Computer Applications(BCA)(MCA)",
                "branch": "MCA",
                "academic_year": "II MCA",
                "sections": ["A", "B"],
                "deadline": "2027-01-20T17:00",
                "max_marks": 20,
            },
        )
        self.assertEqual(res.status_code, 201, res.get_data(as_text=True))
        multi_id = res.get_json()["assignment_id"]

        # Roster includes both Section A (24MCA001..004) and Section B (24MCA101)
        details = fac1.get(f"/api/faculty/assignments/{multi_id}/details").get_json()
        self.assertEqual(details["assignment"]["section"], "A,B")
        roster_rolls = {r["roll_number"] for r in details["roster"]}
        self.assertIn("24MCA001", roster_rolls)
        self.assertIn("24MCA101", roster_rolls)

        # Both II MCA Sec A and II MCA Sec B see the assignment; II BCA Sec A does not
        for roll in ("24MCA001", "24MCA101"):
            sc = app.test_client()
            sc.post("/api/student/login", json={"identifier": roll, "password": "student123"})
            titles = [a["title"] for a in sc.get("/api/student/assignments").get_json()["assignments"]]
            self.assertIn("Software Engineering – Multi-Section", titles)

        sc_bca = app.test_client()
        sc_bca.post("/api/student/login", json={"identifier": "24BCA001", "password": "student123"})
        titles_bca = [a["title"] for a in sc_bca.get("/api/student/assignments").get_json()["assignments"]]
        self.assertNotIn("Software Engineering – Multi-Section", titles_bca)

    def test_09_all_departments_branches_and_manual_sections(self):
        client = app.test_client()
        cat_res = client.get("/api/catalog").get_json()
        catalog = cat_res["catalog"]
        self.assertEqual(cat_res["sections"], ["A", "B", "C", "D", "E", "F"])

        expected_depts = {
            "Computer Science and Engineering",
            "Electronics and Communication Engineering (ECE)",
            "Electrical and Electronics Engineering (EEE)",
            "Mechanical Engineering (ME)",
            "Civil Engineering (CE)",
            "Master of Business Administration (MBA)",
            "Bachelor of Business Administration(BBA)",
            "Computer Applications(BCA)(MCA)",
        }
        self.assertEqual(set(catalog.keys()), expected_depts)

        all_branches = set()
        for branches in catalog.values():
            all_branches.update(branches.keys())
        self.assertEqual(
            all_branches,
            {"CSE", "AI&ML", "AI", "AI&DS", "CSIT", "ECE", "EEE", "ME", "CE", "BCA", "MCA", "BBA", "MBA"},
        )

        # CSE allied faculty creates assignment for AI&ML with sections A, D, F and manual section G
        fac_cse = app.test_client()
        self.assertEqual(
            fac_cse.post(
                "/api/faculty/register",
                json={
                    "name": "Prof. S. Reddy",
                    "faculty_code": "FACCSE01",
                    "email": "sreddy@vemu.edu",
                    "password": "faculty123",
                    "department": "Computer Science and Engineering",
                },
            ).status_code,
            201,
        )
        post_res = fac_cse.post(
            "/api/faculty/assignments",
            json={
                "title": "Neural Networks – Lab 1",
                "subject_name": "Deep Learning",
                "description": "Assigned to sections A, D, F, and custom G.",
                "department": "Computer Science and Engineering",
                "branch": "AI&ML",
                "academic_year": "II Year",
                "sections": ["A", "D", "F", "G"],
                "deadline": "2027-02-01T17:00",
                "max_marks": 20,
            },
        )
        self.assertEqual(post_res.status_code, 201)

        # Student in AI&ML II Year manual section G sees it; student in section B does NOT
        stu_g = app.test_client()
        self.assertEqual(
            stu_g.post(
                "/api/student/register",
                json={
                    "name": "Student G",
                    "roll_number": "24AIMLG01",
                    "email": "aimlg@vemu.edu",
                    "password": "student123",
                    "department": "Computer Science and Engineering",
                    "branch": "AI&ML",
                    "academic_year": "II Year",
                    "section": "G",
                },
            ).status_code,
            201,
        )
        titles_g = [a["title"] for a in stu_g.get("/api/student/assignments").get_json()["assignments"]]
        self.assertIn("Neural Networks – Lab 1", titles_g)

        stu_b = app.test_client()
        stu_b.post(
            "/api/student/register",
            json={
                "name": "Student B",
                "roll_number": "24AIMLB01",
                "email": "aimlb@vemu.edu",
                "password": "student123",
                "department": "Computer Science and Engineering",
                "branch": "AI&ML",
                "academic_year": "II Year",
                "section": "B",
            },
        )
        titles_b = [a["title"] for a in stu_b.get("/api/student/assignments").get_json()["assignments"]]
        self.assertNotIn("Neural Networks – Lab 1", titles_b)

    def test_10_faculty_verification_status_workflow(self):
        # Use Python Basics - Assignment 1 (II BCA - Sec A, 24BCA001 has not uploaded yet)
        stu_bca = app.test_client()
        self.assertEqual(stu_bca.post("/api/student/login", json={"identifier": "24BCA001", "password": "student123"}).status_code, 200)
        res1 = stu_bca.get("/api/student/assignments").get_json()
        py_a = next(a for a in res1["assignments"] if a["title"] == "Python Basics – Assignment 1")
        # 1. Before upload -> Not Submitted
        self.assertEqual(py_a["display_state"], "not_submitted")
        self.assertEqual(res1["stats"]["not_submitted"], 1)
        self.assertEqual(res1["stats"]["pending"], 0)
        self.assertEqual(res1["stats"]["submitted"], 0)

        # 2. Student uploads -> Pending Verification (NOT yet 'submitted')
        img_b64 = base64.b64encode(_draw_synthetic_handwriting_page("upright_bold", 910)).decode()
        up_res = stu_bca.post(
            f"/api/student/assignments/{py_a['id']}/submit",
            json={"base64_pages": [f"data:image/jpeg;base64,{img_b64}"], "enhance_scan": True},
        )
        self.assertEqual(up_res.status_code, 201)
        sub_id = up_res.get_json()["submission_id"]

        res2 = stu_bca.get("/api/student/assignments").get_json()
        py_a2 = next(a for a in res2["assignments"] if a["id"] == py_a["id"])
        self.assertEqual(py_a2["display_state"], "pending")
        self.assertFalse(py_a2["is_verified"])
        self.assertEqual(res2["stats"]["pending"], 1)
        self.assertEqual(res2["stats"]["submitted"], 0)

        # Faculty sees 1 pending_count, 0 submitted_count, 0 not_submitted_count
        fac = app.test_client()
        fac.post("/api/faculty/login", json={"identifier": "FAC001", "password": "faculty123"})
        f_dash = fac.get("/api/faculty/dashboard").get_json()
        f_py = next(a for a in f_dash["assignments"] if a["id"] == py_a["id"])
        self.assertEqual(f_py["pending_count"], 1)
        self.assertEqual(f_py["submitted_count"], 0)
        self.assertEqual(f_py["not_submitted_count"], 0)

        # 3. Faculty verifies (verify_only=True) -> now shows as 'submitted' for both student and faculty!
        ver_res = fac.post(f"/api/faculty/submissions/{sub_id}/evaluate", json={"verify_only": True})
        self.assertEqual(ver_res.status_code, 200)

        res3 = stu_bca.get("/api/student/assignments").get_json()
        py_a3 = next(a for a in res3["assignments"] if a["id"] == py_a["id"])
        self.assertEqual(py_a3["display_state"], "submitted")
        self.assertTrue(py_a3["is_verified"])
        self.assertEqual(res3["stats"]["pending"], 0)
        self.assertEqual(res3["stats"]["submitted"], 1)

        f_dash2 = fac.get("/api/faculty/dashboard").get_json()
        f_py2 = next(a for a in f_dash2["assignments"] if a["id"] == py_a["id"])
        self.assertEqual(f_py2["pending_count"], 0)
        self.assertEqual(f_py2["submitted_count"], 1)

    def test_11_faculty_edit_assignment(self):
        fac1 = app.test_client()
        fac1.post("/api/faculty/login", json={"identifier": "FAC001", "password": "faculty123"})
        dash1 = fac1.get("/api/faculty/dashboard").get_json()
        target_a = next(a for a in dash1["assignments"] if a["title"] == "DevOps – Unit 1")

        # Another faculty (FAC0025 from test_07) cannot edit FAC001's assignment
        fac2 = app.test_client()
        fac2.post("/api/faculty/login", json={"identifier": "FAC0025", "password": "faculty123"})
        forbid_res = fac2.put(
            f"/api/faculty/assignments/{target_a['id']}",
            json={
                "title": "Hijacked Title",
                "subject_name": "DevOps",
                "description": "Nope",
                "department": target_a["department"],
                "branch": target_a["branch"],
                "academic_year": target_a["academic_year"],
                "sections": ["A"],
                "deadline": "2027-03-01T17:00",
                "max_marks": 25,
            },
        )
        self.assertEqual(forbid_res.status_code, 404)

        # FAC001 updates title, max_marks, and adds Section B alongside A
        upd_res = fac1.put(
            f"/api/faculty/assignments/{target_a['id']}",
            json={
                "title": "DevOps – Unit 1 (Updated)",
                "subject_name": "DevOps & CI/CD",
                "description": "Updated instructions including Section B.",
                "department": target_a["department"],
                "branch": target_a["branch"],
                "academic_year": target_a["academic_year"],
                "sections": ["A", "B"],
                "deadline": "2027-03-01T17:00",
                "max_marks": 30,
            },
        )
        self.assertEqual(upd_res.status_code, 200, upd_res.get_data(as_text=True))

        # Verify updated values for FAC001 and visibility for II MCA - Sec B student (24MCA101)
        details = fac1.get(f"/api/faculty/assignments/{target_a['id']}/details").get_json()
        self.assertEqual(details["assignment"]["title"], "DevOps – Unit 1 (Updated)")
        self.assertEqual(details["assignment"]["section"], "A,B")
        self.assertEqual(details["assignment"]["max_marks"], 30)

        stu_b = app.test_client()
        stu_b.post("/api/student/login", json={"identifier": "24MCA101", "password": "student123"})
        titles_b = [a["title"] for a in stu_b.get("/api/student/assignments").get_json()["assignments"]]
        self.assertIn("DevOps – Unit 1 (Updated)", titles_b)

    def test_12_verify_then_save_marks_persistence(self):
        fac = app.test_client()
        fac.post("/api/faculty/login", json={"identifier": "FAC001", "password": "faculty123"})
        dash = fac.get("/api/faculty/dashboard").get_json()
        devops_a = next(a for a in dash["assignments"] if "DevOps" in a["title"])

        details0 = fac.get(f"/api/faculty/assignments/{devops_a['id']}/details").get_json()
        sub_row = next(r for r in details0["roster"] if r["submission_id"])
        sub_id = sub_row["submission_id"]

        # Step 1: Verify first without marks -> status 'verified'
        v_res = fac.post(f"/api/faculty/submissions/{sub_id}/evaluate", json={"verify_only": True})
        self.assertEqual(v_res.status_code, 200, v_res.get_data(as_text=True))

        # Step 2: Enter marks after verifying and click Save -> marks persisted in DB & roster
        s_res = fac.post(
            f"/api/faculty/submissions/{sub_id}/evaluate",
            json={"marks": "19", "remarks": "Well written"},
        )
        self.assertEqual(s_res.status_code, 200, s_res.get_data(as_text=True))
        self.assertEqual(s_res.get_json()["marks"], 19)

        details1 = fac.get(f"/api/faculty/assignments/{devops_a['id']}/details").get_json()
        updated_row = next(r for r in details1["roster"] if r["submission_id"] == sub_id)
        self.assertEqual(updated_row["marks"], 19)
        self.assertEqual(updated_row["remarks"], "Well written")
        self.assertEqual(updated_row["display_status"], "submitted")
        self.assertTrue(updated_row["is_verified"])

        # Step 3: Save remarks alone on an already-verified/evaluated submission preserves existing marks
        rem_res = fac.post(
            f"/api/faculty/submissions/{sub_id}/evaluate",
            json={"marks": "", "remarks": "Neat presentation"},
        )
        self.assertEqual(rem_res.status_code, 200, rem_res.get_data(as_text=True))
        details2 = fac.get(f"/api/faculty/assignments/{devops_a['id']}/details").get_json()
        row2 = next(r for r in details2["roster"] if r["submission_id"] == sub_id)
        self.assertEqual(row2["marks"], 19)
        self.assertEqual(row2["remarks"], "Neat presentation")

        # Step 4: Verify with pre-filled marks/remarks stores marks immediately instead of discarding them
        v2_res = fac.post(
            f"/api/faculty/submissions/{sub_id}/evaluate",
            json={"verify_only": True, "marks": "20", "remarks": "Verified with marks"},
        )
        self.assertEqual(v2_res.status_code, 200, v2_res.get_data(as_text=True))
        details3 = fac.get(f"/api/faculty/assignments/{devops_a['id']}/details").get_json()
        row3 = next(r for r in details3["roster"] if r["submission_id"] == sub_id)
        self.assertEqual(row3["marks"], 20)
        self.assertEqual(row3["remarks"], "Verified with marks")

    def test_13_bearer_token_auth_and_netlify_static_build(self):
        from build_netlify import DIST_DIR, build_netlify_bundle

        anon = app.test_client()
        health = anon.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertTrue(health.get_json()["ok"])

        # Login returns Bearer token usable without cookies (Netlify -> Render cross-origin)
        login_res = anon.post(
            "/api/faculty/login",
            json={"identifier": "FAC001", "password": "faculty123"},
        )
        self.assertEqual(login_res.status_code, 200)
        token = login_res.get_json().get("token")
        self.assertTrue(token)

        cookieless = app.test_client()
        self.assertEqual(cookieless.get("/api/faculty/dashboard").status_code, 401)
        dash_ok = cookieless.get(
            "/api/faculty/dashboard",
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(dash_ok.status_code, 200)
        self.assertEqual(dash_ok.get_json()["faculty"]["faculty_code"], "FAC001")

        # Query token enables direct <a href> PDF/Excel downloads without third-party cookies
        rpt = cookieless.get(f"/api/faculty/reports/overview?format=pdf&token={token}")
        self.assertEqual(rpt.status_code, 200)
        self.assertIn("application/pdf", rpt.content_type)

        # Build static Netlify bundle cleanly with zero leftover Jinja template tags
        count = build_netlify_bundle()
        self.assertGreaterEqual(count, 8)
        for rel in (
            "index.html",
            "mobile/index.html",
            "student/login/index.html",
            "student/register/index.html",
            "student/dashboard/index.html",
            "faculty/login/index.html",
            "faculty/register/index.html",
            "faculty/dashboard/index.html",
            "static/js/config.js",
            "static/js/common.js",
            "manifest.webmanifest",
            "sw.js",
        ):
            fp = os.path.join(DIST_DIR, rel)
            self.assertTrue(os.path.exists(fp), f"Missing Netlify build artifact: {rel}")
            if rel.endswith(".html"):
                with open(fp, "r", encoding="utf-8") as fh:
                    html = fh.read()
                self.assertNotIn("{{", html, f"Unrendered Jinja expression in {rel}")
                self.assertNotIn("{%", html, f"Unrendered Jinja block in {rel}")

    def test_14_firebase_store_adapter(self):
        from store import FirebaseStore

        # Minimal in-memory Firestore + Storage doubles to test FirebaseStore logic
        class FakeSnap:
            def __init__(self, doc_id, data):
                self.id = str(doc_id)
                self._data = dict(data) if data is not None else None
                self.exists = data is not None

            def to_dict(self):
                return dict(self._data) if self._data is not None else None

        class FakeDocRef:
            def __init__(self, col_dict, doc_id):
                self._col = col_dict
                self.id = str(doc_id)

            def get(self, transaction=None):
                return FakeSnap(self.id, self._col.get(self.id))

            def set(self, data):
                self._col[self.id] = dict(data)

            def update(self, updates):
                if self.id in self._col:
                    self._col[self.id].update(updates)

            def delete(self):
                self._col.pop(self.id, None)

        class FakeQuery:
            def __init__(self, col_dict, filters=None, lim=None):
                self._col = col_dict
                self._filters = filters or []
                self._lim = lim

            def where(self, filter=None):
                return FakeQuery(self._col, [*self._filters, (filter.field_path, filter.value)], self._lim)

            def limit(self, n):
                return FakeQuery(self._col, self._filters, n)

            def stream(self):
                out = []
                for k, v in list(self._col.items()):
                    if all(v.get(f) == val for f, val in self._filters):
                        out.append(FakeSnap(k, v))
                        if self._lim and len(out) >= self._lim:
                            break
                return out

        class FakeCollection(FakeQuery):
            def __init__(self, col_dict):
                super().__init__(col_dict)

            def document(self, doc_id):
                return FakeDocRef(self._col, doc_id)

        class FakeFirestore:
            def __init__(self):
                self.cols = {}

            def collection(self, name):
                return FakeCollection(self.cols.setdefault(name, {}))

        fb = FirebaseStore({"project_id": "demo-vemu"}, "demo-vemu.firebasestorage.app")
        fb.db = FakeFirestore()
        fb._next_id = lambda col_name: (
            fb.db.cols.setdefault("_counters", {}).setdefault(col_name, {"next_id": 1})["next_id"]
            if not fb.db.cols["_counters"][col_name].update(
                {"next_id": fb.db.cols["_counters"][col_name]["next_id"] + 1}
            )
            else 0
        )
        # Clean deterministic counter helper for test
        counters = {}
        def _det_next(col_name):
            counters[col_name] = counters.get(col_name, 0) + 1
            return counters[col_name]
        fb._next_id = _det_next

        fid = fb.create_faculty("V Lakshmi Prasad", "FAC001", "vlp@vemu.edu", "h", "Computer Applications(BCA)(MCA)", "Assistant Professor", "2026-12-22T09:00:00")
        sid = fb.create_student("Priya Nair", "24MCA002", "priya@vemu.edu", "h", "Computer Applications(BCA)(MCA)", "MCA", "II MCA", "A", "2026-12-22T09:05:00")
        self.assertEqual(fid, 1)
        self.assertEqual(sid, 1)
        self.assertTrue(fb.find_faculty_duplicate("FAC001", "other@vemu.edu"))
        self.assertEqual(fb.find_student_by_identifier("24mca002")["id"], sid)

        aid = fb.create_assignment(fid, {
            "title": "DevOps Unit 1",
            "subject_name": "DevOps",
            "description": "Submit PDF",
            "department": "Computer Applications(BCA)(MCA)",
            "branch": "MCA",
            "academic_year": "II MCA",
            "section": "A,B",
            "deadline": "2027-01-10T17:00:00",
            "question_file": None,
            "max_marks": 20,
        }, "2026-12-22T09:10:00")
        sub_id = fb.upsert_submission_on_upload(None, aid, sid, "sub_1.pdf", 2, "2026-12-22T09:15:00", '{"valid":false}', "abc", "[]")
        fb.evaluate_submission(sub_id, "verified", remarks="Checked")
        fb.evaluate_submission(sub_id, "evaluated", marks=19, remarks="Good", update_marks=True)

        joined = fb.list_student_assignments_joined(fb.get_user("student", sid))
        self.assertEqual(len(joined), 1)
        self.assertEqual(joined[0]["marks"], 19)
        self.assertEqual(joined[0]["submission_status"], "evaluated")

        target_n, verified_n, pending_n, flagged_n = fb.get_assignment_metrics(fb.get_assignment(aid, fid), ["A", "B"])
        self.assertEqual((target_n, verified_n, pending_n, flagged_n), (1, 1, 0, 0))
        self.assertIsNotNone(fb.find_student_for_reset("24mca002", "PRIYA@vemu.edu"))
        self.assertIsNone(fb.find_student_for_reset("24mca002", "wrong@vemu.edu"))
        fb.update_student_password(sid, "new_hash")
        self.assertEqual(fb.find_student_by_identifier("24MCA002")["password_hash"], "new_hash")
        self.assertIsNotNone(fb.find_faculty_for_reset("fac001", "VLP@vemu.edu"))
        fb.update_faculty_password(fid, "new_fac_hash")
        self.assertEqual(fb.find_faculty_by_identifier("FAC001")["password_hash"], "new_fac_hash")
        deleted = fb.delete_assignment(aid, fid)
        self.assertIsNotNone(deleted)
        self.assertEqual(deleted[1], ["sub_1.pdf"])

    def test_15_forgot_password_student_and_faculty(self):
        c = app.test_client()
        self.assertEqual(c.get("/student/forgot-password").status_code, 200)
        self.assertEqual(c.get("/faculty/forgot-password").status_code, 200)
        self.assertIn(b"Forgot Password?", c.get("/student/login").data)
        self.assertIn(b"Forgot Password?", c.get("/faculty/login").data)

        # Validation errors
        self.assertEqual(
            c.post("/api/student/forgot-password", json={"roll_number": "24MCA001", "email": "aarav@vemu.edu", "new_password": "123", "confirm_password": "123"}).status_code,
            400,
        )
        self.assertEqual(
            c.post("/api/student/forgot-password", json={"roll_number": "24MCA001", "email": "aarav@vemu.edu", "new_password": "pass1", "confirm_password": "pass2"}).status_code,
            400,
        )
        # Wrong email for student rejected
        self.assertEqual(
            c.post("/api/student/forgot-password", json={"roll_number": "24MCA001", "email": "wrong@vemu.edu", "new_password": "newpass1", "confirm_password": "newpass1"}).status_code,
            404,
        )
        # Valid student password reset
        sr = c.post("/api/student/forgot-password", json={"roll_number": "24mca001", "email": "AARAV@vemu.edu", "new_password": "newstu123", "confirm_password": "newstu123"})
        self.assertEqual(sr.status_code, 200, sr.get_data(as_text=True))
        self.assertEqual(c.post("/api/student/login", json={"identifier": "24MCA001", "password": "student123"}).status_code, 401)
        self.assertEqual(c.post("/api/student/login", json={"identifier": "24MCA001", "password": "newstu123"}).status_code, 200)

        # Wrong email for faculty rejected
        self.assertEqual(
            c.post("/api/faculty/forgot-password", json={"faculty_code": "FAC001", "email": "wrong@vemu.edu", "new_password": "newfac123", "confirm_password": "newfac123"}).status_code,
            404,
        )
        # Valid faculty password reset
        fr = c.post("/api/faculty/forgot-password", json={"faculty_code": "fac001", "email": "vlakshmiprasad@vemu.edu", "new_password": "newfac123", "confirm_password": "newfac123"})
        self.assertEqual(fr.status_code, 200, fr.get_data(as_text=True))
        self.assertEqual(c.post("/api/faculty/login", json={"identifier": "FAC001", "password": "faculty123"}).status_code, 401)
        self.assertEqual(c.post("/api/faculty/login", json={"identifier": "FAC001", "password": "newfac123"}).status_code, 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
