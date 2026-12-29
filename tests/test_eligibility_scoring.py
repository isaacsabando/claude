from datetime import date

import pytest

from funding_radar.eligibility.checker import check_eligibility
from funding_radar.schemas import (
    CallRecord,
    CheckResult,
    Complexity,
    EligibilityResult,
    EligibilityVerdict,
    Evidence,
    Fact,
    FundingType,
    OpportunityCategory,
    Participation,
)
from funding_radar.scoring.scorer import annual_individual_budget, compute_status, score_call

TODAY = date(2026, 11, 25)
EV = Evidence(source_url="https://official.example/call", quote="cita")


def make(**kw) -> CallRecord:
    r = CallRecord(source_key="t", external_id="1", title=kw.pop("title", "Ayudas a la inteligencia artificial en pymes"),
                   source_url="u")
    r.country = Fact.verified("ES", EV)
    r.regions = Fact.verified(["ES11 - GALICIA"], EV)
    r.beneficiary_types = Fact.verified(["PYME Y PERSONAS FÍSICAS QUE DESARROLLAN ACTIVIDAD ECONÓMICA"], EV)
    r.deadline = Fact.verified(date(2027, 1, 31), EV)
    r.funding_type = Fact.verified(FundingType.GRANT, EV)
    r.participation = Fact.verified(Participation.INDIVIDUAL, EV)
    r.admin_complexity = Fact.estimated(Complexity.LOW, EV)
    r.category = Fact.estimated(OpportunityCategory.PUBLIC_GRANT, EV)
    r.individual_max_eur = Fact.verified(50000.0, EV)
    for k, v in kw.items():
        setattr(r, k, v)
    return r


class TestEligibility:
    def test_eligible_galicia_sme(self, company):
        res = check_eligibility(make(), company, TODAY)
        assert res.verdict == EligibilityVerdict.ELIGIBLE

    def test_other_region_not_eligible(self, company):
        res = check_eligibility(make(regions=Fact.verified(["ES22 - COMUNIDAD FORAL DE NAVARRA"], EV)), company, TODAY)
        assert res.verdict == EligibilityVerdict.NOT_ELIGIBLE
        assert next(c for c in res.checks if c.code == "geography").result == CheckResult.FAIL

    def test_secondary_region_is_to_confirm_not_eligible(self, company):
        comp = {**company, "company": {**company["company"], "additional_regions_nuts2": ["ES12"]}}
        res = check_eligibility(make(regions=Fact.verified(["ES12 - PRINCIPADO DE ASTURIAS"], EV)), comp, TODAY)
        geo = next(c for c in res.checks if c.code == "geography")
        assert geo.result == CheckResult.UNKNOWN and "sede o centro de trabajo" in geo.detail
        assert res.verdict != EligibilityVerdict.ELIGIBLE

    def test_province_and_national_scope(self, company):
        assert check_eligibility(make(regions=Fact.verified(["ES111 - A Coruña"], EV)), company, TODAY).verdict \
            == EligibilityVerdict.ELIGIBLE
        assert check_eligibility(make(regions=Fact.verified(["ES - ESPAÑA"], EV)), company, TODAY).verdict \
            == EligibilityVerdict.ELIGIBLE

    def test_direct_grant_and_non_economic_entities(self, company):
        r = make()
        r.requirements.append("Tipo de convocatoria: Concesión directa - instrumental (concesión directa)")
        assert check_eligibility(r, company, TODAY).verdict == EligibilityVerdict.NOT_ELIGIBLE
        r = make(beneficiary_types=Fact.verified(["PERSONAS JURÍDICAS QUE NO DESARROLLAN ACTIVIDAD ECONÓMICA"], EV))
        assert check_eligibility(r, company, TODAY).verdict == EligibilityVerdict.NOT_ELIGIBLE

    def test_expired_and_unknowns(self, company):
        assert check_eligibility(make(deadline=Fact.verified(date(2026, 1, 1), EV)), company, TODAY).verdict \
            == EligibilityVerdict.NOT_ELIGIBLE
        r = make(beneficiary_types=Fact.unknown(), deadline=Fact.unknown())
        assert check_eligibility(r, company, TODAY).verdict == EligibilityVerdict.UNCERTAIN

    def test_student_targeted_call(self, company):
        r = make(title="Internship scholarships for Master students in AI", country=Fact.verified("EU", EV))
        assert check_eligibility(r, company, TODAY).verdict == EligibilityVerdict.NOT_ELIGIBLE


