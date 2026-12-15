# push_app_images_to_quay

Runs the customer's own python scripts to push the application images staged from
Harbor (`staging/roles/common/stage_app_content`) into the on-cluster Quay
(`configure_onprem_quay`).

## tl;dr

### To use this correctly:
- Run after `configure_onprem_quay` and after the bundle carrying `app-content/` has
  been unpacked (`provision-sno.yaml`/`mirror-refresh.yaml` do that).
- Put the scripts in `bastion/scripts/app-images/` (they ship with the `bastion/`
  tree in the bundle) and list them in `app_image_push_scripts` in
  `staging/inventory/inventory.yaml`.
- Set `quay_push_username`/`quay_push_password` (vault the password).
- `ansible-playbook push-app-images.yaml` from `bastion/playbooks`.

## Full Details

Scripts get `APP_CONTENT_DIR`, `QUAY_REGISTRY` (looked up from Quay's Route),
`QUAY_USERNAME`, `QUAY_PASSWORD` and `QUAY_CA_FILE` (the default Ingress CA, written
next to the content) in their environment — contract in
`bastion/scripts/app-images/README.md`.

Known gaps: this repo doesn't create Quay users, organizations or robot accounts, so
the account in `quay_push_*` and the target orgs/repos must exist (or the scripts
create them). The Quay retention policy (`configure_onprem_quay` "Image retention")
applies to what gets pushed here — push order matters if a script pushes many tags.
