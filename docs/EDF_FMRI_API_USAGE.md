# 32-channel EDF to fMRI API

Base URL: `http://NODE3_HOST:8003`. This is an asynchronous API. Upload an EDF,
poll its job URL, then download the returned artifacts.

## Model and source paths

| Item | Remote path |
|---|---|
| Original E2fNet model definition | `/home/research/eeg-fmri/distill_eeg2fmri-edf/models.py` |
| EDF adapter | `/home/research/eeg-fmri/distill_eeg2fmri-edf/edf_to_fmri.py` |
| API implementation | `/home/research/eeg-fmri/distill_eeg2fmri-edf/edf_api.py` |
| Production checkpoint | `/home/research/eeg-fmri/releases/natview-distilled-e2fnet-prod-v1/final.pth` |
| MNI reference | `/home/research/eeg-fmri/releases/natview-distilled-e2fnet-prod-v1/mni_reference_64x64x30.nii.gz` |

## Contract

`POST /v1/predictions/edf` accepts multipart form field `edf` with one `.edf`
file. It requires 32 channels typed as EEG and at least 42 seconds. The default
processing is 200 Hz, 0.5--70 Hz filtering, 60 Hz notch, average reference,
249 spectrum bins and 20 consecutive 2.1-second windows.

```bash
curl -X POST http://NODE3_HOST:8003/v1/predictions/edf \
  -F "edf=@sub11-run01-60s-translated-eeg.edf"
```

It returns HTTP 202:

```json
{"job_id":"...","status":"queued","status_url":"/v1/jobs/...","model_id":"natview-distilled-e2fnet-prod-v1"}
```

Poll `GET /v1/jobs/{job_id}` until `status` is `completed` or `failed`.
Completed jobs provide URLs for `volume_4d_nifti`, `volume_npy`,
`sample_times`, `edf_features`, and metadata. NIfTI is `[64,64,30,T]`; NumPy
is `[T,30,64,64]`. `GET /health` and `GET /v1/model-info` are read-only.

## Front-end notes

Show queued/preprocessing/predicting/completed status. Use the 4D NIfTI for a
neuroimaging viewer, or load `volume_npy` for a custom WebGL volume viewer.
CORS currently allows all origins for the internal prototype; restrict
`cors_origins` before exposing this endpoint beyond the trusted network.

No synchronized fMRI is supplied with uploaded EDF files. Therefore all output
is explicitly exploratory prediction and must not be shown as measured or
clinical fMRI.