def elig(v=EligibilityVerdict.ELIGIBLE) -> EligibilityResult:
    return EligibilityResult(verdict=v, checks=[])


class TestScoring:
    @pytest.mark.parametrize("amount,raw", [(50000, 1.0), (10000, 1.0), (100000, 1.0), (130000, 0.75), (180000, 0.45),
                                            (5000, 0.6)])
    def test_budget_bands(self, scoring, company, amount, raw):
        s = score_call(make(individual_max_eur=Fact.verified(float(amount), EV)), elig(), scoring, company, today=TODAY)
        assert next(c for c in s.components if c.name == "budget_fit").raw == pytest.approx(raw)

    def test_above_200k_is_low_priority(self, scoring, company):
        s = score_call(make(individual_max_eur=Fact.verified(900000.0, EV)), elig(), scoring, company, today=TODAY)
        assert s.score <= 40 and s.priority == "low"
        assert any("200,000" in c for c in s.caps_applied)

    def test_consortium_total_not_used_as_individual(self, scoring, company):
        r = make(individual_max_eur=Fact.unknown(), per_project_max_eur=Fact.verified(3_000_000.0, EV),
                 participation=Fact.estimated(Participation.CONSORTIUM_REQUIRED, EV),
                 total_budget_eur=Fact.verified(30_000_000.0, EV), duration_months=Fact.estimated(36.0, EV))
        amount, status, how = annual_individual_budget(r, scoring)
        assert amount == pytest.approx(3_000_000 / 6 / 3)  # por proyecto / socios / años
        assert status.value == "estimated" and "socios" in how

    def test_unknown_amount_is_neutral_not_invented(self, scoring, company):
        s = score_call(make(individual_max_eur=Fact.unknown(), total_budget_eur=Fact.verified(5e6, EV)), elig(),
                       scoring, company, today=TODAY)
        assert s.annual_individual_budget_eur is None
        assert next(c for c in s.components if c.name == "budget_fit").raw == 0.5

    def test_ideal_call_scores_high(self, scoring, company):
        s = score_call(make(), elig(), scoring, company, today=TODAY)
        assert s.score >= 85 and s.priority == "high"

    def test_not_eligible_and_closed_caps(self, scoring, company):
        assert score_call(make(), elig(EligibilityVerdict.NOT_ELIGIBLE), scoring, company, today=TODAY).score <= 15
        closed = make(deadline=Fact.verified(date(2026, 10, 1), EV))
        assert compute_status(closed, TODAY).value == "closed"
        assert score_call(closed, elig(), scoring, company, today=TODAY).score <= 10

    def test_low_tech_fit_gate(self, scoring, company):
        s = score_call(make(title="Ayudas a la rehabilitación de fachadas"), elig(), scoring, company, today=TODAY)
        assert s.score <= scoring["gates"]["low_tech_fit_score_cap"]

    def test_low_confidence_cannot_be_high(self, scoring, company):
        r = make(deadline=Fact.unknown(), individual_max_eur=Fact.unknown(), participation=Fact.unknown(),
                 funding_type=Fact.estimated(FundingType.GRANT, EV), admin_complexity=Fact.unknown())
        s = score_call(r, elig(), scoring, company, today=TODAY)
        assert s.priority != "high" and s.data_confidence < 0.45

    def test_loans_score_below_grants(self, scoring, company):
        g = score_call(make(), elig(), scoring, company, today=TODAY).score
        loan = score_call(make(funding_type=Fact.verified(FundingType.LOAN, EV)), elig(), scoring, company, today=TODAY).score
        assert loan < g

    def test_weights_are_configurable(self, scoring, company):
        cfg = {**scoring, "weights": {**scoring["weights"], "tech_fit": 0}}
        s = score_call(make(title="Ayudas a la rehabilitación de fachadas"), elig(), cfg, company, today=TODAY)
        assert next(c for c in s.components if c.name == "tech_fit").points == 0

    def test_feedback_adjustment_bounded(self, scoring, company):
        s = score_call(make(), elig(), scoring, company, preference_adjustment=(50.0, ["organism:x(+50)"]), today=TODAY)
        fb = next(c for c in s.components if c.name == "feedback")
        assert fb.points == scoring["feedback"]["max_adjustment_points"]
