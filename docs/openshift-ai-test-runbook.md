# OpenShift AI 3.5.5 — disconnected test install (manual runbook)

A minimal, manual procedure for test-installing Red Hat OpenShift AI (RHOAI) 3.5.5
using Red Hat's
[`rhoai-3.5.5-imagesetconfig.yaml`](https://github.com/red-hat-data-services/rhoai-disconnected-install-helper/blob/main/rhoai-3.5.5-imagesetconfig.yaml)
helper file. It reuses this repo's existing mirroring pipeline (no separate
`oc-mirror` run, so no extra IDMS/ITMS objects); the operator install itself is manual.
This is **not** an automated, supported-by-this-repo feature — no `configure_*` role
manages RHOAI.

**What the helper file's `additionalImages` are:** images the RHOAI operator pulls at
runtime, when a user starts a workbench or runs a job. They aren't part of the
operator bundle, so `oc-mirror` can't find them on its own. All are pinned by digest:

| Images | Count | Used for |
|---|---|---|
| `registry.redhat.io/rhoai/odh-workbench-*` | 32 | Workbench (notebook) images users pick in the dashboard: Jupyter minimal/datascience/PyTorch/TensorFlow/TrustyAI, code-server; CPU, CUDA and ROCm variants; Python 3.11 and 3.12. Most 3.12 images are listed twice (current and previous version, both selectable) |
| `registry.redhat.io/rhoai/odh-pipeline-runtime-*` | 7 | Images that AI pipeline steps run in |
| `quay.io/modh/ray` | 5 | Ray runtime for distributed workloads |
| `quay.io/modh/fms-hf-tuning` | 1 | Model fine-tuning jobs |
| `registry.redhat.io/rhoai/odh-th06-*` | 3 | PyTorch base images (CPU, CUDA, ROCm) for training jobs (purpose inferred from the image names) |

Without GPUs, the CUDA/ROCm images can be skipped (48 → 21 images, see step 2).
Images for components you don't enable (e.g. pipelines, Ray) are only needed once you
enable them.

Scope: dashboard + workbenches only. Pipelines, model serving, model registry,
distributed training and GPUs need extra operators/storage and are out of scope here.

## 0. Prerequisites

- [ ] SNO node has at least **32 vCPU / 128 GiB RAM** free for RHOAI on top of the
      existing workloads (`oc describe node | grep -A6 Allocatable`).
- [ ] A default StorageClass exists (`oc get sc` shows `(default)`).
- [ ] An identity provider is configured, with a non-`kubeadmin` user that has
      `cluster-admin`. `kubeadmin` can't log in to the RHOAI dashboard.
- [ ] Open Data Hub is not installed (`oc get csv -A | grep -i opendatahub` is empty).
- [ ] The staging host can reach `registry.redhat.io` **and `quay.io`** (the Ray and
      fms-hf-tuning images are on `quay.io/modh`).
