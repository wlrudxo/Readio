# Irodori 모델과 런타임

설정의 TTS 모델 선택은 제작패널·단일 문장·문구 샘플·음성함 테스트에 공통으로 적용된다. 기본 모델은 v5 Small MF 4스텝이며 앱은 모델별로 마지막 스텝 수를 기억한다. 기존 RF40 설정은 그대로 유지한다. 모델 선택만으로 기존 음원을 다시 만들지 않는다.

| 모델 | 조건 | 기본 배치 |
| --- | --- | --- |
| [v5 Small MF](https://huggingface.co/Aratako/Irodori-TTS-v5-Small-MF) | MIT 표기 + 모델 카드의 윤리 제한 | 4 |
| [v5 Small](https://huggingface.co/Aratako/Irodori-TTS-v5-Small) | MIT 표기 + 모델 카드의 윤리 제한 | 4 |
| [Semantic-DACVAE codec](https://huggingface.co/Aratako/Semantic-DACVAE-Japanese-32dim) | MIT 표기 | 공통 |

모델 카드는 동의 없는 실존 인물 음성 복제·사칭·기만을 제한한다. 앱 MIT가 모델 조건을 대체하지 않는다. 본 저장소는 가중치를 재배포하지 않는다.

모델·codec의 정확한 HF revision은 `shared/tts_models.json`이 정본이다. worker의 `model_downloads.resolve_model_files()`는 해당 revision과 tokenizer를 내려받고 model/codec **로컬 파일**을 Irodori에 전달한다. 원격 main을 다시 해석하지 않는다. 캐시 위치는 `HF_HOME`으로 정하며 repo·동기화 폴더 밖을 사용한다.

외부 코드 기준은 [2cb61fbec0594815809cb59ed01487b1c7157060](https://github.com/Aratako/Irodori-TTS/tree/2cb61fbec0594815809cb59ed01487b1c7157060)이다. 설치는 루트 README를 따른다. 앱의 참조 음성 임베딩 캐시 키에는 모델·codec revision·정밀도·전처리 설정을 넣는다. revision 변경 뒤 프로세스를 재시작한다.

새 Irodori 모델을 추가하려면 목록에 checkpoint, revision, codecRepo, codecRevision, license, label, flowParameterization, defaultSteps, batchSize를 지정하고 런타임 호환을 검증한다. 로컬 checkpoint 파일도 catalog에 등록해야 하며 codec revision은 고정한다. 목록 파일에 개인 절대경로를 커밋하지 않는다.

모델과 codec은 CUDA BF16으로 실행한다. 기본값은 worker 1개와 배치 4다. RTX 5060 8 GB에서 일본어 8문장을 MF4로 합성할 때 배치 1, 2, 4가 각각 3.94초, 2.33초, 1.66초 걸렸다. 긴 문장에서 VRAM이 부족하면 local_config의 `tts_batch_size_overrides`로 배치를 줄인다.

참조 음성은 등록 순서대로 합계 최대 120초를 사용한다. 참조와 Voice caption은 동시에 쓸 수 없다. v5는 별도의 Style caption, 인라인 태그, continuation, 한 번에 최대 60초 생성을 지원한다. 앱은 소설의 태그 모양 괄호를 합성 요청에서만 바꾼다. 폐기 모델로 만든 음원은 기존 타임라인과 패키지에서 계속 재생한다. 본문, 화자, 참조 음성 변경과 WAV 누락은 계속 표시한다.
