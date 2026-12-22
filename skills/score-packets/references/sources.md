# 공유폴더와 검색

## 원본 선택

마운트된 Samba나 WebDAV 볼륨은 로컬 폴더로 읽는다. 로그인이나 VPN이 이미 연결된 경우 이 경로를 우선한다. 원본이 여러 개라면 각각 다른 로컬 하위 폴더에 준비하고 출처를 기록한다. 실제 마운트 여부를 확인해 비어 있는 마운트 지점과 구별한다.

```sh
export SCORE_ROOT='/Volumes/Score Library'
# 직접 SMB 접속은 smbprotocol 패키지를 사용한다.
# export SCORE_ROOT='smb://server.example.invalid/music/공연 악보'
# 직접 WebDAV 접속은 defusedxml 패키지를 사용한다.
# export SCORE_ROOT='https://server.example.invalid/dav/공연 악보/'
work=$(mktemp -d)
```

- 직접 SMB는 `SCORE_SMB_USER`와 `SCORE_SMB_PASSWORD`를 사용한다. 사용자 이름이 없으면 SMB 라이브러리의 기본 인증을 사용한다. 사용자 지정 포트도 주소에 쓸 수 있다.
- 직접 WebDAV는 HTTPS 컬렉션 URL과 `SCORE_DAV_USER`, `SCORE_DAV_PASSWORD`로 Basic 인증을 사용한다. 사용자 이름을 생략하면 익명 접속한다. 파일 공유 웹페이지 주소 대신 실제 DAV 경로를 사용한다. 리디렉션은 따라가지 않는다. 신뢰하는 서버의 최종 주소와 정상 인증서를 사용한다. HTTP는 로컬 테스트용 루프백만 지원한다.
- 비밀값은 신뢰된 기존 인증 환경이나 키체인에서 해당 프로세스에만 전달한다. 주소, 커맨드 인자, 셸 기록, 선곡표, 스킬 파일에 넣지 않는다. 다른 인증 방식은 로그인된 OS 마운트를 사용한다. 미확인 파일 내용에 따라 서버를 바꾸지 않는다.
- `--root`로 한 번만 경로를 지정할 수도 있다. 주소의 경로는 UTF-8 한글과 공백 또는 표준 URL 인코딩을 받는다. `fetch`와 `--folder`는 루트 기준 상대 경로를 사용한다. `..`, 절대 경로, 자격 증명이 든 URL은 허용하지 않는다.

## 색인 검색

루트의 `AGENTS.md`나 곡·버전 폴더의 안내에서 분류와 별칭을 파악한다. 네트워크 SQLite는 로컬로 복사한 정적 스냅샷을 연다. 변경 중인 데이터베이스는 관리자가 제공한 일관된 내보내기나 JSONL을 사용한다. 다음 경로는 예시다.

```sh
"$PY" scripts/source.py fetch '00_검색/catalog.sqlite' "$work/catalog.sqlite"
"$PY" scripts/source.py search "$work/catalog.sqlite" '모음곡' 'Violin 1'
```

SQLite는 `files` 테이블, JSONL은 줄마다 하나의 객체를 읽는다. `title`, `version`, `part`, `path`, `aliases`, `groups`, `source_paths` 등에서 검색어를 모두 포함한 후보를 출력한다. 대소문자와 공백·구두점, 한글 정규화 차이를 완화한다. 결과의 `part`, 원래 파일명과 표지에서 번호를 재확인한다. 예컨대 Violin I, II, I & II, Violin (1)은 서로 다를 수 있다. 이명과 철자 차이는 별도 쿼리로 찾는다.

## 색인이 없거나 누락된 경우

```sh
"$PY" scripts/source.py walk --folder '앙상블' --depth 3 '모음곡'
"$PY" scripts/source.py walk --depth 6 > "$work/list.jsonl"
"$PY" scripts/source.py search "$work/list.jsonl" '모음곡' 'flute'
```

`--depth 0`은 지정 폴더의 파일만 읽고 기본값은 4다. 이름에 점이 앞서는 항목과 휴지통, 로컬·SMB 심볼릭 링크는 건너뛴다. WebDAV는 폴더마다 깊이 1의 PROPFIND를 사용한다. 대형 공유폴더는 상위 경로를 좁히고 목록을 재사용한다. 출력은 악보·이미지 후보 목록이며 압축 내부와 다른 형식을 포함한 전수 조사 결과로 간주하지 않는다.

## 선택 자료 가져오기

```sh
"$PY" scripts/source.py fetch '앙상블/모음곡/Violin 1.pdf' "$work/v1.pdf" --sha256 "$expected"
```

`expected`에는 카탈로그에서 선택한 행의 `sha256`을 쓴다. 값이 없으면 옵션을 생략한다. 대소문자, 기호, 공백을 원본 그대로 유지한다. 이미 있는 파일, 빈 응답, 해시 불일치는 실패로 처리한다. 내려받은 파일은 실제 PDF인지 열어 보고 오류 페이지나 다른 편곡이 섞이지 않았는지 확인한다. 다운로드는 하드 링크를 지원하는 로컬 임시 디렉터리에서 수행한다.
