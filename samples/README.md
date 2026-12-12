# 샘플

`morning.txt`는 이 프로젝트의 검증을 위해 새로 작성한 일본어 텍스트다. 이 텍스트는 [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/)으로 제공한다. 출판물이나 사람 음성은 포함하지 않는다.

[`too-many-detectives/`](too-many-detectives/README.md)는 세로쓰기 단편 추리소설 샘플책의 원고와 EPUB 생성기다. 자작 원고와 오리지널 인물로 만들었고 CC0 1.0으로 제공한다.

분할 경계 fixture는 길이·구두점·인용 중첩을 검사하는 합성 가나 문자열이며 자연어 낭독 샘플이 아니다. Android ABK 두 개는 테스트 코드가 만든 문장과 무음 Opus만 포함한다.

EPUB 생성: `backend/.venv/Scripts/python.exe samples/make_epub.py <새 출력 파일.epub>`. 실제 합성·내보내기 검증은 `tools/smoke_sample.py --help`를 따른다.

宮沢賢治『風の又三郎』 EPUB은 저장소 루트에서 `backend/.venv/Scripts/python.exe -I samples/public-domain/build_epub.py`로 만든다. 결과는 `samples/public-domain/kaze-no-matasaburo.epub`에 저장된다. 青空文庫 원문과 크레딧의 출처 및 재배포 조건은 [SOURCE.md](public-domain/SOURCE.md)에 있다.
