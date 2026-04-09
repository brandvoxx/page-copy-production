# Page Copy Production

Full-page SEO copy generation for blog posts, case studies, and glossary pages. Part of the BrandVoxx Copy Automation Suite.

## What it does

Generates complete, structured long-form pages section by section using:
- GSC + DataForSEO keyword research pipeline (same as the rest of the suite)
- Competitor scraping filtered by business type and page type relevance
- Research-backed page templates with keyword distribution across sections
- LSI keyword injection per section from DFS keyword ideas
- PAA questions for FAQ sections
- Output to Google Docs, one doc per URL

## Page types

- **Blog**: Standard Informational, Listicle, How-to/Guide, Comparison
- **Case Study**: B2B (Situation, Trigger, Barrier, Solution, Results structure)
- **Glossary**: Definition, expanded explanation, examples, related terms

## Template modes

- **Predefined**: Pick from research-backed templates per page type
- **Auto-detect**: Scrapes the existing URL and infers section structure for rewrites
- **Custom**: Define your own sections (Name | min_words-max_words, one per line)

## Sheet input columns

| Column | Required | Notes |
|---|---|---|
| URL | Yes | The page URL |
| Keywords | No | Comma-separated seed keywords. If empty, built from GSC + DFS |
| H1 | No | Used as topic signal in prompts |
| Page Type | No | Overrides the UI selection per row |

## Sheet output columns written back

| Column | Content |
|---|---|
| Doc Link | Google Doc URL for the generated page |
| Status | success or error message |
| Word Count | Total words generated |

## Setup

1. Add service account to Google Sheets, GSC property, and Google Drive folder
2. Upload service account JSON in the sidebar
3. Enter DataForSEO credentials (login: mo@brandvoxx.com)
4. Enter AI provider API key
5. Paste Sheet URL and map columns
6. Select page type, business type, and template mode
7. Run

## Part of the suite

- `meta-copy-production` - Title tags, meta descriptions, H1s
- `page-intro-production` - Page intro paragraphs
- `faq-copy-production` - FAQ sections from PAA data
- `page-copy-production` - Full page copy (this app)
