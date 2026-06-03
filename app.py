import streamlit as st
import pandas as pd
import json
import re
import time

from utils.sheets import get_sheets_client, load_sheet, write_results
from utils.dfs import (
    get_search_volume, get_keyword_difficulty, get_ranked_keywords_for_url,
    get_keyword_ideas, get_serp_content,
)
from utils.keyword import rank_keywords, merge_keyword_pools, assign_keywords_to_sections
from utils.scraper import (
    scrape_url, infer_template_from_scrape,
    map_competitor_sections, classify_competitor_relevance,
    is_editorial_competitor,
)
from utils.templates import (
    TEMPLATES, get_templates_for_page_type, get_template, parse_custom_template,
)
from utils.copy_gen import generate_page
from utils.niches import get_niche_context, NICHES
from utils.docx_export import build_docx


st.set_page_config(page_title="Page Copy Production", layout="wide")
st.title("Page Copy Production")
st.caption("Full page copy generation: blogs, case studies, glossary pages.")

# ── Sidebar ───────────────────────────────────────────────────────────────────

with st.sidebar:
    st.header("Credentials")

    sa_file = st.file_uploader(
        "Service Account JSON", type=["json"],
        help="Same service account used for Google Sheets, GSC, and Google Docs."
    )

    dfs_login = st.text_input("DataForSEO Login", value="mo@brandvoxx.com")
    dfs_password = st.text_input("DataForSEO Password", type="password")

    st.divider()
    st.header("AI Provider")

    provider = st.selectbox("Provider", ["Claude", "OpenAI", "Gemini", "Mistral", "Groq"])
    api_key = st.text_input(f"{provider} API Key", type="password")

    st.divider()
    st.header("Job Config")

    location_code = st.number_input("DFS Location Code", value=2840, step=1)
    st.divider()
    st.header("Brand Settings")

    brand_name = st.text_input("Brand Name (exact casing)")
    include_brand = st.checkbox("Include brand name in copy", value=True)
    full_brand_name = st.text_input(
        "Full Brand Name (optional)",
        help="Expanded form for abbreviation filtering, e.g. DSB = Dayson Shalabi Burkert"
    )
    manual_branded = st.text_area(
        "Additional branded terms (one per line)",
        height=80,
    )
    exclude_branded = st.checkbox("Exclude branded keywords from scoring", value=True)

    st.divider()
    st.header("Copy Settings")

    min_volume = st.number_input("Min keyword volume", value=10, step=1)
    position_cutoff = st.number_input(
        "Exclude position", value=1.0, step=0.5,
        help="Keywords at exactly this position are excluded (default 1.0)"
    )
    st.markdown("---")
    forbidden_phrases = st.text_area(
        "Forbidden Phrases (one per line)",
        placeholder="best in class\nworld-class\namazing",
        height=80,
        help="Phrases the AI must never use. Applied to every section in this run."
    )
    # Niche selection
    _niche_groups = {}
    for _nk, _nv in NICHES.items():
        _niche_groups.setdefault(_nv["group"], []).append((_nk, _nv["label"]))
    _niche_options = [("none", "No specific niche")]
    for _grp in ["B2B", "Service / Local", "Ecommerce"]:
        for _nk, _nlabel in _niche_groups.get(_grp, []):
            _niche_options.append((_nk, f"{_grp}: {_nlabel}"))
    _niche_keys = [k for k, _ in _niche_options]
    _niche_labels = [l for _, l in _niche_options]
    _niche_idx = st.session_state.get("pagecopy_niche_idx", 0)
    selected_niche_idx = st.selectbox(
        "Niche",
        range(len(_niche_options)),
        format_func=lambda i: _niche_labels[i],
        index=_niche_idx,
        key="pagecopy_niche_select"
    )
    selected_niche = _niche_keys[selected_niche_idx]
    st.session_state["pagecopy_niche_idx"] = selected_niche_idx


# ── Main body ─────────────────────────────────────────────────────────────────

sheet_url = st.text_input("Google Sheet URL", placeholder="https://docs.google.com/spreadsheets/d/...")
worksheet_name = st.text_input("Worksheet name (blank = first sheet)", value="")

st.divider()

# ── Page type and template selection ─────────────────────────────────────────

col1, col2 = st.columns(2)

with col1:
    page_type = st.selectbox(
        "Page Type",
        ["blog", "case_study", "glossary"],
        format_func=lambda x: {"blog": "Blog Post", "case_study": "Case Study", "glossary": "Glossary Page"}[x]
    )
    business_type = st.selectbox(
        "Business Type",
        ["b2b", "b2c", "ecommerce", "service", "local", "general"],
        format_func=lambda x: x.upper() if x in ("b2b", "b2c") else x.capitalize()
    )

