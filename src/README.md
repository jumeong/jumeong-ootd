# 마이라이브러리 착장 캡처

마이라이브러리 상품 URL을 입력하면 [공식 YouTube 채널](https://www.youtube.com/@mylibrary_seoul)의 일반 영상과 쇼츠에서 같은 옷을 입었을 가능성이 높은 장면을 찾아 PNG로 저장합니다. 착장 비교에는 상품 사진과 영상 픽셀을 사용합니다.

## 새 환경에서 설치

Python 3.12를 설치하고 저장소를 복제한 다음, 저장소의 `src/`에서 실행합니다. 환경마다 가상 환경을 새로 만듭니다.

### Windows PowerShell

```powershell
git clone https://github.com/jumeong/jumeong-ootd.git
cd jumeong-ootd/src
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -X utf8 find_outfit.py --help
```

`py` 명령이 없는 환경에서는 Python 3.12 실행 파일로 `-m venv .venv`를 실행합니다.

### macOS · Linux

```sh
git clone https://github.com/jumeong/jumeong-ootd.git
cd jumeong-ootd/src
python3.12 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
./.venv/bin/python -X utf8 find_outfit.py --help
```

## 검색 실행

아래 예시의 `python`은 위에서 만든 가상 환경의 Python입니다. 가상 환경을 활성화하거나 위에서 사용한 실행 경로로 바꾸어 실행합니다.

```sh
python -X utf8 find_outfit.py 'https://mylibrary.kr/product/314-halo-raccoon-cardigan-eclipse/292/category/24/display/1/' --limit 5
```

상품 사진과 분석 모델을 처음 받거나 온라인 영상에 접근할 때 인터넷 연결이 필요합니다. YouTube 환경에 따라 Deno 또는 Node.js가 필요할 수 있습니다. [yt-dlp JavaScript 런타임 설정](https://github.com/yt-dlp/yt-dlp/wiki/EJS)

`find_outfit.py`로 자동 검색하는 범위는 공식 `@mylibrary_seoul` 채널의 영상·쇼츠입니다. 다른 채널의 영상은 ID를 지정할 수 있습니다. 인스타그램과 상품별 비공개 모바일 검수 페이지는 별도 작업입니다.

`--limit 5`는 일반 영상과 쇼츠에서 각각 최신 5편까지 검색합니다. 채널 전체를 검색하려면 `--limit`을 빼고 실행합니다. 특정 영상을 검색하려면 `--video 영상ID`를, 이미 보유한 영상 파일을 사용하려면 `--local '영상ID=영상경로'`를 지정합니다. 두 옵션 모두 여러 번 쓸 수 있습니다.

확인한 착장 컷이 있으면 `--confirmed-reference 사진경로`로 상품 사진에 추가할 수 있습니다. 장시간 검색에는 `--output 폴더`를 지정해 두면 영상별 분석이 `scan-progress.json`에 기록됩니다. 중단 후 같은 검색 설정과 출력 폴더에 `--resume`을 추가하면 완료한 영상은 건너뛰고 실패하거나 남은 영상부터 분석합니다.

지원되는 Intel GPU가 있으면 `python -m pip install openvino`로 선택 패키지를 설치한 뒤 `--device intel-gpu`로 분석할 수 있습니다. `--jobs 4`처럼 여러 영상을 동시에 처리할 수도 있습니다. [OpenVINO GPU 안내](https://docs.openvino.ai/2026/openvino-workflow/running-inference/inference-devices-and-modes/gpu-device.html)

직접 검수할 때는 `--review --min-score 0.47 --output 결과폴더`로 번호가 붙은 미리보기 갤러리를 만들 수 있습니다. 영상별 개수 제한 없이 가까운 후보 프레임을 약 5초 간격으로 대표 선별합니다. `--review-at 영상ID=초`를 여러 번 지정하면 알려진 구간을 더 촘촘히 확인합니다.

화면에 제품명이나 착장 정보가 보이는 컷부터 검수하려면 `python -m pip install "rapidocr-onnxruntime>=1.4,<2"`로 선택 패키지를 설치한 뒤 `python -X utf8 review_overlay.py 결과폴더`를 실행합니다. 사진 비교 점수는 그대로 두고, 영상 프레임에서 읽힌 착장 표기에 따라 갤러리 순서를 정합니다.

## 결과 확인

- `results` 아래 실행별 폴더의 `index.html`에서 캡처를 훑어보고 YouTube의 해당 시점으로 이동할 수 있습니다. `--output 폴더`로 저장 위치를 지정할 수 있습니다.
- `matches.json`에는 영상 ID, 프레임 시각, 해상도, 시각 유사도와 영상별 분석 결과 및 오류가 기록됩니다.
- 1차 검색에는 가벼운 영상 스트림을 사용합니다. 후보가 나온 영상은 사용 가능한 최고 화질 영상 스트림을 별도로 내려받아 프레임을 원본 크기 PNG로 저장합니다. 모델과 영상은 `.cache`에 보관합니다.

사람의 어깨·엉덩이 위치를 이용해 영상에서 상의 영역을 잘라내고, 상품 사진과 시각 특징 및 색의 유사도를 비교합니다. 짧은 착장 장면을 더 촘촘히 보려면 `--interval 1`을, 사진을 직접 골라 비교하려면 `--reference 사진경로`를 사용합니다. 유사도는 순위를 매기기 위한 점수입니다. 조명, 겉옷, 유사한 의류 때문에 오탐이나 누락이 생길 수 있으므로 저장된 후보는 사진으로 확인합니다. [자세 모델](https://huggingface.co/unileon-robotics/YOLO11-ONNX/blob/main/yolo11n-pose.onnx) · [시각 특징 모델](https://huggingface.co/Xenova/dinov2-small)

```powershell
python -X utf8 find_outfit.py --help
```

## 모바일 검수 후보 누락 검사

유튜브 검색은 `review-audit/` 아래에 영상 목록과 장수 제한 전의 프레임별 점수를 저장합니다. 상품별 인스타그램 조사에서 만든 `scope.json`과 `vision.json`도 같은 검사기에 넣을 수 있습니다. 인스타 정지 사진은 `ig_images`의 `게시물ID/슬라이드번호` 키와 `ig-photos.scores`를 맞춥니다. 실제로 읽어 비교한 모든 사진 키를 `ig-photos.compared_keys`에 저장합니다. 영상의 `frame_scores`에는 전체 표본의 시점별 최고 점수를 저장합니다.

```sh
python -X utf8 src/review_gate.py results/상품/audit results/상품/mobile/dist/catalog.json \
  --registry results/상품/review-sources.json --threshold 0.60 \
  --decisions results/상품/audit/decisions.json --output results/상품/audit/reconciliation.json
```

검사 보고서의 `pending`은 페이지와 대조가 필요한 후보입니다. 사진의 게시물과 슬라이드 번호를 정확히 기록하고, 파일을 직접 대조한 경우 카탈로그에 `audit_keys`로 키를 연결합니다. 영상은 인접 표본만 같은 컷으로 처리합니다. 광고 이미지나 다른 품번처럼 근거가 있는 제외는 `decisions.json`에 후보 키별로 `{"status":"rejected","reason":"영상 9:28 화면에 다른 품번 표기"}` 형식으로 기록합니다. 화면 제품명이나 사용자 제공 컷은 `scope.json`의 `evidence`에 후보 키와 `source`, `seconds`(사진은 `null`), `slot`(사진 슬라이드 번호)을 넣어 점수 없이 검사할 수 있습니다.

미처리 후보, 누락 이미지, 미분석 영상, 확보하지 못한 게시물 또는 상위 컷만 남은 과거 로그가 있으면 검사가 1을 반환합니다. 접근 제한은 개별 항목으로 남기며 자료가 확보된 부분은 별도로 제공할 수 있습니다. 예전 체크포인트에서 누락된 전체 점수를 복원하려면 해당 영상을 다시 분석해야 합니다.

## 다른 환경으로 작업 이어가기

| Git으로 관리 | 작업 중인 환경 사이에서 직접 복사 |
| --- | --- |
| 검색 스크립트, 의존성 목록, 작업 지침, 검수 완료 사진과 출처 README | 진행 중인 상품의 결과 폴더와 원본, 모바일 검수 백업 JSON |
| 제품과 환경에 공통으로 쓰는 검수 UI 코드 | 필요할 때만 모델과 영상 캐시 |

- 진행 중인 결과는 기본적으로 `src/results/`에 있습니다. 같은 분석을 재개할 때는 실행에 사용한 상품 URL, 옵션, 결과 폴더를 함께 보관합니다. 모델과 영상 캐시는 기본적으로 `src/.cache/`에 있고 `--cache`로 지정할 수 있습니다.
- `--resume`은 작업 상태의 설정이 일치해야 실행됩니다. `--local`, `--reference`, `--confirmed-reference`로 넘긴 파일의 절대 경로가 환경을 옮기며 바뀌면 해당 분석은 다시 시작해야 합니다.
- 비공개 모바일 검수 판정은 화면에서 JSON으로 내보낸 뒤 같은 상품의 검수 페이지에서 가져옵니다. 컷을 다시 캡처하거나 검수 결과를 내보낼 작업까지 이어가려면 해당 상품의 원본 파일과 출처 목록도 함께 보관합니다.
- 로그인 세션과 내보낸 쿠키는 Git 외부에서 관리합니다. 새 환경에서 접근이 필요하면 해당 환경에서 로그인합니다.
