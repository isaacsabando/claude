from datetime import date

import pytest

from funding_radar.analyzer import rules
from funding_radar.analyzer.textutils import (
    classify_category,
    classify_funding_text,
    find_amounts,
    parse_date,
    parse_number,
)
from funding_radar.schemas import Complexity, FundingType, OpportunityCategory, Participation


@pytest.mark.parametrize("raw,expected", [
    ("145.000", 145000), ("5.878.800,00", 5878800), ("30,000", 30000), ("1.5", 1.5), ("2,5", 2.5),
    ("11,500,000", 11500000), ("23.127.236,93", 23127236.93),
])
def test_parse_number(raw, expected):
    assert parse_number(raw) == pytest.approx(expected)


def test_find_amounts_formats():
    vals = [a[0] for a in find_amounts("hasta 145.000 euros, up to €30,000, EUR 2 million y 60 k€")]
    assert vals[:3] == [145000, 30000, 2_000_000]


def test_parse_dates():
    assert parse_date("2027-02-26") == date(2027, 2, 26)
    assert parse_date("30/11/2026") == date(2026, 11, 30)
    assert parse_date("finalizará el 26 de febrero de 2027") == date(2027, 2, 26)
    assert parse_date("deadline: March 5, 2027") == date(2027, 3, 5)


def test_classify_funding():
    assert classify_funding_text("Préstamo participativo ENISA")[0] == FundingType.LOAN
    assert classify_funding_text("Premio a la innovación")[0] == FundingType.PRIZE
    assert classify_funding_text("ayudas y premios del Programa EIBT")[0] == FundingType.MIXED
    assert classify_funding_text("Licitación de servicios")[0] == FundingType.CONTRACT
    assert classify_category("Open call for SMEs: financial support to third parties") == OpportunityCategory.CASCADE_FSTP
    assert classify_category("Compra pública innovadora de sensores") == OpportunityCategory.INNOVATIVE_PROCUREMENT


class TestAmountRules:
    """Casos reales observados: el total de la convocatoria nunca debe tomarse como importe individual."""

    def test_total_vs_per_company_secure(self):
        a = rules.extract_amounts("with a call budget of at least €11,500,000 and grants of up to €30,000 per company.")
        assert a["total_budget"].value == 11_500_000
        assert a["individual_max"].value == 30_000

    def test_spanish_total_and_per_beneficiary(self):
        a = rules.extract_amounts("La financiación de estas subvenciones se establece, hasta un máximo de 145.000 euros "
                                  "con cargo a los presupuestos. Cada empresa podrá recibir un premio de 15.000 euros "
                                  "por beneficiario.")
        assert a["total_budget"].value == 145_000
        assert a["individual_max"].value == 15_000

    def test_cuantia_maxima_de_la_convocatoria_is_total(self):
        a = rules.extract_amounts("La cuantía máxima prevista para esta convocatoria es de 5.878.800,00 € (cinco millones)")
        assert "individual_max" not in a
        assert a["total_budget"].value == 5_878_800

    def test_expense_sublimit_is_ignored(self):
        a = rules.extract_amounts("reuniones de coordinación, hasta un límite de 5.000 euros por beneficiario. "
                                  "Únicamente se admitirán viajes")
        assert a == {}

    def test_minimis_ceiling_is_ignored(self):
        a = rules.extract_amounts("el Reglamento de minimis establece un límite máximo de 300.000€ por empresa")
        assert "individual_max" not in a

    def test_per_project(self):
        a = rules.extract_amounts("The EU contribution is up to EUR 2 000 000 per project.")
        assert a["per_project_max"].value == 2_000_000
        assert "individual_max" not in a


def test_participation_rules():
    assert rules.extract_participation("Proposals must be submitted by a consortium of at least three partners").value \
        == Participation.CONSORTIUM_REQUIRED
    assert rules.extract_participation("Las empresas podrán participar individualmente o en cooperación").value \
        == Participation.CONSORTIUM_OPTIONAL
    # "at least three closed financial years" NO implica consorcio
    assert rules.extract_participation("SMEs that have at least three closed financial years") is None


def test_deadline_rate_duration_complexity():
    assert rules.extract_deadline("Strand A. Deadline: 30/11/2026. Strand B").value == date(2026, 11, 30)
    assert rules.extract_funding_rate("La intensidad de la ayuda será de hasta el 70% de los costes").value == 70
    assert rules.extract_duration_months("La duración máxima del proyecto será de 18 meses").value == 18
    assert rules.estimate_complexity("Lump sum, short application via online form", pages=6).value == Complexity.LOW
    assert rules.estimate_complexity("memoria técnica, plan de negocio, informe de auditor, aval, entrevista",
                                     pages=60).value == Complexity.HIGH


def test_expense_cap_across_amounts_is_not_aid_max():
    from funding_radar.analyzer.rules import extract_amounts

    t = ("los gastos de gestión y coordinación del proyecto con un límite de 6.000 euros por entidad beneficiaria e "
         "hito, incrementándose hasta los 8.000 euros para los proyectos de I+D en Cooperación Tecnológica")
    assert "individual_max" not in extract_amounts(t)
