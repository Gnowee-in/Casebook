from sqlalchemy import select


def _case_form(case):
    data = {f: getattr(case, f) or "" for f in ("company", "industry", "title", "hook", "background", "source",
                                                "situation", "task", "marking_note")}
    for q in case.questions:
        p = f"q{q.n}_"
        data[p + "text"] = q.text
        data[p + "type"] = q.qtype
        data[p + "answer"] = q.suggested_answer
        for i, c in enumerate(q.criteria):
            data[f"{p}c{i}_label"], data[f"{p}c{i}_marks"], data[f"{p}c{i}_kind"] = c["label"], str(c["marks"]), c.get("kind", "other")
        for i, e in enumerate((q.expected or {}).get("values", [])):
            data[f"{p}e{i}_label"], data[f"{p}e{i}_value"] = e["label"], str(e["value"])
            data[f"{p}e{i}_unit"], data[f"{p}e{i}_tol"] = e["unit"], str(e["tolerance"])
    return data


def _lincoln(db):
    from casebook.models import Case, Day, Subject
    return db.scalar(select(Case).join(Day).join(Subject).where(Subject.code == "2.7", Day.n == 9))


def test_hand_edit_saves_revision(admin_client):
    from casebook.db import session_scope
    from casebook.models import CaseRevision

    with session_scope() as db:
        case = _lincoln(db)
        form, case_id = _case_form(case), case.id
    form["q1_text"] = "How is this incentive different from a fixed salary? Give one example."
    r = admin_client.post(f"/admin/cases/{case_id}", data=form, headers={"HX-Request": "true"})
    assert r.status_code == 200 and "Case saved" in r.headers.get("HX-Trigger", "")
    with session_scope() as db:
        case = _lincoln(db)
        assert case.questions[0].text.startswith("How is this incentive")
        assert case.status == "edited"
        rev = db.scalar(select(CaseRevision).where(CaseRevision.case_id == case_id))
        assert rev.source == "hand" and "Q1 text" in rev.summary
        # Code-checked values survive a round trip through the form.
        assert case.questions[1].expected["values"][1]["value"] == 8900


def test_marks_must_add_up(admin_client):
    from casebook.db import session_scope

    with session_scope() as db:
        case = _lincoln(db)
        form, case_id = _case_form(case), case.id
    form["q3_c0_marks"] = "3"
    r = admin_client.post(f"/admin/cases/{case_id}", data=form, headers={"HX-Request": "true"})
    assert "The marks add up to 6. They must add up to 5." in r.text
    with session_scope() as db:
        assert _lincoln(db).questions[2].criteria[0]["marks"] == 2


def test_rules_add_toggle_and_scope(admin_client):
    from casebook.db import session_scope
    from casebook.models import Rule, RuleSetVersion

    r = admin_client.post("/admin/rules", data={"text": "Name the Act and section in labour law cases.",
                                                "kind": "writing", "scope": "subject:2.8"})
    assert r.status_code in (200, 303)
    with session_scope() as db:
        rule = db.scalar(select(Rule).where(Rule.text.like("Name the Act%")))
        assert rule.status == "accepted" and rule.scope == "subject" and rule.scope_ref == "2.8"
        before = db.scalar(select(RuleSetVersion).order_by(RuleSetVersion.id.desc())).id
        rule_id = rule.id
    admin_client.post(f"/admin/rules/{rule_id}/toggle")
    with session_scope() as db:
        assert db.get(Rule, rule_id).active is False
        latest = db.scalar(select(RuleSetVersion).order_by(RuleSetVersion.id.desc()))
        assert latest.id > before and rule_id not in latest.rule_ids


def test_pending_rule_accept_with_scope(admin_client):
    from casebook.db import session_scope
    from casebook.models import Rule

    with session_scope() as db:
        rule = Rule(text="Include one calculation question in each case.", kind="writing", scope="all",
                    source="ai_chat", source_label="AI chat · 2.7 Day 9", status="pending")
        db.add(rule)
        db.flush()
        rule_id = rule.id
    page = admin_client.get("/admin/rules").text
    assert "Include one calculation question" in page and "Suggested writing rule" in page
    admin_client.post(f"/admin/rules/{rule_id}/accept", data={"scope": "day_type:topic", "close": "1"})
    with session_scope() as db:
        rule = db.get(Rule, rule_id)
        assert rule.status == "accepted" and rule.scope == "day_type" and rule.scope_ref == "topic"


def test_approve_subject(admin_client):
    from casebook.db import session_scope
    from casebook.models import Subject

    with session_scope() as db:
        db.scalar(select(Subject).where(Subject.code == "2.7")).status = "in_review"
    assert "Approve Strategic Reward" in admin_client.get("/admin/subjects/2.7/approve").text
    admin_client.post("/admin/subjects/2.7/approve")
    with session_scope() as db:
        assert db.scalar(select(Subject).where(Subject.code == "2.7")).status == "approved"
    # A subject with no cases can't be approved.
    r = admin_client.post("/admin/subjects/2.1/approve")
    assert r.status_code == 409


def test_ask_ai_applies_change_and_suggests_rule(admin_client, monkeypatch):
    from casebook.ai.graphs import case_edit
    from casebook.config import settings
    from casebook.db import session_scope
    from casebook.models import CaseMessage, CaseRevision, Rule
    from casebook.services.cases import case_to_dict

    monkeypatch.setattr(settings, "openai_api_key", "test")
    monkeypatch.setattr(settings, "openai_model", "test-model")

    async def fake_run(case, context, history, request):
        new = {k: v for k, v in case.items()}
        new["background"] = "Shorter background."
        new["questions"] = [dict(q, expected=(q.get("expected") or {}).get("values", [])) for q in case["questions"]]
        return {"case": new, "reply": "Done. The background is shorter.", "change_summary": "Background",
                "rule": {"has_rule": True, "text": "Keep backgrounds to one sentence.", "kind": "writing",
                         "scope": "all", "reason": "General style"}}

    monkeypatch.setattr(case_edit, "run", fake_run)
    with session_scope() as db:
        case_id = _lincoln(db).id
    r = admin_client.post(f"/admin/cases/{case_id}/chat", data={"message": "Shorter background"},
                          headers={"HX-Request": "true"})
    assert r.status_code == 200 and "Keep backgrounds to one sentence." in r.text
    with session_scope() as db:
        case = _lincoln(db)
        assert case.background == "Shorter background."
        assert case_to_dict(case)["questions"][1]["expected"]["values"][0]["value"] == 89
        msgs = db.scalars(select(CaseMessage).where(CaseMessage.case_id == case_id)).all()
        assert [m.role for m in msgs][-2:] == ["user", "assistant"]
        rule = db.get(Rule, msgs[-1].rule_id)
        assert rule.status == "pending" and rule.source == "ai_chat"
        assert db.scalar(select(CaseRevision).where(CaseRevision.case_id == case_id, CaseRevision.source == "chat"))
