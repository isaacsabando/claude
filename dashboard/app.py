"""Dashboard de Funding Radar (Streamlit). Consume la API REST (FR_API_BASE_URL)."""
from __future__ import annotations

import hmac
import os
from datetime import date, timedelta

import httpx
import pandas as pd
import streamlit as st

API = os.environ.get("FR_API_BASE_URL", "http://localhost:8000").rstrip("/")
TOKEN = os.environ.get("FR_API_TOKEN")
HEADERS = {"X-API-Key": TOKEN} if TOKEN else {}

st.set_page_config(page_title="Funding Radar", page_icon="📡", layout="wide")

PASSWORD = os.environ.get("FR_DASHBOARD_PASSWORD")


def require_password() -> None:
    """Acceso con contraseña si FR_DASHBOARD_PASSWORD está definida (obligatorio si el panel se expone en red)."""
    if not PASSWORD or st.session_state.get("authenticated"):
        return
    st.title("📡 Funding Radar")
    pwd = st.text_input("Contraseña", type="password")
    if pwd:
        if hmac.compare_digest(pwd.encode(), PASSWORD.encode()):
            st.session_state["authenticated"] = True
            st.rerun()
        st.error("Contraseña incorrecta")
    st.stop()


require_password()

STATUS_BADGE = {"verified": "✅ verificado", "estimated": "🟡 estimado", "unknown": "⚪ desconocido"}
CHECK_ICON = {"pass": "✅", "fail": "❌", "unknown": "❔"}
FT_LABEL = {"grant": "Subvención", "loan": "Préstamo", "equity": "Inversión", "prize": "Premio", "contract": "Contrato",
            "guarantee": "Garantía", "tax_incentive": "Incentivo fiscal", "in_kind": "En especie", "mixed": "Mixta",
            "unknown": "Desconocida"}
CAT_LABEL = {"public_grant": "Subvención pública", "rdi_call": "I+D+i", "cascade_fstp": "Cascade / FSTP",
             "prize_competition": "Premio/concurso", "accelerator": "Aceleradora", "tech_challenge": "Reto tecnológico",
             "innovative_procurement": "Compra pública innovadora", "paid_pilot": "Piloto remunerado",
             "tender": "Licitación", "loan_programme": "Préstamos", "other": "Otra"}


def api(method: str, path: str, **kw):
    try:
        r = httpx.request(method, f"{API}{path}", headers=HEADERS, timeout=60, **kw)
    except httpx.HTTPError as e:
        st.error(f"No se puede conectar con la API ({API}): {e}")
        st.stop()
    if r.status_code >= 400:
        st.error(f"Error {r.status_code}: {r.text[:500]}")
        return None
    return r.json()


@st.cache_data(ttl=60)
def get_config(name: str) -> dict:
    return api("GET", f"/config/{name}") or {}


def eur(v) -> str:
    return f"{v:,.0f} €".replace(",", ".") if isinstance(v, (int, float)) else "—"


def fact_line(label: str, fact: dict | None, fmt=lambda v: v) -> None:
    fact = fact or {}
    val = fact.get("value")
    st.markdown(f"**{label}:** {fmt(val) if val not in (None, []) else '—'}  · {STATUS_BADGE.get(fact.get('status', 'unknown'))}")
    for ev in (fact.get("evidence") or [])[:2]:
        quote = (ev.get("quote") or "").strip()
        page = f" (pág. {ev['page']})" if ev.get("page") else ""
        st.caption(f"↳ [{ev.get('method')}] «{quote[:300]}»{page} — {ev.get('source_url')}")
    if fact.get("note"):
        st.caption(f"ℹ️ {fact['note']}")