- [ ] **Large free disk under `staging_root_dir`.** A test run measured ~392 GB of
      cache for `rhods-operator` alone (148 images) and ~662 GB with the 48
      `additionalImages`; archives need about the same again. The mirroring step now
      runs the additional images as their own pass (or with the operators, when
      there's only one operator batch), can put the cache on a separate
      volume (`oc_mirror_staging_cache_dir`), and fails early below `oc_mirror_min_free_gb`
      (set it to the total the run needs; it's checked once, before the first pass). See `stage_mirror_content`'s README
      "Disk sizing". Skipping CUDA/ROCm images (step 2) cuts the size substantially.
      The bastion registry needs space for the full content (~660 GB, less without
      GPU images).

## 1. Confirm 3.5.5 is the channel head (staging)

This pipeline mirrors the head of each channel, so the helper file must match it:

```bash
oc-mirror list operators \
  --catalog=registry.redhat.io/redhat/redhat-operator-index:v4.22 \
  --package=rhods-operator --channel=stable-3.5
```

If the head is newer than 3.5.5, use the helper file for that version instead
(`rhoai-3.5.<z>-imagesetconfig.yaml`) and substitute it in the steps below.

## 2. Add RHOAI to the inventory (staging)

Download the helper file and print its image list:

```bash
curl -sLO https://raw.githubusercontent.com/red-hat-data-services/rhoai-disconnected-install-helper/main/rhoai-3.5.5-imagesetconfig.yaml
python3 -c 'import sys,yaml; d=yaml.safe_load(open(sys.argv[1])); print("\n".join("      - " + i["name"] for i in d["mirror"]["additionalImages"]))' \
  rhoai-3.5.5-imagesetconfig.yaml > rhoai-images.txt
```

In `staging/inventory/inventory.yaml` (`vars:`), add:

```yaml
    oc_mirror_operator_packages_extra:
      - { name: rhods-operator, channel: stable-3.5 }

    oc_mirror_additional_images:
      # Setting this replaces the role's default list — keep its current entries
      # (staging/roles/common/stage_mirror_content/defaults/main.yaml), then append:
      # <paste the contents of rhoai-images.txt here>

    # No GPUs: skip the CUDA/ROCm images (48 -> 21) instead of editing the list
    oc_mirror_additional_images_exclude_regex: "cuda|rocm"
    # Optional guard: total free GiB the run needs, checked once before the first pass
    oc_mirror_min_free_gb: 900
```

### Reducing the size for a subset of components

If only some components are enabled (e.g. Dashboard, Workbenches, AI Pipelines, Model
Registry), skip the images for the rest. This is inferred from image names, not from a
Red Hat component-to-image list — confirm with a Red Hat OpenShift AI SME and a test
install before relying on it.

```yaml
    # Operator images for components that stay Removed (KServe/llm-d/vLLM, training,
    # TrustyAI, Feast, MLflow, OGX/Llama Stack, Ray, Spark, MCP lifecycle)
    oc_mirror_blocked_images:
      - "/(odh-)?vllm-"
      - "instructlab"
      - "/odh-(training-|trainer-|th-torch-)"
      - "/odh-(kserve|llm-d|maas-|mlserver|openvino|latency-predictor|ai-gateway|workload-variant|ogx|trustyai|ta-lmes|fms-guardrails|guardrails|built-in-detector|feast|feature-server|mlflow|kuberay|spark|mcp-lifecycle)"
    # Additional images: unused components' images and, with NVIDIA GPUs only, ROCm
    oc_mirror_additional_images_exclude_regex: "rocm|modh/ray|fms-hf-tuning|odh-th06"
```

On the measured run this blocks 69 of the 143 operator image repositories and keeps 28
of the 48 additional images. Keep the images for the workbench and pipeline-runtime
types your users actually pick; GPU workbench images are only needed if notebooks or
pipelines run GPU work. Workbench images you don't mirror still show in the dashboard —
disable them under Settings → Workbench images (verify), or users get `ImagePullBackOff`.

## 3. Mirror and transfer

Same as any operator addition ([cluster-upgrades.md](cluster-upgrades.md) §2, steps 2–4):

```bash
# staging
cd staging/playbooks && ansible-playbook stage-and-package.yaml
# copy the bundle to the bastion, then on the bastion:
cd bastion/playbooks && ansible-playbook mirror-refresh.yaml
```

Confirm the operator is visible to OLM:

```bash
oc get packagemanifest rhods-operator -n openshift-marketplace
oc get catalogsource -n openshift-marketplace   # note the redhat catalog's name
```

## 4. Install the operator

```bash
cat <<'EOF' | oc apply -f -
apiVersion: v1
kind: Namespace
metadata:
  name: redhat-ods-operator
---
apiVersion: operators.coreos.com/v1
kind: OperatorGroup
metadata:
  name: rhods-operator
  namespace: redhat-ods-operator
---
apiVersion: operators.coreos.com/v1alpha1
kind: Subscription
metadata:
  name: rhods-operator
  namespace: redhat-ods-operator
spec:
  name: rhods-operator
  channel: stable-3.5
  startingCSV: rhods-operator.3.5.5
  source: redhat-operators          # the catalog name from step 3
  sourceNamespace: openshift-marketplace
  installPlanApproval: Automatic
EOF

oc get csv -n redhat-ods-operator -w            # wait for Succeeded
oc get dscinitialization default-dsci            # wait for Phase: Ready
```

## 5. Enable dashboard and workbenches

```bash
cat <<'EOF' | oc apply -f -
apiVersion: datasciencecluster.opendatahub.io/v2
kind: DataScienceCluster
metadata:
  name: default-dsc
spec:
  components:
    dashboard:        { managementState: Managed }
    workbenches:      { managementState: Managed }
    aipipelines:      { managementState: Removed }
    kserve:           { managementState: Removed }
    modelregistry:    { managementState: Removed }
    ray:              { managementState: Removed }
    trainer:          { managementState: Removed }
    trainingoperator: { managementState: Removed }
    kueue:            { managementState: Removed }
    trustyai:         { managementState: Removed }
    feastoperator:    { managementState: Removed }
EOF

oc get datasciencecluster default-dsc -w        # wait for Phase: Ready
```

## 6. Verify

```bash
# No pod should be stuck pulling an image
oc get pods -n redhat-ods-applications | grep -E 'ImagePull|ErrImage'
# Dashboard URL
oc get route rhods-dashboard -n redhat-ods-applications -o jsonpath='https://{.spec.host}{"\n"}'
```

Log in to the dashboard as the IdP user, create a project, and start a workbench with
the **Jupyter | Minimal | CPU | Python 3.12** image. It should reach `Running`.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| Workbench/pod `ImagePullBackOff` | Image not in the mirror (dropped by the CPU-only filter, or helper file version doesn't match the installed operator) — `oc describe pod` shows the missing reference |
| `x509: certificate signed by unknown authority` from a workbench | Internal CA not trusted — add it to the cluster-wide trusted CA bundle |
| Dashboard login denied | Logged in as `kubeadmin`, or the user isn't `cluster-admin` / in an allowed group |
| Subscription never installs | `startingCSV` not in the mirror (step 1 head mismatch), or wrong `source` name |

## Removing the test install

```bash
oc delete datasciencecluster default-dsc
oc delete dscinitialization default-dsci
oc delete subscription rhods-operator -n redhat-ods-operator
oc delete csv -n redhat-ods-operator -l operators.coreos.com/rhods-operator.redhat-ods-operator
oc delete namespace redhat-ods-operator redhat-ods-applications rhods-notebooks
```

Then remove the inventory entries from step 2 before the next mirror refresh, and use
`prune-mirror-registry.yaml` to reclaim the space on the bastion.
