from casebook.models import Rule
from casebook.services.rules import applies, format_rules, SCOPE_RANK


def rule(id, scope, ref=None, text="x"):
    r = Rule(text=text, kind="writing", scope=scope, scope_ref=ref, status="accepted", active=True)
    r.id = id
    return r


def test_scope_matching():
    assert applies(rule(1, "all"), "2.7", "topic")
    assert applies(rule(2, "subject", "2.7"), "2.7", "topic")
    assert not applies(rule(3, "subject", "2.6"), "2.7", "topic")
    assert applies(rule(4, "day_type", "practical"), "2.7", "practical")
    assert not applies(rule(5, "day_type", "practical"), "2.7", "topic")


def test_narrower_rule_listed_first():
    rules = sorted([rule(1, "all", text="A"), rule(2, "subject", "2.7", text="S"), rule(3, "day_type", "seminar", text="D")],
                   key=lambda r: (SCOPE_RANK[r.scope], r.id))
    text = format_rules(rules)
    assert text.index("S") < text.index("D") < text.index("A")
    assert "narrower scope" in text