# --------------------------------------------------------------------------------------- filtros
st.sidebar.title("📡 Funding Radar")
with st.sidebar:
    q = st.text_input("Buscar (título, organismo, programa, tecnología)")
    min_score = st.slider("Puntuación mínima", 0, 100, 0, 5)
    amount = st.slider("Importe individual anual (€)", 0, 500_000, (0, 500_000), 5_000)
    include_unknown_amount = st.checkbox("Incluir importe desconocido", True)
    ft = st.multiselect("Modalidad", list(FT_LABEL), format_func=FT_LABEL.get)
    cat = st.multiselect("Tipo de oportunidad", list(CAT_LABEL), format_func=CAT_LABEL.get)
    country = st.multiselect("País / ámbito", ["ES", "EU"])
    organism = st.text_input("Organismo")
    complexity = st.multiselect("Complejidad administrativa", ["low", "medium", "high", "unknown"])
    status = st.multiselect("Estado", ["open", "forthcoming", "unknown", "closed"], default=["open", "forthcoming", "unknown"])
    elig = st.multiselect("Elegibilidad", ["eligible", "likely", "uncertain", "not_eligible"],
                          default=["eligible", "likely", "uncertain"])
    use_dates = st.checkbox("Filtrar por fecha de cierre")
    d_from = d_to = None
    if use_dates:
        rng = st.date_input("Cierre entre", (date.today(), date.today() + timedelta(days=120)))
        if isinstance(rng, (tuple, list)) and len(rng) == 2:
            d_from, d_to = rng
    user_status = st.multiselect("Seguimiento", ["new", "interested", "applying", "submitted", "won", "lost", "discarded"])
    dups = st.checkbox("Mostrar duplicados", False)

params: dict = {"limit": 500, "include_duplicates": dups, "include_unknown_amount": include_unknown_amount}
if q:
    params["q"] = q
if min_score:
    params["min_score"] = min_score
if amount != (0, 500_000):
    params["min_amount"], params["max_amount"] = amount
for k, v in (("funding_type", ft), ("category", cat), ("country", country), ("complexity", complexity),
             ("status", status), ("eligibility", elig), ("user_status", user_status)):
    if v:
        params[k] = v
if organism:
    params["organism"] = organism
if use_dates and d_from:
    params["deadline_from"], params["deadline_to"] = d_from.isoformat(), d_to.isoformat()

tab_opps, tab_sources, tab_runs, tab_cfg = st.tabs(["Oportunidades", "Fuentes", "Ejecuciones", "Configuración"])

