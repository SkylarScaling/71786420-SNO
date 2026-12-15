# Application content scripts (staging)

Put the customer's python scripts here. `stage_app_content` runs the ones listed in
`app_content_scripts` (`staging/inventory/inventory.yaml`), in order, on the staging
host, and tars their output into the bundle sent to the bastion.

## Contract

- Run as `python3 <script> <args>` from this directory, under Ansible's own python
  (its venv) — install any module a script needs there.
- Environment: `APP_CONTENT_DIR` (write **everything** here: images, manifests, helm
  charts — any layout, it's tarred as-is), `HARBOR_URL`, `HARBOR_USERNAME`,
  `HARBOR_PASSWORD`. Don't print the password.
- Exit non-zero on failure. Scripts may be re-run; `APP_CONTENT_DIR` is not wiped
  between runs, so make them idempotent (skip what's already there).
- Image content should be in a form the push scripts on the bastion can consume
  (e.g. `skopeo copy ... dir:`/`oci-archive:` layouts) — agree the format with
  `bastion/scripts/app-images/`.
