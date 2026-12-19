# 선택형 보조 판단

작업 분류, 후보 비교, 근거 평가에 필요한 최소 문항만 사용한다. 판단은 조정자가 검토할 참고 자료다. 실행 권한, 계정 한도, 완료 여부, 정리 허가는 기존 규칙과 실제 증거로 결정한다. 판단 기능이 없거나 실패해도 조정자가 계속 진행한다.

## 빠른 선택

설치한 `orca-team` 디렉터리에서 실행한다. Windows는 `py -3`를 사용한다. `status`는 통신 없이 설정을 읽는다. `discover`는 로컬 서버에서 목록만 조회한다. 두 명령은 모델을 실행하거나 내려받지 않는다.

```sh
python3 scripts/decision.py status
python3 scripts/decision.py discover
python3 scripts/decision.py discover --show-structured
```

- `status`의 로컬 `availability=not_checked`는 아직 서버를 검사하지 않았다는 뜻이다. 기존 Jev·OpenAI의 `configured`는 인증 정보 존재만 나타낸다.
- `discover`는 원래 설정이 Jev·OpenAI여도 로컬 목록을 살피는 독립 진단이다. `none`이면 명시적으로 로컬 모드를 지정할 때까지 조회하지 않는다. 진단이 이후 호출의 설정을 바꾸지 않는다.
- `status=candidate`는 메타데이터상 후보가 있다는 뜻이다. `selected_provider`와 `selected_model`, `method`, `verification`을 확인한다. 합성 검증을 통과한 후보만 실제 문항을 받을 수 있다. `unavailable`은 선택 가능한 후보가 없다는 뜻이다.
- `--show-structured`는 일반 언어 모델의 로컬 식별자, 허용 여부와 크기 조건을 추가로 표시한다. 모델 이름에도 개인 정보가 담길 수 있으니 전체 출력을 외부에 복사하지 않는다. 이 옵션은 일반 모델 사용을 허용하지 않는다.

## 로컬 자동 선택

신뢰하는 로컬 서버가 있을 때 `--provider auto-local`을 명시한다. 다음 `verify`는 선택 사항이다. 첫 `evaluate`도 필요한 검증을 자동 수행한다. 검증에는 공개된 사과 예문의 선택·참거짓·점수 세 문항만 보낸다. 모델 로드와 로컬 연산 비용이 발생할 수 있다.

```sh
python3 scripts/decision.py verify --provider auto-local
python3 scripts/decision.py evaluate --provider auto-local --input request.json
```

`~/.config/orca-orchestration-kit/config.json`의 다른 항목을 유지하고 필요한 경우에만 `decision`을 설정한다. 이 예시는 Ollama에서 이미 실행 중인 전용 모델만 허용한다.

```json
{
  "decision": {
    "provider": "auto-local",
    "local": {
      "ollama": {"max_load_mib": 0}
    }
  }
}
```

`local`을 생략한 `auto-local`은 Ollama와 llama.cpp를 기본 포트에서 확인한다. `local`을 지정하면 그 안의 서버만 설정에 적힌 순서대로 확인한다. 빈 객체 `{}`는 모든 로컬 서버를 제외한다. `local`만 새로 지정하고 `provider`를 생략하면 `auto-local`로 동작한다. 포트는 1024부터 65535 사이의 서로 다른 정수다.