# --------------------------------------------------------------------------------------- oportunidades
with tab_opps:
    data = api("GET", "/opportunities", params=params) or {"items": [], "total": 0}
    items = data["items"]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Oportunidades", data["total"])
    c2.metric("Prioridad alta", sum(i["priority"] == "high" for i in items))
    c3.metric("Cierran en 30 días", sum(1 for i in items if i["deadline"] and
                                        date.fromisoformat(i["deadline"]) <= date.today() + timedelta(days=30)))
    c4.metric("En seguimiento", sum(i["user_status"] in ("interested", "applying") for i in items))
    if not items:
        st.info("No hay oportunidades con estos filtros.")
    else:
        df = pd.DataFrame([{
            "id": i["id"], "Punt.": i["score"], "Prioridad": i["priority"], "Título": i["title"],
            "Organismo": i["organism"] or "—", "Modalidad": FT_LABEL.get(i["funding_type"], i["funding_type"]),
            "Tipo": CAT_LABEL.get(i["category"], i["category"]), "Individual/año": i["annual_individual_eur"],
            "Cierre": i["deadline"], "Estado": i["status"], "Elegibilidad": i["eligibility"],
            "Complejidad": i["admin_complexity"], "Confianza": i["data_confidence"],
            "Pista": "⚠️" if i["lead_only"] else "", "Enlace": i["official_url"] or i["source_url"],
        } for i in items])
        event = st.dataframe(
            df, hide_index=True, use_container_width=True, on_select="rerun", selection_mode="single-row",
            column_config={
                "Punt.": st.column_config.ProgressColumn("Punt.", min_value=0, max_value=100, format="%.0f"),
                "Individual/año": st.column_config.NumberColumn(format="%.0f €"),
                "Confianza": st.column_config.NumberColumn(format="%.2f"),
                "Enlace": st.column_config.LinkColumn("Enlace oficial", display_text="abrir"),
                "id": None,
            })
        sel = event.selection.rows if event and event.selection else []
        call_id = int(df.iloc[sel[0]]["id"]) if sel else None
        if call_id is None:
            st.caption("Seleccione una fila para ver la ficha completa.")
        else:
            d = api("GET", f"/opportunities/{call_id}")
            rec = d["record"]
            sd = d.get("score_detail") or {}
            scoring_cfg = get_config("scoring")
            st.divider()
            st.subheader(d["title"])
            if d["lead_only"]:
                st.warning("Pista procedente de un agregador no oficial: confirme todos los datos en la convocatoria oficial.")
            a, b, c = st.columns([1, 1, 2])
            a.metric("Puntuación", f"{d['score']:.0f}/100", d["priority"])
            b.metric("Confianza de datos", f"{(sd.get('data_confidence') or 0):.0%}")
            c.info(f"**Recomendación:** {sd.get('recommendation', '—')}")
            link = d["official_url"] or d["source_url"]
            st.markdown(f"🔗 **Enlace oficial:** [{link}]({link}) · Registro de origen: [{d['source']['name']}]({d['source_url']})")

            left, right = st.columns(2)
            with left:
                st.markdown("#### Presupuesto")
                st.markdown(f"**Individual anual estimado para la empresa:** {eur(sd.get('annual_individual_budget_eur'))} "
                            f"· {STATUS_BADGE.get(sd.get('annual_budget_status', 'unknown'))}")
                fact_line("Máximo por beneficiario", rec.get("individual_max_eur"), eur)
                fact_line("Máximo por proyecto (consorcio)", rec.get("per_project_max_eur"), eur)
                fact_line("Dotación total de la convocatoria", rec.get("total_budget_eur"), eur)
                rate = (rec.get("funding_rate_pct") or {}).get("value")
                fact_line("Intensidad de la ayuda", rec.get("funding_rate_pct"), lambda v: f"{v:.0f} %")
                st.markdown(f"**Aportación propia:** {f'{100 - rate:.0f} % del presupuesto' if rate else 'desconocida (revisar bases)'}")
                fact_line("Modalidad", rec.get("funding_type"), lambda v: FT_LABEL.get(v, v))
                st.markdown("#### Plazos")
                fact_line("Apertura", rec.get("open_date"))
                fact_line("Cierre", rec.get("deadline"))
                if rec.get("deadline_text"):
                    st.caption(f"Plazo según la fuente: {rec['deadline_text']}")
            with right:
                st.markdown("#### Requisitos y elegibilidad")
                el = d.get("eligibility_detail") or {}
                st.markdown(f"**Veredicto:** {el.get('verdict', '—')}")
                for chk in el.get("checks", []):
                    mand = "" if chk.get("mandatory") else " *(no obligatorio)*"
                    st.markdown(f"{CHECK_ICON[chk['result']]} {chk['requirement']}{mand}"
                                + (f" — {chk['detail']}" if chk.get("detail") else ""))
                for req in rec.get("requirements", []):
                    st.markdown(f"• {req}")
                st.markdown("#### Carga de trabajo y justificación")
                cx = d["admin_complexity"]
                st.markdown(f"**Complejidad administrativa:** {cx} · esfuerzo orientativo "
                            f"{(scoring_cfg.get('effort_days') or {}).get(cx, '?')} días-persona")
                fact_line("Participación", rec.get("participation"))
                fact_line("Duración (meses)", rec.get("duration_months"))
                fact_line("Justificación", rec.get("justification_notes"))

            st.markdown("#### Riesgos")
            risks = []
            if d["lead_only"]:
                risks.append("Datos no verificados en fuente oficial")
            if sd.get("annual_individual_budget_eur") is None:
                risks.append("Importe individual desconocido")
            if d["participation"] == "consortium_required":
                risks.append("Requiere consorcio: dependencia de socios y coordinación")
            if d["funding_type"] in ("loan", "equity", "guarantee"):
                risks.append("No es fondo perdido: implica devolución o cesión de capital")
            if cx == "high":
                risks.append("Alta carga administrativa (memoria, justificación, posibles auditorías)")
            if d["deadline"] and date.fromisoformat(d["deadline"]) <= date.today() + timedelta(days=15):
                risks.append("Plazo de cierre muy próximo")
            risks += sd.get("caps_applied", []) + (sd.get("warnings") or [])
            for r in risks or ["Sin riesgos específicos detectados (revise igualmente las bases oficiales)"]:
                st.markdown(f"⚠️ {r}")

            with st.expander("Desglose de la puntuación"):
                st.dataframe(pd.DataFrame(sd.get("components", []))[["name", "weight", "raw", "points", "explanation"]],
                             hide_index=True, use_container_width=True)
            with st.expander(f"Historial de versiones ({len(d['versions'])})"):
                for v in d["versions"]:
                    st.markdown(f"**v{v['version']}** · {v['captured_at'][:16]}")
                    for ch in v["changes"]:
                        st.caption(f"{ch['kind']}: {ch['field']} {ch['old']} → {ch['new']}")
            if d["duplicates"]:
                with st.expander(f"Registros duplicados ({len(d['duplicates'])})"):
                    for x in d["duplicates"]:
                        st.markdown(f"- [{x['title']}]({x['source_url']})")
            with st.expander("Resumen / texto de la fuente"):
                st.write(rec.get("summary") or "—")

            st.markdown("#### Decisión")
            with st.form(f"fb-{call_id}"):
                decision = st.selectbox("Decisión", ["interested", "applying", "submitted", "won", "lost",
                                                     "not_interested", "discarded"])
                reasons = st.multiselect("Motivos", ["tech_fit", "budget_ok", "budget_too_small", "budget_too_large",
                                                     "too_complex", "consortium", "deadline_too_close", "no_capacity",
                                                     "not_eligible", "already_applied", "other"])
                comment = st.text_area("Comentario")
                if st.form_submit_button("Registrar decisión"):
                    res = api("POST", f"/opportunities/{call_id}/feedback",
                              json={"decision": decision, "reasons": reasons, "comment": comment or None})
                    if res:
                        st.success(f"Registrado. Nueva puntuación: {res['score']}")
            if d["feedback"]:
                st.caption("Decisiones previas: " + "; ".join(f"{f['decision']} ({f['created_at'][:10]})" for f in d["feedback"]))
            st.caption("Funding Radar no envía solicitudes ni documentación: la presentación es siempre manual.")

