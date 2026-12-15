# Blog SEO Auditor

Streamlit app that audits blog posts for five checks, each scored Pass / Partial / Fail:

| Check | Pass | Partial | Fail |
|---|---|---|---|
| Author schema | Article JSON-LD with Person author + url + sameAs | Author is a string, or missing name/url/sameAs | No Article schema or no author |
| Author byline | Visible, linked byline | Unlinked, text-only, or meta-only byline | None |
| Table of contents | TOC whose anchors all resolve to heading ids | TOC with broken anchors / unlabelled anchor list | None |
| Author page indexability | 200, no noindex, not robots-blocked, self-canonical | Indexable but canonical missing/different | 404, noindex, blocked, or no author URL |
| Blog-to-service links | Enough in-body links to service URLs with descriptive anchors | Only generic anchors ("click here") | No service links |

## Run locally
```bash
pip install -r requirements.txt
streamlit run app.py
```

## Deploy via GitHub
1. Push this folder to a GitHub repo.
2. Go to https://share.streamlit.io, click **New app**, pick the repo, branch and `app.py`.
3. Deploy.

## Notes
- Pages rendered purely by JavaScript (schema/TOC injected client-side) will be read as missing.
- Configure the service URL patterns in the sidebar to match your site.
