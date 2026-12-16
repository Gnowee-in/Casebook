from casebook.services.day_types import classify
from casebook.services.flags import course_warnings, subject_flags


def test_finds_all_subjects(parsed_syllabus):
    codes = [s.code for s in parsed_syllabus.subjects]
    assert codes == [f"2.{i}" for i in range(1, 11)]
    assert parsed_syllabus.subjects[2].title == "Modern HR practices in Hiring"


def test_day_counts(parsed_syllabus):
    counts = {s.code: len(s.days) for s in parsed_syllabus.subjects}
    assert counts == {
        "2.1": 25, "2.2": 25, "2.3": 20, "2.4": 20, "2.5": 19,
        "2.6": 20, "2.7": 20, "2.8": 25, "2.9": 25, "2.10": 40,
    }
    assert parsed_syllabus.days_found == 239
    assert parsed_syllabus.days_expected == 240


def test_missing_day_16_is_flagged_not_invented(parsed_syllabus):
    s25 = next(s for s in parsed_syllabus.subjects if s.code == "2.5")
    assert 16 not in [d.n for d in s25.days]
    flags = subject_flags(parsed_syllabus)["2.5"]
    assert any(f["kind"] == "missing_day" and f["day_n"] == 16 for f in flags)
    assert "239 of 240 days found." in course_warnings(parsed_syllabus)


def test_duplicate_description_flagged_on_2_3(parsed_syllabus):
    flags = subject_flags(parsed_syllabus)["2.3"]
    dup = [f for f in flags if f["kind"] == "duplicate_text"]
    assert {f["field"] for f in dup} == {"description", "learning_outcome"}
    assert all(f["other"] == "2.2" for f in dup)
    assert not [f for f in subject_flags(parsed_syllabus)["2.2"] if f["kind"] == "duplicate_text"]


def test_assessment_schemes(parsed_syllabus):
    s21 = parsed_syllabus.subjects[0]
    assert {c["component"]: c["marks"] for c in s21.assessment} == {
        "2 assignments": 20, "Seminar": 15, "MCQ Exam": 60, "Attendance": 5,
    }
    s210 = parsed_syllabus.subjects[-1]
    assert {c["component"]: c["marks"] for c in s210.assessment} == {
        "Speaking": 45, "Writing": 30, "Listening": 10, "Reading": 10, "Attendance": 5,
    }


def test_2_10_has_15_mock_and_workshop_days(parsed_syllabus):
    s210 = parsed_syllabus.subjects[-1]
    special = [d for d in s210.days if d.day_type in ("mock", "workshop")]
    assert len(special) == 15


def test_topic_cleanup_moves_links(parsed_syllabus):
    day6 = parsed_syllabus.subjects[0].days[5]
    assert "youtube" not in day6.topic
    assert day6.links


def test_classify_day_types():
    assert classify("Seminar") == "seminar"
    assert classify("Assessment 1") == "assessment"
    assert classify("Case Study and Revision") == "case_study"
    assert classify("Implications of Structure and Values, Case Study") == "topic"
    assert classify("Salary Negotiation – Practical Activity -Role play on salary negotiation") == "role_play"
    assert classify("Selection Process: Practical Activity -prepare an offer letter") == "practical"
    assert classify("Prepare a training calendar for a IT company.") == "practical"
    assert classify("Final Mock") == "mock"
    assert classify("Workshop") == "workshop"
    assert classify("") == "gap"