# --------------------------------------------------------------------------------------- fuentes
with tab_sources:
    srcs = api("GET", "/sources") or []
    st.dataframe(pd.DataFrame(srcs)[["key", "name", "status", "tier", "method", "connector", "reliability", "jurisdiction",
                                     "check_every_hours", "last_success_at", "consecutive_failures", "last_error",
                                     "discovered_by", "relevance_score"]] if srcs else pd.DataFrame(),
                 hide_index=True, use_container_width=True)
    cands = [s for s in srcs if s["status"] == "candidate"]
    if cands:
        st.markdown("#### Revisar fuentes candidatas")
        key = st.selectbox("Fuente", [s["key"] for s in cands])
        s = next(x for x in cands if x["key"] == key)
        st.json({k: s[k] for k in ("base_url", "discovered_by", "discovery_evidence", "terms_url", "notes")})
        col1, col2 = st.columns(2)
        if col1.button("Rechazar"):
            api("PATCH", f"/sources/{key}", params={"status": "rejected"})
            st.rerun()
        if col2.button("Activar (condiciones de uso revisadas)", disabled=not s["connector"],
                       help="Requiere un conector implementado"):
            api("PATCH", f"/sources/{key}", params={"status": "active", "terms_reviewed": True})
            st.rerun()

# --------------------------------------------------------------------------------------- ejecuciones
with tab_runs:
    runs = api("GET", "/runs") or []
    st.dataframe(pd.DataFrame(runs), hide_index=True, use_container_width=True)

# --------------------------------------------------------------------------------------- configuración
with tab_cfg:
    sc = get_config("scoring")
    st.markdown("#### Rango de presupuesto individual anual")
    b = sc.get("budget", {})
    with st.form("cfg"):
        c1, c2, c3, c4 = st.columns(4)
        pmin = c1.number_input("Preferente desde (€)", value=int(b.get("preferred_min_eur", 10000)), step=5000)
        pmax = c2.number_input("Preferente hasta (€)", value=int(b.get("preferred_max_eur", 100000)), step=5000)
        exc = c3.number_input("Excepcional hasta (€)", value=int(b.get("exceptional_max_eur", 150000)), step=5000)
        low = c4.number_input("Baja prioridad desde (€)", value=int(b.get("low_priority_above_eur", 200000)), step=10000)
        st.markdown("#### Pesos")
        w = sc.get("weights", {})
        cols = st.columns(len(w) or 1)
        new_w = {k: cols[i].number_input(k, value=float(v), step=1.0) for i, (k, v) in enumerate(w.items())}
        if st.form_submit_button("Guardar y recalcular"):
            api("PATCH", "/config/scoring", json={"budget": {"preferred_min_eur": pmin, "preferred_max_eur": pmax,
                                                             "exceptional_max_eur": exc, "low_priority_above_eur": low},
                                                  "weights": new_w})
            get_config.clear()
            st.success("Configuración guardada y puntuaciones recalculadas")
    with st.expander("Perfil de empresa (solo lectura; editar en config/company_profile.yaml o vía API)"):
        st.json(get_config("company"))
