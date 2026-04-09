import re
from googleapiclient.discovery import build
from google.oauth2.service_account import Credentials


SCOPES = [
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/drive.file",
]


def get_docs_client(service_account_info: dict):
    creds = Credentials.from_service_account_info(service_account_info, scopes=SCOPES)
    return build("docs", "v1", credentials=creds)


def get_drive_client(service_account_info: dict):
    creds = Credentials.from_service_account_info(service_account_info, scopes=SCOPES)
    return build("drive", "v3", credentials=creds)


def create_page_doc(
    service_account_info: dict,
    title: str,
    url: str,
    page_type: str,
    template_name: str,
    primary_keyword: str,
    section_results: dict,
    template_sections: list,
    keyword_assignment: dict,
    word_count: int,
    competitor_urls: list,
    folder_id: str = None,
) -> str:
    """
    Creates a Google Doc with the full generated page copy.
    Returns the Doc URL.

    Structure:
    - Metadata block at top (URL, type, template, keyword, word count)
    - Full page copy with H1/H2 headings preserved
    - Diagnostic block at bottom
    """
    docs_service = get_docs_client(service_account_info)
    drive_service = get_drive_client(service_account_info)

    doc = docs_service.documents().create(body={"title": title}).execute()
    doc_id = doc["documentId"]

    if folder_id:
        try:
            file = drive_service.files().get(fileId=doc_id, fields="parents").execute()
            previous_parents = ",".join(file.get("parents", []))
            drive_service.files().update(
                fileId=doc_id,
                addParents=folder_id,
                removeParents=previous_parents,
                fields="id, parents",
            ).execute()
        except Exception:
            pass

    requests_body = _build_requests(
        url=url,
        page_type=page_type,
        template_name=template_name,
        primary_keyword=primary_keyword,
        section_results=section_results,
        template_sections=template_sections,
        keyword_assignment=keyword_assignment,
        word_count=word_count,
        competitor_urls=competitor_urls,
    )

    if requests_body:
        docs_service.documents().batchUpdate(
            documentId=doc_id,
            body={"requests": requests_body}
        ).execute()

    return f"https://docs.google.com/document/d/{doc_id}/edit"


def _build_requests(
    url, page_type, template_name, primary_keyword,
    section_results, template_sections, keyword_assignment,
    word_count, competitor_urls,
):
    """
    Builds the batchUpdate requests list to populate the doc.
    Inserts text from the end of document backward to preserve index positions.
    We use a simpler approach: build the full text first, then insert with heading styles.
    """
    requests = []
    index = 1

    def insert_text(text, style="NORMAL_TEXT"):
        nonlocal index
        text = text + "\n"
        requests.append({
            "insertText": {
                "location": {"index": index},
                "text": text,
            }
        })
        requests.append({
            "updateParagraphStyle": {
                "range": {"startIndex": index, "endIndex": index + len(text)},
                "paragraphStyle": {"namedStyleType": style},
                "fields": "namedStyleType",
            }
        })
        index += len(text)

    # Metadata block
    insert_text("PAGE METADATA", "HEADING_3")
    insert_text(f"URL: {url}")
    insert_text(f"Page Type: {page_type}")
    insert_text(f"Template: {template_name}")
    insert_text(f"Primary Keyword: {primary_keyword}")
    insert_text(f"Total Word Count: {word_count}")
    insert_text(" ")

    insert_text("GENERATED COPY", "HEADING_3")
    insert_text(" ")

    # Page copy section by section
    for section in template_sections:
        sec_name = section["name"]
        text = section_results.get(sec_name, "")
        if not text:
            continue

        heading_level = section.get("heading_level", "none")
        lines = text.splitlines()

        for line in lines:
            line = line.strip()
            if not line:
                continue
            if line.startswith("# "):
                insert_text(line[2:], "HEADING_1")
            elif line.startswith("## "):
                insert_text(line[3:], "HEADING_2")
            elif line.startswith("### "):
                insert_text(line[4:], "HEADING_3")
            else:
                insert_text(line, "NORMAL_TEXT")

        insert_text(" ")

    # Diagnostic block
    insert_text("DIAGNOSTICS", "HEADING_3")
    insert_text(f"Competitors scraped: {', '.join(competitor_urls) if competitor_urls else 'None'}")

    for section in template_sections:
        sec_name = section["name"]
        assign = keyword_assignment.get(sec_name, {})
        primary = assign.get("primary", "")
        supporting = assign.get("supporting", "")
        text = section_results.get(sec_name, "")
        wc = len(text.split()) if text else 0
        kw_note = f"primary={primary}" if primary else f"supporting={supporting}" if supporting else "lsi/none"
        insert_text(f"{section['label']}: {wc} words | {kw_note}")

    return requests