| 설정 키 | 기본 포트 | 후보 조건 |
|---|---:|---|
| `ollama` | 11434 | [모델 목록](https://docs.ollama.com/api/tags)에서 로컬 파일 정보와 `decision` 능력을 확인한다. [실행 목록](https://docs.ollama.com/api/ps)과 지문을 대조한다. 클라우드·원격 표시가 있는 모델은 제외한다. |
| `lmstudio` | 1234 | [LM Link](https://lmstudio.ai/docs/developer/core/lmlink)가 다른 기기로 요청을 전달할 수 있다. 사용자가 원격 중계가 없음을 확인하고 `local_only_confirmed`를 `true`로 설정한 경우에만 [모델 목록](https://lmstudio.ai/docs/developer/rest/list)의 로드된 `decision` 인스턴스를 확인한다. |
| `llamacpp` | 9931 | [모델 정보](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md#openai-compatible-api-endpoints)에 로드된 모델의 크기, 텍스트 입력과 `decisions` 출력이 필요하다. 파일 경로 대신 `--alias`로 지정한 짧은 ID를 사용한다. |
| `vllm` | 8000 | 명시적으로 `models`에 허용한 vLLM 소유의 모델 ID만 확인한다. [결정 API](https://docs.vllm.ai/en/latest/models/structured_decisions_models/)를 지원하지 않는 모델은 합성 검증에서 제외된다. |

여러 서버를 허용하는 경우 실제 환경의 ID를 적는다. 예시에 표시된 모델을 설치할 필요는 없다. `models`는 전용 모델의 순서 있는 허용 목록이다. 생략하면 해당 서버의 적합한 전용 모델이 모두 대상이다. 빈 목록이면 전용 후보가 없다. vLLM에는 비어 있지 않은 목록이 필요하다.

```json
{
  "decision": {
    "provider": "auto-local",
    "local": {
      "ollama": {
        "models": ["tev1:0.8b", "nimble:latest"],
        "max_load_mib": 2048,
        "structured_models": ["llama3.2:1b-instruct-q4_K_M"]
      },
      "llamacpp": {"port": 9931, "models": ["julia-1"]},
      "vllm": {"port": 8000, "models": ["vendor/decision-model"]}
    }
  }
}
```

- `ollama`의 `max_load_mib`는 아직 로드되지 않은 모델의 파일 크기 상한이다. 기본 2048 MiB, 허용 범위 0–65536 MiB다. 메모리 사용량 보장은 없다. 새로 로드한 모델은 평가 후 해제를 요청한다. 이미 실행 중인 모델에는 강제 해제를 요청하지 않는다.
- `auto-local`은 전용 모델, 검증 이력, 로드 상태, 서버 순서, 허용 목록 순서, 파일 크기, ID 순으로 우선순위를 비교한다. 현재 요청에 `--provider ollama`처럼 제공자를 지정하면 다른 서버를 선택하지 않는다. `--model` 또는 입력의 `model`은 정확히 일치해야 한다.
- 전용 모델은 [System One](https://docs.ollama.com/api/systemone) 형식으로 처리한다. Ollama의 [Nimble·Tev1·Clef 계열](https://docs.ollama.com/capabilities/decision)처럼 서버가 능력을 표시하는 모델을 이름 추측 없이 발견한다. [LM Studio의 System One](https://lmstudio.ai/docs/developer/jev-compat/systemone)도 같은 요청 형식을 쓴다.
- 일반 모델은 Ollama 또는 LM Studio에서만 `structured_models`로 개별 허용한다. 한 번만 쓰려면 `--provider ollama --structured-model <정확한-ID>`를 `verify` 또는 `evaluate`에 전달한다. 이 옵션은 설정 파일을 수정하지 않고 기존 서버·일반 모델 허용 범위를 따른다. [Ollama](https://docs.ollama.com/capabilities/structured-outputs)와 [LM Studio](https://lmstudio.ai/docs/developer/openai-compat/structured-output)의 JSON 스키마 출력을 사용한다.

## 검증과 개인정보

- 로컬 모드는 `127.0.0.1`의 지정 포트로만 직접 연결한다. 시스템 프록시, 리디렉션, 임의의 URL, 로컬 서버에 대한 인증 헤더 전달을 사용하지 않는다. 키트가 직접 실행하거나 내려받는 모델은 없다. 서버가 따로 기록하거나 중계하는지 사용자 환경에서 확인한다. 포트 포워딩과 원격 실행 환경의 루프백은 사용자가 기대한 컴퓨터와 다를 수 있다.
- 실제 요청마다 목록과 설정을 다시 대조한다. 성공 검증의 유효기간은 한 시간이다. 검증 이후 관측된 모델이나 포트가 바뀌면 이전 기록을 적용하지 않는다. 같은 ID와 동일 메타데이터로 서버가 교체되는 경우를 항상 구분할 수는 없다. 검증은 응답 형식만 확인하며 정답률을 보장하지 않는다.
- `decision-checks.json`에 서버·포트·방식·모델 정보로 만든 해시, 확인 시각, 성공 여부만 최대 64건 기록한다. 실패한 후보는 5분간 제외한다. 다른 요청에서 모델 선택을 새로 한다. `.decision.lock`은 동시에 실행한 검증이 중복되는 것을 막는다. 두 파일은 로컬 키트 설정 폴더에만 있다.
- 한 명령에서 후보 하나를 확인한다. 필요한 경우에만 합성 검증 1회, 사용자 입력 전송은 최대 1회다. 로컬 실패 후 다른 모델이나 외부 API로 자동 전환하지 않는다. 목록 조회의 소켓 타임아웃은 1초, 판단은 30초다. 응답은 1 MiB로 제한한다.

## 기존 Jev와 GPT Decisions

기존 모드의 `status`는 API 호출 없이 Jev 인증과 OPENAI_API_KEY 존재를 확인한다. configured는 인증 존재만 뜻하며 실제 접근 가능 여부는 미확인이다. 새 계정이나 키 설정을 강요하지 않는다. 키를 채팅·명령 인자·config.json에 넣지 않는다. Codex/ChatGPT 로그인 토큰을 API 키로 재사용하지 않는다.

키트의 `~/.config/orca-orchestration-kit/config.json`에 다음 항목을 선택적으로 추가한다.

```json
{"decision": {"provider": "auto"}}
```

GPT 우선 자동 전환은 `{"decision": {"provider": "auto-openai"}}`로 설정한다.

- `auto`는 Jev 인증이 있으면 Jev를 우선한다. OpenAI만 설정되어 있으면 OpenAI로 시작한다.
- `auto-openai`는 OpenAI를 우선한다. Jev만 설정되어 있으면 Jev로 시작한다.
- `jev`와 `openai`는 한 제공자만 사용한다.
- `none`이거나 인증이 없으면 외부 호출 없이 조정자가 판단한다.

현재 요청에 직접 지정한 `--provider`가 설정보다 우선한다. status의 selected_provider와 선택 이유를 사용자에게 설명한다. Jev 인증 방식은 [Jev 안내](jev.md)를 따른다. OpenAI는 OPENAI_API_KEY 환경변수만 사용한다.

## 입력과 호출

호출 전 한국어로 목적과 전송할 최소 발췌를 알리고 비밀·개인정보를 제거한다. 질문과 선택지 설명도 전송 대상이다. 전체 저장소나 대량 처리는 기존처럼 별도 승인이 필요하다. 기존 자동 모드에서 두 제공자가 설정되어 있으면 같은 발췌가 우선 제공자 실패 후 다른 제공자에도 전송될 수 있음을 먼저 알린다. 실행기는 대체 전 stderr에 전환 사실을 알리고 본문이나 키는 로그에 남기지 않는다.

```sh
python3 scripts/decision.py evaluate --input request.json
python3 scripts/decision.py evaluate --provider openai --input request.json
```

`--input -`(기본값)는 표준 입력을 사용한다. `--home`은 격리된 테스트용 키트 설정 위치만 바꾸며 인증 위치는 바꾸지 않는다.

```json
{
  "state": "수정 범위가 작은 문서 오타 수정 요청",
  "questions": {
    "task_type": {
      "type": "choice",
      "instructions": "이 요청에 맞는 작업 유형을 고르세요.",
      "criteria": {"simple": "작은 수정", "implementation": "기능 구현"}
    }
  }
}
```

기존 Jev의 state(문자열/객체/배열)와 이름별 questions 입력을 사용한다. instructions는 문자열 또는 JSON이며, 객체·배열은 JSON 텍스트로 보존한다. choice의 criteria는 선택지 식별자별 설명, score는 낮은 단계부터 순서대로 2–10개 설명, noul은 참 여부 질문이다. score의 단계 라벨은 원래 0부터의 인덱스다. OpenAI는 choice/score/predicate로 변환하며 질문 이름·선택지 식별자를 유지한다. 지원 범위는 텍스트/JSON이며 이미지 입력은 이번 공통 실행기에 포함하지 않는다.

OpenAI는 공식 [Decisions API](https://developers.openai.com/api/docs/guides/decisions)의 `https://api.openai.com/v1/decisions`와 `gpt-6-luna`를 사용한다. Jev 기본값은 jev-latest다. 선택적 입력 model은 처음 선택한 제공자에만 적용하며 OpenAI의 미지원 모델은 거부한다. 대체 호출에는 앞선 제공자의 모델명을 전달하지 않는다. 요청 형식은 [공식 API 명세](https://developers.openai.com/api/reference/resources/decisions/methods/create)를 기준으로 한다.

## 결과와 실패

로컬 입력은 UTF-8 파일 32 KiB 이하, 불필요한 공백을 제거한 JSON 16 KiB 이하, 최대 12문항이다. 서버 요청 형식으로 변환한 본문도 32 KiB 이하여야 한다. 문항은 `type`과 `instructions`, choice·score의 `criteria`만 사용한다. 로컬 choice는 2–26개, score는 2–10개다. 일반 모델의 각 생성 요청은 최대 256토큰을 요청한다.

- 로컬 성공 결과는 `provider`, `model`, `method`, `answers`, `usage`, `attempts`와 검증 상태를 담는다. 새 합성 검증의 사용량은 `verification_usage`에 분리한다. 서버 원문이나 추론 과정은 포함하지 않는다.
- `systemone`은 choice의 선택지와 확률, score의 단계별 확률과 가중 평균, noul의 참일 확률을 해당 형식 그대로 반환한다. `structured_chat`은 선택지 ID, 정수 단계, 참거짓 `value`를 반환한다. 추정 확률을 덧붙이지 않는다.
- `local_verification_failed`이면 실제 문항을 보내지 않았다. `local_model_changed`이면 검증 도중 후보가 바뀌었다. `local_decision_failed`이면 `attempts`에서 실패 범주를 확인한다. 모두 `coordinator_required`로 돌아간다.

### 기존 제공자 결과

성공 JSON은 status=succeeded, provider, 실제 응답 model, 질문 이름별 answers, usage, raw(제공자 원본 응답), attempts를 포함한다. OpenAI answers는 원래 type인 predicate/choice/score를 유지한다. 원본 확률·점수·confidence를 보존하며 별도 공통 신뢰도로 변환하지 않는다. predicate의 probability는 조건이 참일 확률, score는 단계 인덱스의 확률 가중 평균이다. Jev의 답 구조는 기존 그대로 유지한다.

`auto`와 `auto-openai`에서 시간 초과, 연결 실패, 요청 제한(HTTP 429), 서버 오류(5xx)가 발생할 때만 다른 설정된 제공자로 같은 최소 발췌를 한 번 전송할 수 있다. 제공자 전용 모델 이름은 전달하지 않는다. 거절, 인증·권한 오류, 잘못된 모델·입력, 응답 형식 오류, 질문 누락이나 미분류 오류에는 전환하지 않는다. 같은 제공자에게 재시도하지 않는다.

판단을 쓸 수 없으면 `status=coordinator_required`, `provider=none`, 실패 범주별 `attempts`를 반환하고 종료 코드는 1이다. 인증 부재와 비활성화도 같은 상태로 조정자 판단을 요청한다. `status`와 `discover`는 조회 성공 시 0이다. `verify`는 성공 시 `status=verified`와 종료 코드 0을 반환한다. 잘못된 설정이나 입력은 stderr에 범주를 표시하고 1로 끝난다.

조정자는 실패 및 대체 사실을 사용자에게 설명하고, 판단 API에 의존하지 않는 기존 기준으로 진행한다. 임의 확률 임계값으로 워커 실행·정리·권한 변경을 자동 수행하지 않는다. 기존 `jev.py`의 직접 명령과 동작은 변경하지 않는다.
