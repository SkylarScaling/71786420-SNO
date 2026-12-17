# Application image push scripts (bastion)

Put the customer's python scripts here. `push_app_images_to_quay` runs the ones listed
in `app_image_push_scripts` (`staging/inventory/inventory.yaml`), in order, via
`bastion/playbooks/push-app-images.yaml`. This directory travels to the bastion in the
bundle with the rest of `bastion/`.

## Contract

- Run as `python3 <script> <args>` from this directory, under Ansible's own python
  (its venv).
- Environment: `APP_CONTENT_DIR` (the extracted content staged from Harbor — read
  images/manifests/charts from here), `QUAY_REGISTRY` (Quay's route hostname),
  `QUAY_USERNAME`, `QUAY_PASSWORD`, `QUAY_CA_FILE` (CA that signs Quay's route — pass
  to your registry client, e.g. `skopeo --dest-cert-dir`/`requests verify=`).
  Don't print the password.
- Exit non-zero on failure; make scripts safe to re-run.
- Creating the target Quay organization/repositories is the script's job — this repo
  doesn't bootstrap Quay users or orgs.