with col2:
    template_mode = st.radio(
        "Template Mode",
        ["Predefined", "Auto-detect from existing page", "Custom"],
        help=(
            "Predefined: pick from research-backed templates.\n"
            "Auto-detect: scrape the existing URL and infer structure.\n"
            "Custom: define your own sections."
        )
    )

# Template picker (predefined mode)
selected_template_key = None
if template_mode == "Predefined":
    page_templates = get_templates_for_page_type(page_type)
    template_options = {k: v["name"] for k, v in page_templates.items()}
    selected_template_key = st.selectbox(
        "Template",
        list(template_options.keys()),
        format_func=lambda k: template_options[k]
    )
    chosen = page_templates.get(selected_template_key, {})
    if chosen.get("description"):
        st.caption(chosen["description"])

# Custom template input
custom_template_text = ""
if template_mode == "Custom":
    st.markdown("**Define your sections** (one per line: `Section Name | min_words-max_words`)")
    custom_template_text = st.text_area(
        "Custom sections",
        placeholder="Introduction | 100-160\nHow It Works | 200-300\nFAQ | 150-250\nNext Steps | 60-100",
        height=150,
    )

st.divider()

# ── Optional inputs ───────────────────────────────────────────────────────────

with st.expander("Optional: Client Brief", expanded=False):
    client_brief = st.text_area(
        "Client brief / notes",
        height=150,
        help="Context about the client, specific claims, key differentiators, or tone notes. Injected into each section prompt.",
        placeholder="e.g. Client specialises in mid-market SaaS companies. Key differentiators: 48hr implementation, no setup fees. Tone: confident but not boastful."
    )

# ── Load sheet ────────────────────────────────────────────────────────────────

st.subheader("1. Load Sheet")
load_btn = st.button("Load Sheet")

if load_btn:
    errors = []
    if not sa_file:
        errors.append("Service account JSON is required.")
    if not sheet_url:
        errors.append("Sheet URL is required.")
    if errors:
        for e in errors:
            st.error(e)
    else:
        try:
            sa_info = json.load(sa_file)
            sheets_client = get_sheets_client(sa_info)
            ws, df = load_sheet(sheets_client, sheet_url, worksheet_name)
            st.session_state["ws"] = ws
            st.session_state["df"] = df
            st.session_state["sa_info"] = sa_info
            st.success(f"Loaded {len(df)} rows.")
            st.dataframe(df.head(5), use_container_width=True)
        except Exception as e:
            st.error(f"Sheet load failed: {e}")

# ── Column mapping ────────────────────────────────────────────────────────────

