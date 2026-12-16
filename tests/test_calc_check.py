from casebook.services.calc_check import check_values, find_numbers, result_marks, summary

LINCOLN = [{"label": "Performance score", "value": 89, "tolerance": 0.01, "unit": "points"},
           {"label": "Bonus", "value": 8900, "tolerance": 0.5, "unit": "Rs"}]


def test_find_numbers_handles_rupees_and_grouping():
    nums = find_numbers("Bonus = ₹10,000 × 89% = Rs. 8,900. Target ₹2,00,000 and 1.5 lakh, 2 crore.")
    for expected in (10000, 89, 8900, 200000, 150000, 20000000):
        assert expected in nums


def test_lincoln_electric_day9():
    text = "Production 90% x 50 = 45, quality 80% x 30 = 24, teamwork 100% x 20 = 20. Total 89 points. Bonus = 89% of Rs 10,000 = Rs 8,900."
    checks = check_values(text, LINCOLN)
    assert all(c.found for c in checks)
    assert result_marks(checks, 2) == 2
    assert summary(checks) == "Checked in code: expected 89 points and ₹8,900, both found."


def test_wrong_bonus_gets_part_marks():
    checks = check_values("Score is 89. Bonus is 8,000.", LINCOLN)
    assert [c.found for c in checks] == [True, False]
    assert result_marks(checks, 2) == 1
    assert checks[1].closest == 8000


def test_rounding_to_nearest_rupee_is_accepted():
    checks = check_values("Gain is Rs 1,50,001", [{"label": "Bonus", "value": 150000, "tolerance": 0.5, "unit": "Rs"}])
    assert checks[0].found


def test_no_numbers():
    checks = check_values("I think the plan is fair.", LINCOLN)
    assert not any(c.found for c in checks) and result_marks(checks, 2) == 0
