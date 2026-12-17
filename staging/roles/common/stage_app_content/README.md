# stage_app_content

Runs the customer's own python scripts on the staging host to pull application
content (container images, manifests, helm charts) from Harbor, then tars the result
so `package_bastion_bundle` ships it inside the bastion bundle.

## tl;dr

### To use this correctly:
- Put the scripts in `staging/scripts/app-content/` (we don't have them — the customer
  supplies them) and list them, in order, in `app_content_scripts` in
  `staging/inventory/inventory.yaml`. Empty list = this role does nothing.
- Set `harbor_url`/`harbor_username`/`harbor_password` (vault the password).
- Scripts write everything into `$APP_CONTENT_DIR`; see that directory's README for the
  full contract.
- Runs as part of `stage-and-package.yaml`; or alone with `--tags stage_app_content`
  (then re-run `--tags package` to rebuild the bundle).

## Full Details

- Output: `<staging_root_dir>/app-content/` (what the scripts wrote) and
  `<staging_root_dir>/app-content.tar` + `.sha256`. The tar is plain (not gzip),
  since image layers are already compressed. `package_bastion_bundle` copies both
  into the bundle's `app-content/`; `unpack_bastion_bundle` verifies the checksum and
  extracts to `/opt/app-content/content` on the bastion (`app_content_dir`).
- The output directory is **not wiped** between runs so scripts can be incremental —
  delete it yourself to start clean. With `app_content_scripts` empty, any stale tar
  from an earlier run is removed so it can't be bundled by mistake.
- Scripts run with Ansible's own python interpreter, so modules they need (e.g.
  `requests`) must be installed in that venv. Credentials are passed via environment
  only; scripts must not print them.
- Each script has a `app_content_script_timeout` (default 8h) hard ceiling.
- Pushing the content into Quay is the bastion's `push_app_images_to_quay`.
