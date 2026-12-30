"""Eligibility Checker: requisitos obligatorios frente al perfil de empresa (configurable)."""
from __future__ import annotations

import re
from datetime import date

from funding_radar.analyzer.textutils import normalize
from funding_radar.schemas import (
    CallRecord,
    CheckResult,
    EligibilityCheck,
    EligibilityResult,
    EligibilityVerdict,
    FactStatus,
    Participation,
)

EU_MEMBER = "ES"


def _region_code(desc: str) -> str | None:
    m = re.match(r"\s*(ES[0-9A-Z]{0,3})\b", desc or "")
    return m.group(1) if m else None


def check_eligibility(rec: CallRecord, company: dict, today: date | None = None) -> EligibilityResult:
    today = today or date.today()
    comp = company.get("company", {})
    cap = company.get("capacity", {})
    checks: list[EligibilityCheck] = []

    # 1. Concesión directa / nominativa: no es una oportunidad abierta
    #    (excepto las líneas permanentes abiertas a cualquier empresa, p. ej. Proyectos de I+D o LIC del CDTI)
    permanent = rec.is_rolling or any("abierta de forma permanente" in r.lower() for r in rec.requirements)
    direct = not permanent and any(
        "concesión directa" in r.lower() or "concesion directa" in r.lower() for r in rec.requirements)
    checks.append(EligibilityCheck(
        code="open_competition", requirement="Convocatoria abierta (no concesión directa a un beneficiario concreto)",
        result=CheckResult.FAIL if direct else CheckResult.PASS,
        detail="La BDNS indica concesión directa" if direct else (
            "Línea permanente: admite solicitudes todo el año" if permanent else None),
    ))

    # 2. Tipo de beneficiario
    bt = rec.beneficiary_types
    if bt.known:
        norm = [normalize(x) for x in bt.value]
        ok = any(
            "pyme" in x or "sme" in x
            or ("empresa" in x and "gran empresa" not in x)
            or ("desarrollan actividad economica" in x and "no desarrollan" not in x)
            for x in norm
        )
        only_excluded = all(("no desarrollan" in x or "gran empresa" in x) for x in norm)
        large = comp.get("sme_category") == "large"
        if large:  # perfiles de cliente que son gran empresa
            ok = any("gran empresa" in x or ("empresa" in x and "pyme" not in x) for x in norm)
            only_excluded = all("no desarrollan" in x or "pyme" in x for x in norm)
        res = CheckResult.PASS if ok else (CheckResult.FAIL if only_excluded else CheckResult.UNKNOWN)
        checks.append(EligibilityCheck(code="beneficiary_type",
                                       requirement="Gran empresa como beneficiaria admitida" if large
                                       else "Pyme como beneficiaria admitida",
                                       result=res, detail="; ".join(bt.value), evidence=bt.evidence))
    else:
        checks.append(EligibilityCheck(code="beneficiary_type", requirement="Pyme como beneficiaria admitida",
                                       result=CheckResult.UNKNOWN, detail="Tipo de beneficiario no publicado"))

    # 3. Ámbito geográfico
    country = rec.country.value
    nuts2 = comp.get("region_nuts2") or ""
    if country == "EU":
        ec = rec.eligible_countries
        res = CheckResult.PASS
        detail = "España es Estado miembro de la UE"
        if ec.known and ec.value and not any(c in ("EU", "ES", "HE-associated", "EU27") for c in ec.value):
            res, detail = CheckResult.UNKNOWN, f"Países elegibles: {ec.value}"
        checks.append(EligibilityCheck(code="geography", requirement="Empresa establecida en país elegible",
                                       result=res, detail=detail, evidence=rec.country.evidence))
    elif country == comp.get("country", "ES"):
        regions = rec.regions.value if rec.regions.known else []
        if not regions:
            checks.append(EligibilityCheck(code="geography", requirement=f"Ámbito territorial incluye {nuts2}",
                                           result=CheckResult.UNKNOWN, detail="Ámbito territorial no publicado"))
        else:
            codes = [c for c in (_region_code(r) for r in regions) if c]
            national = any(c == "ES" for c in codes) or any("ESPAÑA" in r.upper() for r in regions)
            match = national or any(nuts2.startswith(c) or c.startswith(nuts2) for c in codes if nuts2)
            province_only = (not national) and all(len(c) > len(nuts2) for c in codes if c.startswith(nuts2)) and match
            res = CheckResult.PASS if match else CheckResult.FAIL
            detail = f"Regiones: {', '.join(regions)}"
            if province_only:
                detail += " (ámbito provincial: confirmar provincia de la sede)"
            # Regiones secundarias de interés (p. ej. Asturias): no se dan por elegibles, porque las ayudas
            # autonómicas suelen exigir sede o centro de trabajo en la comunidad; quedan como "a confirmar".
            extra = [r for r in (comp.get("additional_regions_nuts2") or []) if r]
            if not match and any(x.startswith(c) or c.startswith(x) for c in codes for x in extra):
                res = CheckResult.UNKNOWN
                detail += (" — región secundaria de interés: suele exigir sede o centro de trabajo en esa "
                           "comunidad; confirmar antes de solicitar")
            checks.append(EligibilityCheck(code="geography", requirement=f"Ámbito territorial incluye {nuts2}",
                                           result=res, detail=detail, evidence=rec.regions.evidence))
    else:
        checks.append(EligibilityCheck(code="geography", requirement="Ámbito geográfico compatible",
                                       result=CheckResult.UNKNOWN, detail=f"País: {country}"))

    # 4. Vigencia
    dl = rec.deadline
    if dl.known and dl.value < today:
        checks.append(EligibilityCheck(code="deadline", requirement="Plazo de solicitud no vencido",
                                       result=CheckResult.FAIL, detail=f"Cerró el {dl.value.isoformat()}",
                                       evidence=dl.evidence))
    elif dl.known:
        checks.append(EligibilityCheck(code="deadline", requirement="Plazo de solicitud no vencido",
                                       result=CheckResult.PASS, detail=f"Cierra el {dl.value.isoformat()}",
                                       evidence=dl.evidence))
    else:
        checks.append(EligibilityCheck(code="deadline", requirement="Plazo de solicitud no vencido",
                                       result=CheckResult.UNKNOWN, detail=rec.deadline_text or "Fecha de cierre desconocida"))

    # 5. Consorcio
    p = rec.participation.value
    if p == Participation.CONSORTIUM_REQUIRED and not cap.get("accepts_consortium_partner", True):
        checks.append(EligibilityCheck(code="consortium", requirement="Participación compatible con la capacidad",
                                       result=CheckResult.FAIL, detail="Exige consorcio y la empresa no participa en consorcios"))
    elif p == Participation.CONSORTIUM_REQUIRED:
        checks.append(EligibilityCheck(code="consortium", requirement="Participación compatible con la capacidad",
                                       result=CheckResult.PASS, mandatory=False,
                                       detail="Exige consorcio: hay que encontrar socios"))

    # 6. Sector excluido (no obligatorio: afecta a la prioridad)
    text = normalize(f"{rec.title} {' '.join(rec.keywords)}")
    excluded = [t for t in company.get("technology_profile", {}).get("excluded", []) if normalize(t) in text]
    if excluded:
        checks.append(EligibilityCheck(code="sector", requirement="Sector compatible con la actividad", mandatory=False,
                                       result=CheckResult.FAIL, detail=f"Términos excluidos: {excluded}"))

    # 6b. Público objetivo: personas físicas / entidades públicas (estimado por texto)
    tex = company.get("target_exclusions", {})
    title_n = normalize(rec.title)
    person = [t for t in tex.get("person_terms", []) if normalize(t) in title_n]
    if person:
        checks.append(EligibilityCheck(code="target_company", requirement="Dirigida a empresas (no a personas físicas)",
                                       result=CheckResult.FAIL, detail=f"El título indica otro público: {person} (estimado)"))
    else:
        head = normalize(f"{rec.title} {(rec.summary or '')[:1500]}")
        public = [t for t in tex.get("public_terms", []) if normalize(t) in head]
        if public:
            checks.append(EligibilityCheck(code="target_company", requirement="Dirigida a empresas (no sólo a entidades públicas)",
                                           result=CheckResult.UNKNOWN, detail=f"Indicios de beneficiarios públicos: {public}"))

    # 7. Pyme según tamaño (Recomendación 2003/361/CE: <250 empleados)
    emp = comp.get("employees")
    if emp is not None:
        checks.append(EligibilityCheck(code="sme_size", requirement="Tamaño pyme (<250 empleados)",
                                       result=CheckResult.PASS if emp < 250 else CheckResult.FAIL,
                                       detail=f"{emp} empleados (verificar también volumen de negocio/balance y vinculadas)"))

    # 8. Fuente no oficial
    if rec.lead_only:
        checks.append(EligibilityCheck(code="official_source", requirement="Datos confirmados en la fuente oficial",
                                       mandatory=False, result=CheckResult.UNKNOWN,
                                       detail="Procede de un agregador; verificar en la web oficial antes de decidir"))

    mandatory = [c for c in checks if c.mandatory]
    if any(c.result == CheckResult.FAIL for c in mandatory):
        verdict = EligibilityVerdict.NOT_ELIGIBLE
    else:
        unknown = sum(c.result == CheckResult.UNKNOWN for c in mandatory)
        verdict = (EligibilityVerdict.ELIGIBLE if unknown == 0
                   else EligibilityVerdict.LIKELY if unknown == 1 else EligibilityVerdict.UNCERTAIN)
    return EligibilityResult(verdict=verdict, checks=checks)


def evidence_status_ok(status: FactStatus) -> bool:
    return status in (FactStatus.VERIFIED, FactStatus.ESTIMATED)
