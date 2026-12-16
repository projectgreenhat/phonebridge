# Downloads Google's MediaPipe selfie segmenter (background effects) and checks its SHA-256.
# Official source: storage.googleapis.com/mediapipe-models (Google). The hash is pinned here and in pc/phonebridge/video_fx.py.
$ErrorActionPreference = "Stop"
$url  = "https://storage.googleapis.com/mediapipe-models/image_segmenter/selfie_segmenter/float16/latest/selfie_segmenter.tflite"
$hash = "191AC9529AE506EE0BEEFA6B2C945A172DAB9D07D1E802A290A4E4038226658B"
$dir  = Join-Path $PSScriptRoot "..\pc\models"
$out  = Join-Path $dir "selfie_segmenter.tflite"
New-Item -ItemType Directory -Force $dir | Out-Null
if ((Test-Path $out) -and (Get-FileHash $out).Hash -eq $hash) { "Model already present and verified."; exit 0 }
$tmp = "$out.download"
Invoke-WebRequest $url -OutFile $tmp -UseBasicParsing
if ((Get-FileHash $tmp).Hash -ne $hash) { Remove-Item $tmp; throw "Checksum mismatch: model not installed." }
Move-Item -Force $tmp $out
"Model downloaded and verified."
