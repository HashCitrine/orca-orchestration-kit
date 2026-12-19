# Entire 단일 세션 실증

2026-11-05 Windows에서 실시한 [별도 실증 브랜치의 결과](https://github.com/HashCitrine/orca-orchestration-kit/blob/d206addd8f334a9e854fdc582678a0969ccb19a3/docs/entire-live-validation.md)를 요약합니다. Entire 0.12.2, Codex CLI 0.166.0, Orca 1.4.248을 사용했습니다. 사용자가 프로젝트 훅을 검토하고 로컬 보관, 세션 푸시 비활성화, 텔레메트리 비활성화를 확인한 환경입니다.

| 확인 항목 | 실험에서 관찰한 결과 |
|---|---|
| 실제 수집 | 네이티브 Codex의 읽기 전용 시험과 프로필 등록을 마친 뒤 단일 작업자가 문서 한 파일을 커밋했습니다. |
| 커밋 연결 | [실증 커밋](https://github.com/HashCitrine/orca-orchestration-kit/commit/0c1d2a7fb430756630a5ba7bfc0ad1e340109cf4)의 trailer, 체크포인트, 저장된 세션의 고유 표식과 변경 파일이 일치했습니다. |
| 회수 후 조회 | Orca에서 작업자 회수를 확인한 뒤 새 Entire 프로세스가 같은 기록을 읽었습니다. |
| 전송 범위 | 로컬 bare 저장소로 코드 브랜치를 푸시했습니다. 대상에서 Entire 기록 참조가 발견되지 않았고 원본 Git 설정 해시는 유지됐습니다. |

비공개 원격으로의 전송, 병렬 작업 공간 귀속, 다른 도구와 OS는 추가 검증이 필요합니다. 이 결과는 이전 Windows 실험의 범위에 한정됩니다. 키트의 [Entire 안내](../skills/orca-team/references/entire.md)는 저장소별 선택 사항입니다.