if "df" in st.session_state:
    df = st.session_state["df"]
    cols = ["(none)"] + list(df.columns)

    st.subheader("2. Map Columns")
    cm1, cm2, cm3, cm4 = st.columns(4)
    with cm1:
        url_col = st.selectbox("URL column", cols, index=1 if len(cols) > 1 else 0)
    with cm2:
        keyword_col = st.selectbox("Keywords column (optional)", cols)
    with cm3:
        h1_col = st.selectbox("H1 column (optional)", cols)
    with cm4:
        pagetype_col = st.selectbox("Page Type column (optional, overrides UI)", cols)

    # ── Run ───────────────────────────────────────────────────────────────────

    st.subheader("3. Run")
    run_btn = st.button("Generate Page Copy", type="primary")

    if run_btn:
        sa_info = st.session_state.get("sa_info")
        ws = st.session_state.get("ws")
        df = st.session_state["df"].copy()

        errors = []
        if not sa_file and not sa_info:
            errors.append("Service account JSON is required.")
        if not api_key:
            errors.append(f"{provider} API key is required.")
        if not dfs_password:
            errors.append("DataForSEO password is required.")
        if url_col == "(none)":
            errors.append("URL column must be mapped.")
        if template_mode == "Predefined" and not selected_template_key:
            errors.append("Select a template.")
        if template_mode == "Custom" and not custom_template_text.strip():
            errors.append("Enter at least one section in the custom template.")

        if errors:
            for e in errors:
                st.error(e)
            st.stop()

        # Build brand terms list
        brand_terms = [t for t in [brand_name] + full_brand_name.split() if t.strip()]
        if manual_branded:
            brand_terms += [t.strip() for t in manual_branded.splitlines() if t.strip()]

        # GSC client
        result_doc_links = []
        result_statuses = []
        result_word_counts = []

        progress = st.progress(0)
        status_box = st.empty()

        total_rows = len(df)

        for row_idx, row in df.iterrows():
            url = str(row.get(url_col, "")).strip()
            if not url:
                result_doc_links.append("")
                result_statuses.append("skipped: no URL")
                result_word_counts.append("")
                continue

            manual_kws = []
            if keyword_col != "(none)" and row.get(keyword_col):
                manual_kws = [k.strip() for k in str(row[keyword_col]).split(",") if k.strip()]

            h1 = str(row.get(h1_col, "")).strip() if h1_col != "(none)" else ""

            row_page_type = page_type
            if pagetype_col != "(none)" and row.get(pagetype_col):
                row_page_type = str(row[pagetype_col]).strip().lower().replace(" ", "_")

            status_box.info(f"Row {row_idx + 1}/{total_rows}: {url}")

            try:
                # ── Keyword pipeline (DFS ranked keywords + manual only) ───

                dfs_ranked = get_ranked_keywords_for_url(url, dfs_login, dfs_password, int(location_code))

                all_kws = list({r["keyword"] for r in dfs_ranked} | set(manual_kws))
                all_kws = [k for k in all_kws if k]

                vol_map = {}
                diff_map = {}
                if all_kws:
                    try:
                        vol_map = get_search_volume(all_kws, dfs_login, dfs_password, int(location_code))
                    except Exception:
                        pass
                    try:
                        diff_map = get_keyword_difficulty(all_kws, dfs_login, dfs_password, int(location_code))
                    except Exception:
                        pass

                pool = merge_keyword_pools([], dfs_ranked, manual_kws, vol_map, diff_map)
                pool = [k for k in pool if k.get("volume", 0) >= min_volume]

                ranked = rank_keywords(
                    pool, brand_terms, h1=h1,
                    exclude_position_one=(position_cutoff == 1.0)
                )
                if exclude_branded:
                    ranked = [k for k in ranked if not k.get("branded")]

                if not ranked and manual_kws:
                    ranked = [{"keyword": k, "volume": 10, "difficulty": 1, "score": 1.0, "branded": False} for k in manual_kws]

                primary_keyword = ranked[0]["keyword"] if ranked else (manual_kws[0] if manual_kws else "")

                # ── Single SERP call: organic + PAA + AI Overview ─────────

                serp_data = {"organic": [], "paa": [], "ai_overview": ""}
                if primary_keyword:
                    status_box.info(f"Row {row_idx + 1}/{total_rows}: {url} | Fetching SERP data...")
                    try:
                        serp_data = get_serp_content(primary_keyword, dfs_login, dfs_password, int(location_code))
                    except Exception as e:
                        st.warning(f"SERP fetch failed for row {row_idx + 1}: {e}")

                paa_questions = serp_data.get("paa", [])
                ai_overview = serp_data.get("ai_overview", "")

                # ── Template resolution ───────────────────────────────────

                if template_mode == "Auto-detect from existing page":
                    status_box.info(f"Row {row_idx + 1}/{total_rows}: {url} | Scraping existing page...")
                    scraped_existing = scrape_url(url)
                    inferred_sections = infer_template_from_scrape(scraped_existing)
                    if inferred_sections:
                        template = {
                            "name": "Auto-detected",
                            "page_type": row_page_type,
                            "description": "Inferred from existing page structure.",
                            "sections": inferred_sections,
                        }
                    else:
                        template = get_template(
                            "blog_standard" if row_page_type == "blog"
                            else "case_study_b2b" if row_page_type == "case_study"
                            else "glossary"
                        )
                elif template_mode == "Custom":
                    template = parse_custom_template(custom_template_text, row_page_type)
                else:
                    template = get_template(selected_template_key)

                section_names = [s["name"] for s in template["sections"]]
                keyword_assignment = assign_keywords_to_sections(ranked, section_names)

                # ── LSI keywords per supporting keyword ───────────────────

                lsi_map = {}
                supporting_kws = list({v["supporting"] for v in keyword_assignment.values() if v.get("supporting")})
                for sk in supporting_kws[:3]:
                    try:
                        ideas = get_keyword_ideas(sk, dfs_login, dfs_password, int(location_code), limit=10)
                        lsi_map[sk] = [i["keyword"] for i in ideas[:3]]
                    except Exception:
                        lsi_map[sk] = []

                # ── Competitor scrape (editorial only) ────────────────────

                competitor_urls_used = []
                competitor_section_map = {s["name"]: [] for s in template["sections"]}
                organic_results = serp_data.get("organic", [])

                if organic_results:
                    status_box.info(f"Row {row_idx + 1}/{total_rows}: {url} | Scraping competitors...")
                    try:
                        scored_competitors = []
                        for sr in organic_results:
                            comp_url = sr["url"]
                            # Skip client's own URL
                            from urllib.parse import urlparse
                            client_domain = urlparse(url).netloc
                            comp_domain = urlparse(comp_url).netloc
                            if client_domain and client_domain in comp_domain:
                                continue

                            sc = scrape_url(comp_url)
                            if not sc["success"]:
                                continue

                            # Hard filter first - blocks product pages, marketplaces etc
                            if not is_editorial_competitor(sc, row_page_type):
                                continue

                            relevance = classify_competitor_relevance(sc, business_type, row_page_type)
                            sc["relevance"] = relevance
                            sc["comp_url"] = comp_url
                            scored_competitors.append(sc)

                        scored_competitors.sort(key=lambda x: x["relevance"], reverse=True)
                        top_competitors = scored_competitors[:3]
                        competitor_urls_used = [c["comp_url"] for c in top_competitors]

                        if top_competitors:
                            competitor_section_map = map_competitor_sections(
                                top_competitors, template["sections"]
                            )
                    except Exception as e:
                        st.warning(f"Competitor scrape failed for row {row_idx + 1}: {e}")

                # ── Existing page scrape ──────────────────────────────────

                client_existing_content = ""
                if template_mode != "Auto-detect from existing page":
                    try:
                        existing_scrape = scrape_url(url)
                        if existing_scrape["success"]:
                            client_existing_content = existing_scrape["body_text"][:800]
                    except Exception:
                        pass

                # ── H1 fallback ───────────────────────────────────────────

                if not h1 and primary_keyword:
                    h1 = primary_keyword.title()

                # ── Generation ────────────────────────────────────────────

                def section_progress(i, total, label):
                    progress.progress((row_idx / total_rows) + (i / total / total_rows))
                    status_box.info(f"Row {row_idx + 1}/{total_rows}: {url} | Generating: {label}")

                # Merge niche context into client_brief
                _niche_ctx = get_niche_context(selected_niche)
                _base_brief = client_brief if "client_brief" in dir() else ""
                _effective_brief = (
                    _base_brief + "\n\n" + _niche_ctx
                    if _base_brief.strip() and _niche_ctx
                    else _niche_ctx or _base_brief
                )
                _forbidden_str = "\n".join(
                    p.strip() for p in forbidden_phrases.strip().splitlines() if p.strip()
                )
                section_results = generate_page(
                    template=template,
                    keyword_assignment=keyword_assignment,
                    lsi_keywords=lsi_map,
                    business_type=business_type,
                    brand_name=brand_name,
                    h1=h1,
                    page_type=row_page_type,
                    paa_questions=paa_questions,
                    ai_overview=ai_overview,
                    competitor_section_map=competitor_section_map,
                    client_brief=_effective_brief,
                    client_existing_content=client_existing_content,
                    provider=provider,
                    api_key=api_key,
                    progress_callback=section_progress,
                    forbidden_phrases=_forbidden_str,
                    include_brand=include_brand,
                )

                # ── Build docx in memory ──────────────────────────────────

                doc_title = f"{h1 or primary_keyword or url}"
                docx_bytes = build_docx(
                    url=url,
                    page_type=row_page_type,
                    template_name=template["name"],
                    primary_keyword=primary_keyword,
                    section_results=section_results,
                    template_sections=template["sections"],
                    keyword_assignment=keyword_assignment,
                    word_count=section_results.get("_word_count", 0),
                    competitor_urls=competitor_urls_used,
                    h1=h1,
                )

                result_doc_links.append(docx_bytes)
                result_statuses.append("success")
                result_word_counts.append(str(section_results.get("_word_count", 0)))

            except Exception as e:
                result_doc_links.append("")
                result_statuses.append(f"error: {e}")
                result_word_counts.append("")
                st.error(f"Row {row_idx + 1} failed: {e}")

            progress.progress((row_idx + 1) / total_rows)

        # ── Write back to sheet ───────────────────────────────────────────

        df["Status"] = result_statuses
        df["Word Count"] = result_word_counts

        st.session_state["result_df"] = df
        st.session_state["result_docs"] = result_doc_links

        try:
            write_results(ws, df, {
                "Status": "Status",
                "Word Count": "Word Count",
            })
            st.success("Results written back to sheet.")
        except Exception as e:
            st.error(f"Sheet write-back failed: {e}")

        status_box.empty()
        progress.empty()

# ── Results ───────────────────────────────────────────────────────────────────

if "result_df" in st.session_state:
    st.subheader("Results")
    rdf = st.session_state["result_df"]
    docs = st.session_state.get("result_docs", [])

    for i, (_, row) in enumerate(rdf.iterrows()):
        status = row.get("Status", "")
        wc = row.get("Word Count", "")
        url_val = row.get(url_col, f"Row {i + 1}") if "url_col" in dir() else f"Row {i + 1}"

        col_a, col_b, col_c = st.columns([3, 1, 1])
        with col_a:
            st.write(url_val)
        with col_b:
            st.caption(f"{wc} words" if wc else status)
        with col_c:
            if i < len(docs) and docs[i] and status == "success":
                safe_name = re.sub(r"[^a-z0-9_-]", "_", str(url_val).lower())[:60]
                st.download_button(
                    label="Download .docx",
                    data=docs[i],
                    file_name=f"{safe_name}.docx",
                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    key=f"dl_{i}",
                )
            else:
                st.caption(status)
